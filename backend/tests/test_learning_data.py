"""#98: learning events and llm_call rows written server-side, on main's quiz flow."""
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
    with patch("server.get_user_cached", new=AsyncMock(return_value=user)):
        async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as ac:
            yield ac


async def enroll(email=STUDENT, course=COURSE):
    from app.courses import create_course, set_enrollments
    from app.db import get_db

    db = await get_db()
    if not await db.query("SELECT * FROM course WHERE course_code = $c", {"c": course}):
        await create_course(course, "Learning Data", "", owner_email="faculty@test.com")
    await set_enrollments(email, [course], assigned_by="admin@test.com")


def questions(n=3, bloom=2, prefix="What is"):
    return [
        {"question": f"{prefix} {i}?", "options": ["a", "b", "c", "d"], "correct_index": i % 4,
         "explanation": f"because {i}", "bloom_level": bloom}
        for i in range(n)
    ]


async def new_draft(qs=None, email=STUDENT, course=COURSE, topic="Topic A") -> str:
    from app.routers.quiz import _store_draft

    return await _store_draft(email, course, topic, qs or questions(), adaptive=False)


def save_body(quiz_id, answers, course=COURSE, topic="Topic A"):
    return {"course_code": course, "topic": topic, "quiz_id": quiz_id,
            "questions": [{"question": "", "user_answer_index": a} for a in answers]}


async def events(db, event_type, email=STUDENT):
    return await db.query(
        "SELECT * FROM learning_event WHERE event_type = $t AND student_id = $s ORDER BY timestamp",
        {"t": event_type, "s": email},
    ) or []


async def flashcard_set(db, cards=None, email=STUDENT, course=COURSE) -> str:
    cards = cards or [{"question": "Q1", "answer": "A1"}, {"question": "Q2", "answer": "A2", "bloom_level": 3}]
    rows = await db.query(
        "CREATE flashcard_set CONTENT { user_id: $u, course_code: $c, topic: 'Cards', cards: $cards }",
        {"u": email, "c": course, "cards": cards},
    )
    return str(rows[0]["id"])


# ── Quiz (main's /quiz/answer + /quiz/save) ──


@pytest.mark.asyncio
async def test_answer_logs_one_event_with_server_timing(surreal_db):
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        right = await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 1, "answer_index": 1})
        wrong = await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 2, "answer_index": 0})
        replay = await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 2, "answer_index": 2})
    assert right.json()["is_correct"] is True and wrong.json()["is_correct"] is False
    assert replay.json()["user_answer_index"] == 0  # locked

    evs = await events(surreal_db, "quiz_question_answered")
    assert [e["payload"]["is_correct"] for e in evs] == [True, False]  # the replay wrote nothing
    p = evs[1]["payload"]
    assert evs[1]["course_code"] == COURSE and p["quiz_id"] == qid and p["q_index"] == 2
    assert p["answer_given"] == "a" and p["answer_expected"] == "c" and p["bloom"] == 2
    assert isinstance(p["latency_ms"], int) and p["latency_ms"] >= 0
    assert p["item_id"] and p["item_id"] != evs[0]["payload"]["item_id"]


@pytest.mark.asyncio
async def test_save_logs_completion_once(surreal_db):
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        first = await ac.post("/quiz/save", json=save_body(qid, [0, 1, 0]))
        replay = await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))
    assert first.status_code == 200 and first.json()["score"] == 2
    assert replay.status_code == 200
    assert replay.json() == {**first.json(), "rewards": None}  # the stored result, not a regrade
    assert len(await surreal_db.query("SELECT id FROM question_log")) == 3
    done = await events(surreal_db, "quiz_completed")
    assert len(done) == 1
    assert done[0]["payload"]["source_id"] == qid and done[0]["payload"]["quiz_id"] == first.json()["id"]
    assert [i["correct"] for i in done[0]["payload"]["items"]] == [True, True, False]


