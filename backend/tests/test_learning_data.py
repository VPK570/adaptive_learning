"""Issue #98: server-side learning_event / llm_call capture and server-graded quizzes."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx
import pytest

STUDENT = "student98@test.com"
COURSE = "LD101"


@asynccontextmanager
async def api_client(email=STUDENT, role="student"):
    from app.auth import create_access_token
    from app.knowledge_state import KnowledgeStateManager
    from server import app

    app.state.knowledge_state = KnowledgeStateManager()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': email, 'role': role})}"}
    user = {"email": email, "role": role, "is_active": True}
    transport = httpx.ASGITransport(app=app)
    with patch("server.get_user_by_email", new=AsyncMock(return_value=user)):
        async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as ac:
            yield ac


async def _enroll():
    from app.courses import create_course, set_enrollments

    await create_course(COURSE, "Learning Data", "", owner_email="faculty@test.com")
    await set_enrollments(STUDENT, [COURSE], assigned_by="admin@test.com")


def _questions(n=3):
    return [
        {
            "question": f"What is {i}?",
            "options": ["a", "b", "c", "d"],
            "correct_index": i % 4,
            "explanation": f"because {i}",
            "bloom_level": 2,
        }
        for i in range(n)
    ]


async def _events(db, event_type):
    return await db.query(
        "SELECT * FROM learning_event WHERE event_type = $t ORDER BY created_at", {"t": event_type}
    ) or []


async def _start(questions=None):
    from app.routers.quiz import _clean_questions, _start_quiz

    return await _start_quiz(STUDENT, COURSE, "Topic A", [2], _clean_questions(questions or _questions()))


# ── Quiz ──


@pytest.mark.asyncio
async def test_generate_persists_quiz_and_hides_answer_key(surreal_db):
    import json

    from server import app

    await _enroll()
    app.state.rag = AsyncMock()
    app.state.rag.retrieve_many = AsyncMock(return_value=[{"text": "notes"}])
    with patch("app.routers.quiz.enhanced_queries", new=AsyncMock(return_value=[])), \
         patch("app.routers.quiz.build_course_context", new=AsyncMock(return_value={})), \
         patch("app.routers.quiz.client.chat", new=AsyncMock(return_value=json.dumps(_questions(2)))), \
         patch("app.routers.quiz.settings.BLOOM_VALIDATION_ENABLED", False):
        async with api_client() as ac:
            resp = await ac.post("/quiz", json={"course_code": COURSE, "topic": "Topic A", "count": 2})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "in_progress" and body["quiz_id"].startswith("quiz:")
    assert len(body["questions"]) == 2
    for q in body["questions"]:
        assert "correct_index" not in q and "explanation" not in q

    rows = await surreal_db.query("SELECT * FROM quiz")
    assert rows[0]["status"] == "in_progress"
    assert rows[0]["questions"][1]["correct_index"] == 1


@pytest.mark.asyncio
async def test_answer_is_graded_server_side_and_logged(surreal_db):
    await _enroll()
    quiz = await _start()
    qid = quiz["quiz_id"]
    async with api_client() as ac:
        right = await ac.post(f"/quiz/{qid}/answer", json={"question_index": 1, "selected_index": 1})
        wrong = await ac.post(f"/quiz/{qid}/answer", json={"question_index": 2, "selected_index": 0, "client_latency_ms": 1234})
    assert right.json()["is_correct"] is True
    assert right.json()["explanation"] == "because 1"
    assert wrong.json()["is_correct"] is False
    assert wrong.json()["correct_index"] == 2

    events = await _events(surreal_db, "quiz_question_answered")
    assert [e["is_correct"] for e in events] == [True, False]
    e = events[1]
    assert e["user_id"] == STUDENT and e["course_code"] == COURSE
    assert e["answer_given"] == "a" and e["answer_expected"] == "c"
    assert e["attempt_no"] == 1 and e["bloom_level"] == 2
    assert isinstance(e["latency_ms"], int) and e["latency_ms"] >= 0
    assert e["metadata"]["client_latency_ms"] == 1234

    # Double-write keeps question_log readers working.
    qlog = await surreal_db.query("SELECT * FROM question_log WHERE student_id = $s", {"s": STUDENT})
    assert len(qlog) == 2


@pytest.mark.asyncio
async def test_answer_is_idempotent_and_validated(surreal_db):
    await _enroll()
    qid = (await _start())["quiz_id"]
    async with api_client() as ac:
        first = await ac.post(f"/quiz/{qid}/answer", json={"question_index": 0, "selected_index": 0})
        again = await ac.post(f"/quiz/{qid}/answer", json={"question_index": 0, "selected_index": 3})
        bad_q = await ac.post(f"/quiz/{qid}/answer", json={"question_index": 9, "selected_index": 0})
        bad_opt = await ac.post(f"/quiz/{qid}/answer", json={"question_index": 1, "selected_index": 7})
    assert first.json()["recorded"] is True and first.json()["is_correct"] is True
    assert again.json()["recorded"] is False
    assert again.json()["selected_index"] == 0  # the first answer stands
    assert bad_q.status_code == 400 and bad_opt.status_code == 400
    assert len(await _events(surreal_db, "quiz_question_answered")) == 1


@pytest.mark.asyncio
async def test_other_user_cannot_answer(surreal_db):
    await _enroll()
    qid = (await _start())["quiz_id"]
    async with api_client(email="intruder@test.com") as ac:
        resp = await ac.post(f"/quiz/{qid}/answer", json={"question_index": 0, "selected_index": 0})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_save_scores_from_stored_answers_once(surreal_db):
    await _enroll()
    qid = (await _start())["quiz_id"]
    async with api_client() as ac:
        await ac.post(f"/quiz/{qid}/answer", json={"question_index": 0, "selected_index": 0})
        await ac.post(f"/quiz/{qid}/answer", json={"question_index": 1, "selected_index": 0})
        first = await ac.post("/quiz/save", json={"quiz_id": qid})
        second = await ac.post("/quiz/save", json={"quiz_id": qid})
        late = await ac.post(f"/quiz/{qid}/answer", json={"question_index": 2, "selected_index": 2})
        saved = await ac.get("/quiz/saved", params={"course": COURSE})

    assert first.json()["score"] == 1 and first.json()["total"] == 3 and first.json()["answered"] == 2
    assert first.json()["first_completion"] is True
    assert second.json()["first_completion"] is False and second.json()["score"] == 1
    assert late.status_code == 409
    assert len(await _events(surreal_db, "quiz_completed")) == 1
    assert [q["id"] for q in saved.json()] == [qid]
    qs = saved.json()[0]["questions"]
    assert "correct_index" in qs[0] and "correct_index" in qs[1]
    # never answered: the key stays hidden, or a save-then-retake would hand out the answers
    assert "correct_index" not in qs[2] and "explanation" not in qs[2]


@pytest.mark.asyncio
async def test_in_progress_quizzes_hidden_from_history(surreal_db):
    await _enroll()
    await _start()
    async with api_client() as ac:
        saved = await ac.get("/quiz/saved", params={"course": COURSE})
    assert saved.json() == []


@pytest.mark.asyncio
async def test_retake_tracks_attempts(surreal_db):
    await _enroll()
    qid = (await _start())["quiz_id"]
    async with api_client() as ac:
        await ac.post(f"/quiz/{qid}/answer", json={"question_index": 0, "selected_index": 1})
        await ac.post("/quiz/save", json={"quiz_id": qid})
        retake = await ac.post(f"/quiz/{qid}/retake")
        new_id = retake.json()["quiz_id"]
        await ac.post(f"/quiz/{new_id}/answer", json={"question_index": 0, "selected_index": 0})
    assert new_id != qid
    assert "correct_index" not in retake.json()["questions"][0]

    events = await _events(surreal_db, "quiz_question_answered")
    assert [e["attempt_no"] for e in events] == [1, 2]
    assert events[1]["retry_of"] == str(events[0]["id"])
    assert events[0]["item_id"] == events[1]["item_id"]


# ── Flashcards ──


async def _flashcard_set(db):
    cards = [{"question": "Q1", "answer": "A1", "bloom_level": 1}, {"question": "Q2", "answer": "A2", "bloom_level": 3}]
    rows = await db.query(
        "CREATE flashcard_set CONTENT { user_id: $u, course_code: $c, topic: 'Cards', cards: $cards }",
        {"u": STUDENT, "c": COURSE, "cards": cards},
    )
    return str(rows[0]["id"])


@pytest.mark.asyncio
async def test_flashcard_review_logs_each_card_once_per_session(surreal_db):
    await _enroll()
    set_id = await _flashcard_set(surreal_db)
    async with api_client() as ac:
        r1 = await ac.post(f"/flashcards/saved/{set_id}/review", json={"card_index": 0, "rating": "good", "session_id": "s1", "latency_ms": 900})
        dup = await ac.post(f"/flashcards/saved/{set_id}/review", json={"card_index": 0, "rating": "again", "session_id": "s1"})
        r2 = await ac.post(f"/flashcards/saved/{set_id}/review", json={"card_index": 0, "rating": "again", "session_id": "s2"})
        bad = await ac.post(f"/flashcards/saved/{set_id}/review", json={"card_index": 5, "rating": "good"})
        agg = await ac.post(f"/flashcards/saved/{set_id}/record", json={"known_count": 1, "total": 2})
    assert r1.json()["recorded"] is True
    assert dup.json()["recorded"] is False
    assert r2.json()["attempt_no"] == 2
    assert bad.status_code == 400
    assert agg.json()["last_recall"] == 50

    events = await _events(surreal_db, "flashcard_reviewed")
    assert [(e["is_correct"], e["attempt_no"]) for e in events] == [(True, 1), (False, 2)]
    assert events[0]["latency_ms"] == 900
    # Aggregate-only /record doesn't add review events.
    assert len(events) == 2


@pytest.mark.asyncio
async def test_flashcard_record_with_results_logs_reviews(surreal_db):
    await _enroll()
    set_id = await _flashcard_set(surreal_db)
    async with api_client() as ac:
        resp = await ac.post(f"/flashcards/saved/{set_id}/record", json={"known_count": 1, "total": 2, "results": [True, False]})
    assert resp.status_code == 200
    events = await _events(surreal_db, "flashcard_reviewed")
    assert [(e["is_correct"], e["bloom_level"]) for e in events] == [(True, 1), (False, 3)]


# ── Chat feedback ──


@pytest.mark.asyncio
async def test_message_feedback_writes_event_without_mastery(surreal_db):
    from app.chat_history import add_message

    await _enroll()
    msg_id = await add_message(COURSE, "sess", "assistant", "An answer", user_id=STUDENT, topic="T")
    async with api_client() as ac:
        resp = await ac.post(f"/chat/message/{msg_id}/feedback", json={"helpful": True})
    assert resp.status_code == 200
    events = await _events(surreal_db, "chat_feedback")
    assert len(events) == 1 and events[0]["metadata"]["helpful"] is True
    assert events[0]["course_code"] == COURSE and events[0]["topic_id"] == "T"
    assert await surreal_db.query("SELECT * FROM knowledge_state") == []


# ── llm_call ──


@pytest.mark.asyncio
async def test_chat_records_llm_call_with_usage_and_context(surreal_db):
    from app.learning_data import bind_llm_context
    from app.provider_router import router

    reply = {"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 12, "completion_tokens": 3}}
    bind_llm_context(STUDENT, COURSE)
    with patch.object(router, "_api_post", new=AsyncMock(return_value=reply)):
        out = await router.chat([{"role": "user", "content": "hello"}], max_tokens=50, purpose="quiz")
    assert out == "hi"
    rows = await surreal_db.query("SELECT * FROM llm_call")
    assert len(rows) == 1
    row = rows[0]
    assert row["purpose"] == "quiz" and row["prompt_id"] == "quiz" and row["prompt_version"] == "unversioned"
    assert row["user_id"] == STUDENT and row["course_code"] == COURSE
    assert row["prompt_tokens"] == 12 and row["completion_tokens"] == 3
    assert row["response_text"] == "hi" and row["max_tokens"] == 50
    assert row["prompt_messages"][0]["content"] == "hello"
    assert "cost_usd" not in row  # unknown → left empty


@pytest.mark.asyncio
async def test_failed_schema_call_records_error(surreal_db):
    from app.provider_router import router

    with patch.object(router, "_api_post", new=AsyncMock(side_effect=ValueError("boom"))), \
         patch("app.provider_router.asyncio.sleep", new=AsyncMock()):
        with pytest.raises(ValueError):
            await router.chat_with_schema([{"role": "user", "content": "x"}], {"type": "object"}, purpose="gatekeeper")
    rows = await surreal_db.query("SELECT * FROM llm_call")
    assert rows[0]["purpose"] == "gatekeeper" and "boom" in rows[0]["error"]


# ── Authoritative out_of_scope from the query engine ──


async def _run_engine(gate, stream_fails=False, cancel_after_first=False):
    from app.query_engine import QueryEngine

    engine = QueryEngine()
    chunks = [{"text": "Ohm's law", "source_title": "Notes", "page": 1, "content_type": "text", "distance": 0.2, "topic": "Circuits"}]

    async def fake_stream(*args, **kwargs):
        log = kwargs.get("log")
        if log is not None:
            log.update({"purpose": "tutor", "model": "m", "response_text": "V = IR", "latency_ms": 5})
        if stream_fails:
            raise ValueError("provider down")
        yield {"type": "content", "content": "V = IR"}

    with patch.object(engine, "_get_course_context", new=AsyncMock(return_value={"course_name": "X"})), \
         patch.object(engine, "_retrieve_and_build_messages", new=AsyncMock(return_value=(chunks, [{"role": "user", "content": "q"}]))), \
         patch("app.query_engine.gatekeeper.check_and_enrich", new=AsyncMock(return_value=gate)), \
         patch("app.query_engine.client.chat", new=AsyncMock(return_value="")), \
         patch("app.query_engine.client.stream", new=fake_stream), \
         patch("app.query_engine.verifier.verify_answer", new=AsyncMock(return_value=(True, None))), \
         patch("app.query_engine.resolve_cited_file_urls", new=AsyncMock(side_effect=lambda c, _cc: c)):
        gen = engine.query_stream("q", COURSE, "X")
        out = []
        async for c in gen:
            out.append(c)
            if cancel_after_first and c["type"] == "content":
                await gen.aclose()
                return None
    return [c for c in out if c["type"] == "metadata"][0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case, gate, expected",
    [
        ("on_syllabus", (True, "q", None), False),
        ("out_of_scope", (False, "q", "Not covered"), True),
        ("small_talk_rejected_by_gatekeeper", (False, "hi", "Ask about the course"), True),
        ("gatekeeper_failed", (None, "q", None), None),
    ],
)
async def test_out_of_scope_comes_from_gatekeeper(surreal_db, case, gate, expected):
    meta = await _run_engine(gate)
    assert meta["out_of_scope"] is expected, case
    assert meta["gatekeeper_failed"] is (gate[0] is None)
    assert meta["refused"] is False

    rows = await surreal_db.query("SELECT * FROM llm_call WHERE purpose = 'tutor'")
    assert len(rows) == 1
    row = rows[0]
    assert str(row["id"]) == meta["llm_call_id"]
    assert row.get("out_of_scope") is expected
    assert row["verified"] is True and row["response_text"] == "V = IR"
    assert row["retrieval"][0]["source_title"] == "Notes" and row["retrieval"][0]["score"] == pytest.approx(0.8)


@pytest.mark.asyncio
async def test_generation_failure_is_flagged(surreal_db):
    meta = await _run_engine((True, "q", None), stream_fails=True)
    assert meta["generation_error"] is True
    assert meta["out_of_scope"] is False


@pytest.mark.asyncio
async def test_log_query_does_not_guess_scope_from_text(surreal_db):
    from app.analytics import log_query

    await log_query("q", COURSE, "This topic is not covered in your notes.")
    await log_query("q2", COURSE, "Answer", out_of_scope=True)
    rows = await surreal_db.query("SELECT question, out_of_scope FROM query_log ORDER BY question")
    assert [r["out_of_scope"] for r in rows] == [False, True]


@pytest.mark.asyncio
async def test_cancelled_answer_still_records_llm_call(surreal_db):
    await _run_engine((True, "q", None), cancel_after_first=True)
    rows = await surreal_db.query("SELECT * FROM llm_call WHERE purpose = 'tutor'")
    assert len(rows) == 1
    assert rows[0]["error"] == "cancelled" and rows[0]["out_of_scope"] is False
