"""Quiz and flashcard flows: generated content, grading, saves that race or fail, repeat submits."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routers.flashcards import _clean_cards
from app.routers.quiz import _valid_questions
from tests.test_learning_data import (
    COURSE,
    STUDENT,
    api_client,
    enroll,
    events,
    flashcard_set,
    new_draft,
    questions,
    save_body,
)


def _q(**over):
    return {"question": "Q?", "options": ["a", "b", "c", "d"], "correct_index": 1, "bloom_level": 2, **over}


# ── Generated content ──


@pytest.mark.parametrize("bad", [
    _q(options=["a", "a", "b", "c"]),        # which "a" is right?
    _q(options=["a", "", "b", "c"]), _q(options=["a", None, "b"]), _q(options="abcd"), _q(options=["a"]),
    _q(correct_index=4), _q(correct_index=-1), _q(correct_index=None), _q(correct_index=True),
    _q(correct_index=1.5), _q(correct_index=float("inf")),
    _q(question=["Q?"]), _q(question="  "), "Q?", None,
])
def test_unusable_questions_are_dropped(bad):
    assert _valid_questions([bad]) == []


def test_usable_questions_are_normalised_deduplicated_and_trimmed():
    raw = [_q(correct_index="2", bloom_level=9), _q(question=" q? "), _q(question="Other", bloom_level="x"),
           _q(question="Third")]
    got = _valid_questions({"questions": raw}, count=2)
    assert [(q["question"], q["correct_index"], q["bloom_level"]) for q in got] == [("Q?", 2, 6), ("Other", 1, 2)]


def test_cards_are_reduced_to_their_fields():
    cards = [{"question": " Q ", "answer": 4, "bloom_level": "7", "extra": "x"}, {"question": "Q"}, "card",
             {"question": {"a": 1}, "answer": "A"}]
    assert _clean_cards(cards) == [{"question": "Q", "answer": "4", "bloom_level": 6}]
    assert _clean_cards(None) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/quiz", "/flashcards"])
@pytest.mark.parametrize("reply", ["not json", "[]", ValueError("provider said: secret detail")])
async def test_failed_generation_is_a_plain_502(surreal_db, path, reply):
    from server import app

    await enroll()
    rag = SimpleNamespace(retrieve_many=AsyncMock(return_value=[{"text": "material"}]))
    chat = AsyncMock(side_effect=[reply])
    async with api_client() as ac:
        with patch.object(app.state, "rag", rag, create=True), patch("app.routers.quiz.client.chat", new=chat):
            resp = await ac.post(path, json={"course_code": COURSE, "topic": "T"})
    assert resp.status_code == 502 and "secret" not in resp.text


# ── Quiz ──


@pytest.mark.asyncio
async def test_odd_answers_grade_as_unanswered(surreal_db):
    await enroll()
    qid = await new_draft(questions(4))
    body = json.dumps(save_body(qid, ["@", 99, None, -7])).replace('"@"', "1e999")
    async with api_client() as ac:
        resp = await ac.post("/quiz/save", content=body, headers={"content-type": "application/json"})
    assert resp.status_code == 200, resp.text
    assert [q["user_answer_index"] for q in resp.json()["questions"]] == [-1] * 4
    assert not await surreal_db.query("SELECT * FROM question_log")


@pytest.mark.asyncio
async def test_blank_quiz_counts_toward_nothing(surreal_db):
    await enroll()
    async with api_client() as ac:
        blank = (await ac.post("/quiz/save", json=save_body(await new_draft(), [-1, -1, -1]))).json()
        assert blank["rewards"] is None
        real = (await ac.post("/quiz/save", json=save_body(await new_draft(), [3, 3, 3]))).json()
    assert [b["code"] for b in real["rewards"]["new_badges"]] == ["first_quiz"]
    from app.rewards import _badge_met
    with patch("app.rewards._count", new=AsyncMock(side_effect=_count_spy)) as count:
        assert not await _badge_met("quiz_10", STUDENT, COURSE, {}, {})
    assert count.await_count == 1


async def _count_spy(sql, params):
    from app.db import get_db
    n = (await (await get_db()).query(sql, params))[0]["n"]
    assert n == 1  # the blank quiz is not counted
    return n


@pytest.mark.asyncio
async def test_concurrent_saves_store_and_grade_once(surreal_db):
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        replies = await asyncio.gather(*(ac.post("/quiz/save", json=save_body(qid, [0, 1, 2])) for _ in range(6)))
    assert {r.status_code for r in replies} == {200}
    assert len({r.json()["id"] for r in replies}) == 1
    assert sum(1 for r in replies if r.json()["rewards"]) == 1
    assert len(await events(surreal_db, "quiz_completed")) == 1
    assert len(await surreal_db.query("SELECT id FROM reward_event")) == 3
    assert len(await surreal_db.query("SELECT id FROM quiz")) == 1
    assert len(await surreal_db.query("SELECT id FROM question_log")) == 3


@pytest.mark.asyncio
async def test_failed_store_keeps_the_draft(surreal_db):
    """The attempt used to be deleted before the quiz was written, so an error lost it for good."""
    from app.courses import TransactionError
    from app.routers.quiz import _claim_and_store

    qid = await new_draft()
    with pytest.raises(TransactionError):
        await _claim_and_store(qid, STUDENT, {"user_id": STUDENT, "course_code": COURSE, "score": "not an int"})
    assert len(await surreal_db.query("SELECT id FROM quiz_draft")) == 1
    assert not await surreal_db.query("SELECT id FROM quiz")


@pytest.mark.asyncio
async def test_replay_returns_only_the_owners_saved_quiz(surreal_db):
    from app.courses import set_enrollments

    await enroll()
    await enroll("other@test.com")
    await enroll(course="LD102")
    await set_enrollments(STUDENT, [COURSE, "LD102"], assigned_by="admin@test.com")
    qid = await new_draft()
    async with api_client() as ac:
        saved = (await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))).json()
        wrong_course = await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2], course="LD102"))
        never_existed = await ac.post("/quiz/save", json=save_body("quiz_draft:nope", [0]))
    async with api_client("other@test.com") as ac:
        foreign = await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))
    async with api_client() as ac:
        await ac.delete(f"/quiz/saved/{saved['id']}")
        deleted = await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))
    assert [r.status_code for r in (wrong_course, never_existed, foreign, deleted)] == [404] * 4


@pytest.mark.asyncio
async def test_mastery_failure_does_not_fail_the_save(surreal_db):
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        with patch("app.knowledge_state.KnowledgeStateManager.update_state", side_effect=RuntimeError("db")):
            resp = await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))
    assert resp.status_code == 200 and resp.json()["score"] == 3


@pytest.mark.asyncio
async def test_retake_is_weaker_evidence_and_never_a_badge(surreal_db):
    await enroll()
    async with api_client() as ac:
        first = (await ac.post("/quiz/save", json=save_body(await new_draft(), [3, 3, 3]))).json()
        draft = (await ac.post(f"/quiz/saved/{first['id']}/retake")).json()["quiz_id"]
        again = (await ac.post("/quiz/save", json=save_body(draft, [0, 1, 2]))).json()
        # a retake can itself be retaken, and is still a retake
        second = (await ac.post(f"/quiz/saved/{again['id']}/retake")).json()["quiz_id"]
        await ac.post("/quiz/save", json=save_body(second, [0, 1, 2]))
    assert "perfect_quiz" not in [b["code"] for b in again["rewards"]["new_badges"]]
    rows = await surreal_db.query("SELECT retake_of, created_at FROM quiz ORDER BY created_at")
    assert [r.get("retake_of") for r in rows] == [None, first["id"], again["id"]]
    sources = await surreal_db.query("SELECT source, count() AS n FROM question_log GROUP BY source")
    assert {r["source"]: r["n"] for r in sources} == {"quiz": 3, "quiz_retake": 6}


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["quiz:a b", "quiz:", "quiz:x;DELETE quiz", "nonsense", "user:abc", "quiz:⟨a"])
async def test_malformed_ids_are_not_found(surreal_db, bad):
    from urllib.parse import quote

    await enroll()
    seg = quote(bad, safe="")
    async with api_client() as ac:
        replies = [
            await ac.get(f"/quiz/saved/{seg}"), await ac.post(f"/quiz/saved/{seg}/retake"),
            await ac.delete(f"/quiz/saved/{seg}"), await ac.delete(f"/flashcards/saved/{seg}"),
            await ac.post(f"/flashcards/saved/{seg}/review", json={"card_index": 0, "rating": "good"}),
            await ac.post(f"/flashcards/saved/{seg}/record", json={"known_count": 1, "total": 1}),
        ]
    assert [r.status_code for r in replies] == [404] * 6


# ── Flashcards ──


@pytest.mark.asyncio
async def test_record_counts_a_session_once(surreal_db):
    await enroll()
    set_id = await flashcard_set(surreal_db)
    body = {"known_count": 1, "total": 2, "results": [True, False], "session_id": "s1"}
    async with api_client() as ac:
        replies = await asyncio.gather(*(ac.post(f"/flashcards/saved/{set_id}/record", json=body) for _ in range(4)))
        assert {r.status_code for r in replies} == {200}
        final = (await ac.post(f"/flashcards/saved/{set_id}/record",
                               json={**body, "results": [True, True], "known_count": 2, "session_id": "s2"})).json()
    assert final["times_studied"] == 2 and final["best_recall"] == 100
    assert len(await events(surreal_db, "flashcards_studied")) == 2
    assert len(await surreal_db.query("SELECT id FROM question_log")) == 4


@pytest.mark.asyncio
async def test_record_needs_course_access(surreal_db):
    set_id = await flashcard_set(surreal_db)  # owned, but the student is not enrolled any more
    async with api_client() as ac:
        resp = await ac.post(f"/flashcards/saved/{set_id}/record", json={"known_count": 1, "total": 2})
    assert resp.status_code in (403, 404)


@pytest.mark.asyncio
@pytest.mark.parametrize("cards", [[], [{"question": "Q"}], [{"question": "Q", "answer": "A"}] * 201])
async def test_unusable_sets_are_not_saved(surreal_db, cards):
    await enroll()
    async with api_client() as ac:
        resp = await ac.post("/flashcards/save", json={"course_code": COURSE, "topic": "T", "cards": cards})
    assert resp.status_code == 400
    assert not await surreal_db.query("SELECT id FROM flashcard_set")