@pytest.mark.asyncio
async def test_saved_quiz_list_and_retake_hide_answer_key(surreal_db):
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        saved_id = (await ac.post("/quiz/save", json=save_body(qid, [0, 1, 0]))).json()["id"]
        listed = await ac.get("/quiz/saved", params={"course": COURSE})
        preview = await ac.get(f"/quiz/saved/{saved_id}")
        retake = await ac.post(f"/quiz/saved/{saved_id}/retake")
        retake_id = retake.json()["quiz_id"]
        graded = await ac.post("/quiz/answer", json={"quiz_id": retake_id, "q_index": 1, "answer_index": 1})

    # The history list must not leak the answer key: a retake reuses the same questions.
    rows = listed.json()
    assert [r["id"] for r in rows] == [saved_id]
    assert "questions" not in rows[0] and rows[0]["question_count"] == 3
    assert "correct_index" not in str(rows) and "explanation" not in str(rows) and "because" not in str(rows)

    # Previewing and retaking load the questions from the server, still without the key.
    for resp in (preview, retake):
        body = resp.json()
        assert resp.status_code == 200 and len(body["questions"]) == 3
        assert "correct_index" not in str(body) and "explanation" not in str(body) and "because" not in str(body)
    assert preview.json()["quiz_id"] == saved_id
    assert retake_id.startswith("quiz_draft:")
    assert graded.json()["is_correct"] is True


@pytest.mark.asyncio
async def test_retake_answers_lock_like_a_first_attempt(surreal_db):
    """Peeking at the key on a retake (via /quiz/answer) must not let the student change the answer."""
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        saved_id = (await ac.post("/quiz/save", json=save_body(qid, [0, 0, 0]))).json()["id"]
        # Answering the saved quiz directly is no longer possible: it has no lock state.
        direct = await ac.post("/quiz/answer", json={"quiz_id": saved_id, "q_index": 1, "answer_index": 1})
        direct_save = await ac.post("/quiz/save", json=save_body(saved_id, [0, 1, 2]))
        retake_id = (await ac.post(f"/quiz/saved/{saved_id}/retake")).json()["quiz_id"]
        wrong = await ac.post("/quiz/answer", json={"quiz_id": retake_id, "q_index": 1, "answer_index": 3})
        assert wrong.json()["correct_index"] == 1            # key revealed...
        saved = await ac.post("/quiz/save", json=save_body(retake_id, [0, 1, 2]))   # ...and "used"
        again = await ac.post("/quiz/save", json=save_body(retake_id, [0, 1, 2]))
    assert direct.status_code == 409 and direct_save.status_code == 409
    assert saved.status_code == 200, saved.text
    graded = saved.json()["questions"]
    assert graded[1]["user_answer_index"] == 3 and graded[1]["is_correct"] is False   # lock won
    assert saved.json()["score"] == 2                       # q0 and q2 right, q1 locked wrong
    assert again.status_code == 200 and again.json()["questions"] == graded

    rows = await surreal_db.query("SELECT * FROM quiz WHERE retake_of = $s", {"s": saved_id})
    assert len(rows) == 1 and rows[0]["draft_id"] == retake_id
    done = await events(surreal_db, "quiz_completed")
    assert [d["payload"]["retake"] for d in done] == [False, True]
    # Retakes feed knowledge tracing as weaker evidence and don't count toward quiz badges.
    logs = await surreal_db.query("SELECT source FROM question_log WHERE student_id = $s", {"s": STUDENT})
    assert sorted({r["source"] for r in logs}) == ["quiz", "quiz_retake"]
    from app.rewards import _badge_met
    assert await _badge_met("first_quiz", STUDENT, COURSE, {}, {}) is True
    await surreal_db.query("DELETE quiz WHERE retake_of = NONE")   # only the retake is left
    assert await _badge_met("first_quiz", STUDENT, COURSE, {}, {}) is False


