"""Evidence context stored with each mastery update (migration 0007)."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app import evidence
from app import knowledge_state as kt
from tests.test_practice_flows import COURSE, STUDENT, api_client, enroll, new_draft, save_body

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)


def turn(minutes_ago, topic="Sorting", strategy="socratic"):
    return {"topic": topic, "strategy": strategy, "timestamp": NOW - timedelta(minutes=minutes_ago)}


def test_help_before_counts_only_earlier_turns_in_the_window():
    turns = [turn(5, "sorting "), turn(90, strategy="worked_example"), turn(2, "Graphs"), turn(-3), turn(60 * 25)]
    h = evidence.help_before(turns, "Sorting", NOW)
    assert (h["topic_help_count"], h["topic_help_minutes"], h["topic_help_strategy"]) == (2, 5.0, "socratic")
    assert (h["course_help_count"], h["course_help_minutes"]) == (3, 2.0)


def test_no_help_and_unknown_help_differ():
    assert evidence.help_before([], "Sorting", NOW)["topic_help_count"] == 0
    assert evidence.help_before(None, "Sorting", NOW) == {"help_known": False}


async def ask_tutor(db, topic, strategy="socratic", **extra):
    await db.query(
        "CREATE query_log CONTENT object::extend({ course_code: $cc, question: 'q', response_preview: 'a', "
        "cited_sources: [], user_id: $uid, topic: $t, strategy: $s, timestamp: time::now() - 10m }, $extra)",
        {"cc": extra.pop("course", COURSE), "uid": extra.pop("user", STUDENT), "t": topic, "s": strategy, "extra": extra})


@pytest.mark.asyncio
async def test_only_turns_that_explained_something_are_help(surreal_db):
    await ask_tutor(surreal_db, "A")
    await ask_tutor(surreal_db, "B", strategy="refuse_exam")
    await ask_tutor(surreal_db, "C", out_of_scope=True)
    await ask_tutor(surreal_db, "D", guard={"error": "llm down"})
    await ask_tutor(surreal_db, "E", intent="meta")
    await ask_tutor(surreal_db, "F", user="other@test.com")
    await ask_tutor(surreal_db, "G", course="OTHER1")
    assert [t["topic"] for t in await evidence.recent_help(STUDENT, COURSE)] == ["A"]


@pytest.mark.asyncio
async def test_quiz_logs_prediction_and_help(surreal_db):
    await enroll()
    qid = await new_draft()
    topic = (await surreal_db.query("SELECT VALUE topic FROM quiz_draft"))[0]
    await ask_tutor(surreal_db, topic)
    async with api_client() as ac:
        r = await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 0, "answer_index": 0})
        assert r.status_code == 200
        assert (await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))).status_code == 200
    rows = await surreal_db.query("SELECT * FROM question_log ORDER BY evidence.q_index")
    assert [r["evidence"]["q_index"] for r in rows] == [0, 1, 2]
    for r in rows:
        assert r["item_id"] and 0 < r["p_before"] < 1 and 0 < r["p_after"] < 1
        assert r["p_predicted"] == pytest.approx(kt.predict_correct(r["p_before"], r["source"]))
        assert r["evidence"]["topic_help_count"] == 1
        assert r["evidence"]["topic_help_minutes"] == pytest.approx(10, abs=1)
        assert r["student_id"] == STUDENT and r["timestamp"]
    assert rows[0]["p_before"] == pytest.approx(kt.P_INIT)
    assert rows[0]["evidence"]["latency_ms"] is not None
    assert "latency_ms" not in rows[1]["evidence"] or rows[1]["evidence"]["latency_ms"] is None


@pytest.mark.asyncio
async def test_a_failed_lookup_never_costs_the_student_the_answer(surreal_db):
    await enroll()
    qid = await new_draft()
    with patch("app.evidence.get_db", new=AsyncMock(side_effect=RuntimeError("db"))):
        async with api_client() as ac:
            assert (await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))).status_code == 200
    rows = await surreal_db.query("SELECT evidence FROM question_log")
    assert len(rows) == 3 and all(r["evidence"]["help_known"] is False for r in rows)
    assert len(await surreal_db.query("SELECT id FROM knowledge_state")) >= 1


@pytest.mark.asyncio
async def test_flashcard_logs_the_same_context(surreal_db):
    from app.rewards import item_key
    from app.routers.flashcards import _review_card

    await enroll()
    await ask_tutor(surreal_db, "Sorting", strategy="worked_example")
    deck = {"id": "flashcard_set:x", "course_code": COURSE, "topic": "Sorting",
            "cards": [{"question": "What is a heap?", "answer": "A tree", "bloom_level": 2}]}
    user = {"email": STUDENT, "role": "student", "name": "S"}
    for _ in range(2):  # the repeat in one session is ignored
        await _review_card(deck, 0, True, user, "fc-1", latency_ms=1200)
    [row] = await surreal_db.query("SELECT * FROM question_log")
    assert (row["source"], row["item_id"], row["bloom_level"]) == ("flashcard", item_key("What is a heap?"), 2)
    assert row["p_predicted"] == pytest.approx(kt.predict_correct(kt.P_INIT, "flashcard"))
    assert row["evidence"]["topic_help_strategy"] == "worked_example"
    assert (row["evidence"]["client_latency_ms"], row["evidence"]["session_id"]) == (1200, "fc-1")