@pytest.mark.asyncio
async def test_saved_quiz_retake_is_owner_only(surreal_db):
    await enroll()
    await enroll(email="other98@test.com")
    qid = await new_draft()
    async with api_client() as ac:
        saved_id = (await ac.post("/quiz/save", json=save_body(qid, [0, 1, 0]))).json()["id"]
        draft = await ac.get(f"/quiz/saved/{await new_draft()}")
    async with api_client(email="other98@test.com") as other:
        stolen = await other.get(f"/quiz/saved/{saved_id}")
    assert stolen.status_code == 404
    assert draft.status_code == 404  # unsaved drafts are not retakes


# ── Flashcards ──


@pytest.mark.asyncio
async def test_flashcard_review_logs_each_card_once_per_session(surreal_db):
    await enroll()
    set_id = await flashcard_set(surreal_db)
    async with api_client() as ac:
        r1 = await ac.post(f"/flashcards/saved/{set_id}/review",
                           json={"card_index": 0, "rating": "good", "session_id": "s1", "latency_ms": 900})
        dup = await ac.post(f"/flashcards/saved/{set_id}/review",
                            json={"card_index": 0, "rating": "again", "session_id": "s1"})
        r2 = await ac.post(f"/flashcards/saved/{set_id}/review",
                           json={"card_index": 0, "rating": "again", "session_id": "s2"})
        bad = await ac.post(f"/flashcards/saved/{set_id}/review", json={"card_index": 5, "rating": "good"})
        agg = await ac.post(f"/flashcards/saved/{set_id}/record",
                            json={"known_count": 1, "total": 2, "session_id": "s2"})
    assert r1.json()["recorded"] is True and dup.json()["recorded"] is False and r2.json()["recorded"] is True
    assert bad.status_code == 400
    assert agg.json()["last_recall"] == 50

    evs = await events(surreal_db, "flashcard_reviewed")
    assert [(e["payload"]["known"], e["payload"]["session_id"]) for e in evs] == [(True, "s1"), (False, "s2")]
    assert evs[0]["payload"]["client_latency_ms"] == 900
    assert len(await events(surreal_db, "flashcards_studied")) == 1
    ks = await surreal_db.query("SELECT * FROM knowledge_state WHERE student_id = $s", {"s": STUDENT})
    assert sum(r["total_attempts"] for r in ks) == 2  # the duplicate didn't touch mastery


@pytest.mark.asyncio
async def test_flashcard_review_marks_set_studied(surreal_db):
    """Reviewing one card (without finishing the session) already marks the set as studied."""
    await enroll()
    set_id = await flashcard_set(surreal_db)
    async with api_client() as ac:
        before = (await ac.get("/flashcards/saved", params={"course": COURSE})).json()
        await ac.post(f"/flashcards/saved/{set_id}/review", json={"card_index": 0, "rating": "good", "session_id": "s1"})
        after = (await ac.get("/flashcards/saved", params={"course": COURSE})).json()
    assert before[0]["last_studied_at"] is None
    assert after[0]["last_studied_at"] is not None and after[0]["times_studied"] == 0


@pytest.mark.asyncio
async def test_flashcard_record_with_results_logs_reviews(surreal_db):
    await enroll()
    set_id = await flashcard_set(surreal_db)
    async with api_client() as ac:
        resp = await ac.post(f"/flashcards/saved/{set_id}/record",
                             json={"known_count": 1, "total": 2, "results": [True, False]})
    assert resp.status_code == 200
    evs = await events(surreal_db, "flashcard_reviewed")
    assert [(e["payload"]["known"], e["payload"]["bloom"]) for e in evs] == [(True, 1), (False, 3)]


# ── Chat ──


@pytest.mark.asyncio
async def test_message_feedback_writes_event_without_mastery(surreal_db):
    from app.chat_history import add_message

    await enroll()
    msg_id = await add_message(COURSE, "sess", "assistant", "An answer", user_id=STUDENT, topic="T")
    async with api_client() as ac:
        resp = await ac.post(f"/chat/message/{msg_id}/feedback", json={"helpful": True})
    assert resp.status_code == 200
    evs = await events(surreal_db, "answer_feedback")
    assert len(evs) == 1 and evs[0]["payload"]["helpful"] is True
    assert evs[0]["course_code"] == COURSE and evs[0]["payload"]["topic"] == "T"
    assert await surreal_db.query("SELECT * FROM knowledge_state") == []
    assert await surreal_db.query("SELECT * FROM reward_event") == []  # feedback never earns XP


@pytest.mark.asyncio
async def test_persist_turn_logs_chat_question(surreal_db):
    from app.db import get_db
    from app.routers.query import _persist_turn

    meta = {"scope": "on_subject", "out_of_scope": False, "topic": "Ohm", "verified": True,
            "trace": {"llm_call_id": "llm_call:abc"}}
    await _persist_turn({"course_code": COURSE, "session_id": "s", "question": "What is V?"}, STUDENT,
                        "V = IR", meta, [], AsyncMock(return_value="m1"), get_db)
    evs = await events(surreal_db, "chat_question")
    assert len(evs) == 1
    p = evs[0]["payload"]
    assert p["topic"] == "Ohm" and p["eligible"] is True and p["llm_call_id"] == "llm_call:abc"
    assert p["question"] == "What is V?" and p["question_key"]


# ── llm_call ──


@pytest.mark.asyncio
async def test_chat_records_llm_call_with_usage_and_context(surreal_db):
    from app.llm_calls import bind_llm_context
    from app.provider_router import router

    reply = {"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 12, "completion_tokens": 3}}
    bind_llm_context(STUDENT, COURSE)
    log: dict = {}
    with patch.object(router, "_api_post", new=AsyncMock(return_value=reply)):
        out = await router.chat([{"role": "user", "content": "hello"}], max_tokens=50, purpose="quiz", log=log)
    assert out == "hi"
    rows = await surreal_db.query("SELECT * FROM llm_call")
    assert len(rows) == 1
    row = rows[0]
    assert str(row["id"]) == log["llm_call_id"]
    assert row["purpose"] == "quiz" and row["prompt_id"] == "quiz" and row["prompt_version"] == "unversioned"
    assert row["user_id"] == STUDENT and row["course_code"] == COURSE
    assert row["prompt_tokens"] == 12 and row["completion_tokens"] == 3
    assert row["response_text"] == "hi" and row["max_tokens"] == 50
    assert row["prompt_messages"][0]["content"] == "hello"
    assert "cost_usd" not in row  # unknown -> left empty
    assert isinstance(row["latency_ms"], int)


@pytest.mark.asyncio
async def test_image_payloads_are_not_stored(surreal_db):
    from app.provider_router import router

    reply = {"choices": [{"message": {"content": "a circuit"}}]}
    with patch.object(router, "_api_post", new=AsyncMock(return_value=reply)):
        await router.chat([{"role": "user", "content": "what is this"}], purpose="tutor",
                          images=[{"b64": "QUJD" * 1000, "mime": "image/png"}])
    row = (await surreal_db.query("SELECT * FROM llm_call"))[0]
    assert "QUJD" not in str(row["prompt_messages"])


@pytest.mark.asyncio
async def test_failed_schema_call_records_error(surreal_db):
    from app.provider_router import router

    with patch.object(router, "_api_post", new=AsyncMock(side_effect=ValueError("boom"))), \
         patch("app.provider_router.asyncio.sleep", new=AsyncMock()):
        with pytest.raises(ValueError):
            await router.chat_with_schema([{"role": "user", "content": "x"}], {"type": "object"}, purpose="planner")
    rows = await surreal_db.query("SELECT * FROM llm_call")
    assert rows[0]["purpose"] == "planner" and "boom" in rows[0]["error"]


def _sse(*parts, usage=None):
    import json

    lines = [f"data: {json.dumps({'choices': [{'delta': {'content': p}}]})}\n".encode() for p in parts]
    if usage:
        lines.append(f"data: {json.dumps({'choices': [], 'usage': usage})}\n".encode())
    lines.append(b"data: [DONE]\n")
    return lines


@pytest.mark.asyncio
async def test_stream_records_llm_call_and_annotation(surreal_db):
    from app.llm_calls import annotate_llm_call
    from app.provider_router import router

    async def fake_stream(*a, **k):
        for line in _sse("V = ", "IR", usage={"prompt_tokens": 7, "completion_tokens": 2}):
            yield line

    log: dict = {}
    with patch.object(router, "_api_post_stream", new=fake_stream):
        text = "".join([c["content"] async for c in router.stream([{"role": "user", "content": "q"}],
                                                                  purpose="tutor", log=log)])
    assert text == "V = IR"
    assert log["llm_call_id"]  # available as soon as the caller's loop ends
    await annotate_llm_call(log["llm_call_id"], retrieval=[{"source_title": "Notes", "score": 0.8}],
                            citations=[{"source_title": "Notes"}], verified=True, out_of_scope=False)
    row = (await surreal_db.query("SELECT * FROM llm_call"))[0]
    assert row["response_text"] == "V = IR" and row["completion_tokens"] == 2
    assert row["retrieval"][0]["source_title"] == "Notes" and row["verified"] is True
    assert row["out_of_scope"] is False


@pytest.mark.asyncio
async def test_cancelled_stream_still_records_llm_call(surreal_db):
    import asyncio

    from app.provider_router import router

    async def fake_stream(*a, **k):
        for line in _sse("one ", "two ", "three"):
            yield line

    with patch.object(router, "_api_post_stream", new=fake_stream):
        gen = router.stream([{"role": "user", "content": "q"}], purpose="tutor")
        first = await gen.__anext__()
        await gen.aclose()
    assert first["content"] == "one "
    for _ in range(50):
        rows = await surreal_db.query("SELECT * FROM llm_call")
        if rows:
            break
        await asyncio.sleep(0.02)
    assert rows and rows[0]["error"] == "cancelled" and rows[0]["response_text"] == "one "


# ── Course delete ──


@pytest.mark.asyncio
async def test_course_delete_removes_learning_and_reward_rows(surreal_db):
    from app.courses import delete_course
    from app.rewards import award

    for code in ("GONE101", "STAY101"):
        await enroll(course=code)
        await award({"email": STUDENT, "role": "student"}, code, "quiz_correct", 10, "quiz_question", "q1")
        await surreal_db.query("CREATE llm_call CONTENT { course_code: $c, purpose: 'tutor', prompt_id: 'tutor', "
                               "prompt_version: 'v' }", {"c": code})
        await surreal_db.query("CREATE user_badge CONTENT { user_id: $u, course_code: $c, badge_code: 'first_quiz' }",
                               {"u": STUDENT, "c": code})
    await delete_course("GONE101")
    for table in ("llm_call", "reward_event", "student_reward", "user_badge", "learning_event"):
        assert not await surreal_db.query(f"SELECT * FROM {table} WHERE course_code = 'GONE101'"), table
        assert await surreal_db.query(f"SELECT * FROM {table} WHERE course_code = 'STAY101'"), table


@pytest.mark.asyncio
async def test_course_cascade_event_covers_reward_tables(surreal_db):
    """The DB-level cascade (0002 migration) also clears the new tables when a course row is deleted."""
    from app.rewards import award

    await enroll(course="EVT101")
    await award({"email": STUDENT, "role": "student"}, "EVT101", "quiz_correct", 10, "quiz_question", "q1")
    await surreal_db.query("CREATE llm_call CONTENT { course_code: 'EVT101', purpose: 'x', prompt_id: 'x', "
                           "prompt_version: 'v' }")
    await surreal_db.query("DELETE course WHERE course_code = 'EVT101'")
    for table in ("llm_call", "reward_event", "student_reward"):
        assert not await surreal_db.query(f"SELECT * FROM {table} WHERE course_code = 'EVT101'"), table


# ── llm_call context outside the tutor/quiz/flashcard routers ──

FACULTY = "faculty@test.com"


async def _llm_rows(db, purpose):
    return await db.query("SELECT * FROM llm_call WHERE purpose = $p", {"p": purpose}) or []


@pytest.mark.asyncio
async def test_paper_generation_llm_calls_carry_course_and_are_cascaded(surreal_db):
    from app.courses import delete_course
    from app.llm_calls import current_llm_context
    from app.provider_router import router
    from server import app

    await enroll(course="PAP101")
    app.state.rag = AsyncMock()
    app.state.rag.retrieve = AsyncMock(return_value=[{"text": "Ohm's law", "source_title": "Notes", "page": 1}])
    reply = {"choices": [{"message": {"content": "{}"}}]}  # not a valid paper: both attempts are logged
    body = {"course_code": "PAP101", "sections": [
        {"name": "A", "question_type": "short_answer", "count": 1, "marks_per_question": 5}]}
    with patch.object(router, "_api_post", new=AsyncMock(return_value=reply)), \
         patch("app.provider_router.asyncio.sleep", new=AsyncMock()):
        async with api_client(email=FACULTY, role="faculty") as ac:
            resp = await ac.post("/generate-paper", json=body)
    assert resp.status_code == 502, resp.text
    rows = await _llm_rows(surreal_db, "paper")
    assert rows and all(r["course_code"] == "PAP101" and r["user_id"] == FACULTY for r in rows)
    assert current_llm_context() == {}  # bound inside the request only

    await delete_course("PAP101")
    assert await _llm_rows(surreal_db, "paper") == []


class TestIngestionLlmContext:
    """Celery ingestion tasks bind course + uploader around their run, and unbind after."""

    @pytest.fixture
    def worker(self, monkeypatch, tmp_path):
        import asyncio

        from app import tasks
        from app.db import SurrealDBManager

        loop = asyncio.new_event_loop()
        monkeypatch.setattr(tasks, "_worker_loop", loop)
        monkeypatch.setattr(tasks.settings, "STORAGE_DIR", str(tmp_path))
        monkeypatch.setattr(tasks.settings, "PDFS_DIR", str(tmp_path / "pdfs"))
        monkeypatch.setattr(tasks, "_persist_outcome", lambda *a, **k: None)
        for task in (tasks.ingest_pdf_task, tasks.ingest_curriculum_task):
            monkeypatch.setattr(type(task._get_current_object()), "update_state", lambda self, **kw: None)
        SurrealDBManager._instance = None  # the DB connection belongs to the worker's loop

        def run(coro):
            return loop.run_until_complete(coro)

        yield tasks, run, tmp_path
        run(SurrealDBManager.reset())
        loop.close()

    def test_ingestion_llm_calls_carry_course_and_are_cascaded(self, worker):
        from app.courses import delete_course
        from app.db import get_db
        from app.llm_calls import current_llm_context
        from app.provider_router import router
        from app.topics import extract_extra_topics_llm

        tasks, run, tmp = worker
        run(enroll(course="ING101"))
        db = run(get_db())
        run(db.query("DELETE llm_call"))

        async def fake_ingest_pdf(**kw):  # the real topic-suggestion LLM helper, as ingest_pdf calls it
            await extract_extra_topics_llm([{"page_start": 1, "page_end": 1, "text": "x"}], kw["course_code"])
            return {"status": "ok"}

        async def fake_ingest_curriculum(**kw):
            await router.chat([{"role": "user", "content": "syllabus"}], purpose="curriculum")
            return {"status": "ok"}

        reply = {"choices": [{"message": {"content": '{"extra_topics": []}'}}]}
        pdf = tmp / "ingest_a.pdf"
        pdf.write_bytes(b"%PDF-1.4 llm-ctx")
        syllabus = tmp / "curriculum_a.pdf"
        syllabus.write_bytes(b"%PDF-1.4 syllabus")
        with patch.object(router, "_api_post", new=AsyncMock(return_value=reply)), \
             patch("app.rag.RAGPipeline") as rag_cls, patch("app.curriculum.CurriculumManager") as cm_cls:
            rag_cls.return_value.ingest_pdf = fake_ingest_pdf
            cm_cls.return_value.ingest_curriculum = fake_ingest_curriculum
            pdf_out = tasks.ingest_pdf_task.apply(kwargs={
                "course_code": "ING101", "document_title": "Doc", "filepath": str(pdf), "owner_email": FACULTY})
            cur_out = tasks.ingest_curriculum_task.apply(kwargs={
                "course_code": "ING101", "document_title": "Syl", "filepath": str(syllabus)})  # no owner: course only
        assert pdf_out.successful(), pdf_out.traceback
        assert cur_out.successful(), cur_out.traceback
        assert current_llm_context() == {}  # nothing leaks into the next task on this worker thread

        rows = run(db.query("SELECT purpose, course_code, user_id FROM llm_call"))
        by_purpose = {r["purpose"]: r for r in rows}
        assert by_purpose["topics"]["course_code"] == "ING101" and by_purpose["topics"]["user_id"] == FACULTY
        assert by_purpose["curriculum"]["course_code"] == "ING101" and by_purpose["curriculum"].get("user_id") is None

        run(delete_course("ING101"))
        assert run(db.query("SELECT * FROM llm_call WHERE course_code = 'ING101'")) == []


def test_llm_context_block_resets_on_error():
    from app.llm_calls import current_llm_context, llm_context

    with pytest.raises(RuntimeError):
        with llm_context("a@b.c", "CS101"):
            assert current_llm_context() == {"user_id": "a@b.c", "course_code": "CS101"}
            raise RuntimeError("task failed")
    assert current_llm_context() == {}


# ── Flashcard review race ──


@pytest.mark.asyncio
async def test_concurrent_review_and_record_update_mastery_once(surreal_db):
    """/review and /record for the same session and card, at the same time: one event, one
    mastery update, one XP."""
    import asyncio

    await enroll()
    set_id = await flashcard_set(surreal_db, cards=[{"question": "Q1", "answer": "A1"}])
    async with api_client() as ac:
        for rnd in range(rounds := 5):  # a few rounds, fresh session each, to give the race a chance
            sid = f"race-{rnd}"
            reqs = [ac.post(f"/flashcards/saved/{set_id}/review",
                            json={"card_index": 0, "rating": "good", "session_id": sid}) for _ in range(4)]
            reqs.append(ac.post(f"/flashcards/saved/{set_id}/record",
                                json={"known_count": 1, "total": 1, "results": [True], "session_id": sid}))
            resps = await asyncio.gather(*reqs)
            assert all(r.status_code == 200 for r in resps), [r.text for r in resps]
            recorded = [r.json()["recorded"] for r in resps[:4]]
            assert sum(recorded) <= 1

    evs = await events(surreal_db, "flashcard_reviewed")
    assert len(evs) == rounds  # one per session
    ks = await surreal_db.query("SELECT * FROM knowledge_state WHERE student_id = $s", {"s": STUDENT})
    assert sum(r["total_attempts"] for r in ks) == rounds
    xp = await surreal_db.query("SELECT * FROM reward_event WHERE kind = 'flashcard_review'")
    assert sum(e["points"] for e in xp) == 1  # card 0, once today


@pytest.mark.asyncio
async def test_log_event_once_retries_write_conflicts():
    """Two CREATEs of the same id at once can fail with a write conflict instead of 'already
    exists': retry until it is one or the other."""
    from surrealdb.errors import AlreadyExistsError

    from app.events import log_event_once

    conflict = RuntimeError("Transaction conflict: Write conflict, retry the transaction")
    exists = AlreadyExistsError("AlreadyExists", "Database record already exists")
    for effects, expected in (([conflict, None], True), ([conflict, exists], False)):
        db = AsyncMock()
        db.query = AsyncMock(side_effect=effects)
        with patch("app.events.get_db", new=AsyncMock(return_value=db)), \
             patch("app.events.asyncio.sleep", new=AsyncMock()):
            assert await log_event_once(STUDENT, COURSE, "flashcard_reviewed", "s|i") is expected
        assert db.query.await_count == 2
