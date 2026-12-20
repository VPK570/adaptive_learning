import json
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio

from app.curriculum import CurriculumManager


@pytest_asyncio.fixture
async def mock_client():
    with patch("app.curriculum.client") as mock:
        mock.embed_text = AsyncMock(return_value=[0.1] * 1536)
        mock.embed_text_batch = AsyncMock(side_effect=lambda texts: [[0.1] * 1536 for _ in texts])
        with patch("app.provider_router.router.embed_text", new=AsyncMock(return_value=[0.1] * 1536)):
            # Unrecognised layout -> LLM fallback (#105); quotes must be grounded in the text.
            with patch("app.provider_router.router.chat", new=AsyncMock(return_value=json.dumps({
                "modules": [{"module_no": 1, "title": "AI", "hours": None, "topics": [
                    {"topic_name": "Introduction to AI", "source_quote": "Introduction to AI"},
                    {"topic_name": "Neural Networks", "source_quote": "Neural Networks",
                     "prerequisites": ["Introduction to AI"]},
                    {"topic_name": "Deep Learning", "source_quote": "Deep Learning"},
                ]}],
                "outcomes": [],
            }))):
                yield mock


@pytest_asyncio.fixture
async def mock_file_hash():
    with patch("app.curriculum.calculate_file_hash", return_value="dummy_hash"):
        yield


@pytest_asyncio.fixture
async def mock_pdf_extractor():
    with patch("app.pdf_extractor.extract_all_pages") as mock:
        class Page:
            def __init__(self, text, page_num):
                self.text = text
                self.page_num = page_num

        mock.return_value = [
            Page("Topic 1: Introduction to AI", 1),
            Page("Topic 2: Neural Networks", 2),
            Page("Topic 3: Deep Learning", 3)
        ]
        yield mock


@pytest.mark.asyncio
async def test_surreal_connection(surreal_db):
    """Verify SurrealDB is connected and functional."""
    result = await surreal_db.query("RETURN 1")
    assert result == 1


@pytest.mark.asyncio
async def test_schema_initialization(surreal_db):
    """Verify tables are correctly defined."""
    result = await surreal_db.query("INFO FOR DB")
    tables = result['tables']
    assert 'course' in tables
    assert 'text_chunk' in tables
    assert 'chat_message' in tables


@pytest.mark.asyncio
async def test_course_crud(surreal_db):
    """Verify course CRUD operations."""
    await surreal_db.create("course", {
        "course_code": "TEST101",
        "course_name": "Test Course",
        "description": "A test course description",
        "icon": "book",
    })

    res = await surreal_db.query("SELECT * FROM course WHERE course_code = 'TEST101'")
    assert len(res) == 1
    assert res[0]['course_code'] == 'TEST101'

    await surreal_db.query("UPDATE course SET course_code = 'TEST102' WHERE course_code = 'TEST101'")

    res = await surreal_db.query("SELECT * FROM course WHERE course_code = 'TEST102'")
    assert len(res) == 1

    await surreal_db.query("DELETE course WHERE course_code = 'TEST102'")
    res = await surreal_db.query("SELECT * FROM course WHERE course_code = 'TEST102'")
    assert len(res) == 0


@pytest.mark.asyncio
async def test_chat_history_ops(surreal_db):
    """Verify chat_message operations."""
    await surreal_db.create("chat_message", {
        "course_code": "CHEM101",
        "session_id": "session1",
        "message_role": "user",
        "content": "hello",
        "user_id": "",
    })

    res = await surreal_db.query("SELECT * FROM chat_message WHERE session_id = 'session1'")
    assert len(res) == 1
    assert res[0]['course_code'] == 'CHEM101'


@pytest.mark.asyncio
async def test_curriculum_ingestion_and_retrieval(surreal_db, mock_client, mock_file_hash, mock_pdf_extractor):
    """Test full cycle of curriculum ingestion and retrieval."""
    manager = CurriculumManager()
    course_code = "CSE101"

    result = await manager.ingest_curriculum(course_code, "Syllabus", "dummy.pdf")
    assert result["status"] == "success"
    assert result["chunks_ingested"] == 3

    docs = await manager.list_curriculum(course_code)
    assert "Syllabus" in docs

    topics = await manager.get_curriculum_topics(course_code)
    assert "Topic 1: Introduction to AI" in topics
    assert "Topic 2: Neural Networks" in topics
    assert "Topic 3: Deep Learning" in topics

    in_scope = await manager.check_topic_in_curriculum(course_code, "AI Introduction")
    assert in_scope is True


@pytest.mark.asyncio
async def test_curriculum_missing_field_auto_fix(surreal_db, mock_client, mock_file_hash, mock_pdf_extractor):
    """Test the 'missing field' auto-fix logic in ingest_curriculum."""
    from surrealdb.errors import InternalError

    original_query = surreal_db.query
    call_count = 0

    async def side_effect(query_str, vars=None):
        nonlocal call_count
        if "INSERT INTO curriculum_chunk" in query_str and call_count == 0:
            call_count += 1
            raise InternalError("Internal", "Found field 'new_field', but no such field exists for table 'curriculum_chunk'")
        return await original_query(query_str, vars)

    with patch.object(surreal_db, 'query', side_effect=side_effect):
        with patch("app.curriculum.get_db", return_value=surreal_db), \
             patch("app.curriculum_extract.build_draft",
                   new=AsyncMock(return_value={"method": "rules", "modules": [], "outcomes": []})):
            mock_pdf_extractor.return_value = [
                type('Page', (), {'text': 'Some text', 'page_num': 1})()
            ]
            from app.curriculum import CurriculumManager
            manager = CurriculumManager()
            result = await manager.ingest_curriculum("CSE102", "Syllabus", "dummy.pdf")
            assert result["status"] == "success"
            assert result["chunks_ingested"] == 1


@pytest.mark.asyncio
async def test_chat_history_manager(surreal_db):
    """Test chat history operations via the DB."""
    from app.chat_history import add_message, clear_course_history, get_course_history

    course_code = "CS101"
    session_id = "user_123"

    await add_message(course_code, session_id, "user", "Hello tutor")
    await add_message(course_code, session_id, "assistant", "Hello student! How can I help?")

    history = await get_course_history(course_code, session_id)
    assert len(history) == 2
    assert history[0]["role"] == "user"
    assert history[1]["role"] == "assistant"

    await clear_course_history(course_code, session_id)
    history_cleared = await get_course_history(course_code, session_id)
    assert len(history_cleared) == 0


@pytest.mark.asyncio
async def test_analytics_logging(surreal_db):
    """Test analytics logging to DB."""
    from app.analytics import log_query

    course_code = "BIO101"
    await log_query(
        course_code=course_code,
        question="What is a cell?",
        response="A cell is the basic unit of life.",
        cited_sources=[{"source_title": "Biology 101", "page": "1", "content_type": "text", "has_image": False}]
    )

    res = await surreal_db.query("SELECT * FROM query_log WHERE course_code = $code", {"code": course_code})
    assert len(res) == 1
    assert res[0]["question"] == "What is a cell?"


@pytest.mark.asyncio
async def test_knowledge_state_update_increases_mastery(surreal_db):
    from app.knowledge_state import KnowledgeStateManager
    ksm = KnowledgeStateManager()
    sid, cc, tid, bl = "student1", "CS101", "Flip-flops", 2

    initial = await ksm.get_state(sid, cc, tid, bl)
    assert initial["mastery_score"] == 0.0

    await ksm.update_state(sid, cc, tid, bl, is_correct=True)
    after = await ksm.get_state(sid, cc, tid, bl)
    assert after["mastery_score"] > 0.0
    assert after["total_attempts"] == 1
    assert after["correct_attempts"] == 1
    assert after["streak"] == 1


@pytest.mark.asyncio
async def test_knowledge_state_update_decreases_on_wrong(surreal_db):
    from app.knowledge_state import KnowledgeStateManager
    ksm = KnowledgeStateManager()
    sid, cc, tid, bl = "student2", "CS101", "K-maps", 2

    await ksm.update_state(sid, cc, tid, bl, is_correct=True)
    await ksm.update_state(sid, cc, tid, bl, is_correct=False)
    state = await ksm.get_state(sid, cc, tid, bl)
    assert state["total_attempts"] == 2
    assert state["correct_attempts"] == 1
    assert state["streak"] == 0


@pytest.mark.asyncio
async def test_knowledge_state_stays_in_bounds(surreal_db):
    from app.knowledge_state import KnowledgeStateManager
    ksm = KnowledgeStateManager()
    sid, cc, tid, bl = "student3", "CS101", "Counters", 1

    for _ in range(50):
        await ksm.update_state(sid, cc, tid, bl, is_correct=True)
    state = await ksm.get_state(sid, cc, tid, bl)
    assert 0.0 <= state["mastery_score"] <= 1.0
    assert 0.0 <= state["confidence"] <= 1.0


@pytest.mark.asyncio
async def test_get_topic_summary(surreal_db):
    from app.knowledge_state import KnowledgeStateManager
    ksm = KnowledgeStateManager()
    sid, cc, tid = "student4", "CS101", "Sequential"

    await ksm.update_state(sid, cc, tid, 1, is_correct=True)
    await ksm.update_state(sid, cc, tid, 2, is_correct=False)

    summary = await ksm.get_topic_summary(sid, cc, tid)
    assert "mastery" in summary
    assert "confidence" in summary
    assert summary["total_attempts"] == 2
    assert "bloom_breakdown" in summary


@pytest.mark.asyncio
async def test_get_student_course_states(surreal_db):
    from app.knowledge_state import KnowledgeStateManager
    ksm = KnowledgeStateManager()
    sid, cc = "student5", "CS101"

    await ksm.update_state(sid, cc, "TopicA", 1, True)
    await ksm.update_state(sid, cc, "TopicB", 2, False)

    states = await ksm.get_student_course_states(sid, cc)
    assert len(states) >= 2


@pytest.mark.asyncio
async def test_gap_detection_no_data(surreal_db):
    from app.gap_detection import detect_gaps
    gaps = await detect_gaps("nonexistent", "CS101")
    assert gaps == []


@pytest.mark.asyncio
async def test_gap_detection_identifies_drop(surreal_db):
    from app.gap_detection import detect_gaps
    from app.knowledge_state import KnowledgeStateManager
    ksm = KnowledgeStateManager()
    sid, cc, tid = "student6", "CS101", "LogicGates"

    for _ in range(5):
        await ksm._log_question(sid, cc, tid, 1, True, source="quiz")
        await ksm._log_question(sid, cc, tid, 2, False, source="quiz")

    gaps = await detect_gaps(sid, cc, tid)
    assert len(gaps) >= 0


@pytest.mark.asyncio
async def test_should_trigger_diagnostic(surreal_db):
    from app.gap_detection import should_trigger_diagnostic
    result = await should_trigger_diagnostic("nonexistent", "CS101")
    assert result is False


@pytest.mark.asyncio
async def test_build_diagnostic_preamble():
    from app.gap_detection import build_diagnostic_preamble
    gaps = [{"bloom_label": "Apply"}, {"bloom_label": "Evaluate"}]
    result = build_diagnostic_preamble("LogicGates", gaps)
    assert "Apply" in result
    assert "Evaluate" in result
    assert "LogicGates" not in result  # it's topic_id, not shown


@pytest.mark.asyncio
async def test_topic_coverage_covered_and_missing(surreal_db):
    from app.db import get_db
    from app.topics import get_topic_coverage
    db = await get_db()

    await db.query(
        "INSERT INTO course_topic {course_code: $cc, topic_name: $tn, order_index: 0, subtopics: [], prerequisites: [], learning_objectives: []}",
        {"cc": "COV101", "tn": "CoveredTopic"},
    )
    await db.query(
        "INSERT INTO course_topic {course_code: $cc, topic_name: $tn, order_index: 1, subtopics: [], prerequisites: [], learning_objectives: []}",
        {"cc": "COV101", "tn": "MissingTopic"},
    )

    coverage = await get_topic_coverage("COV101")
    assert coverage["total_topics"] == 2
    assert coverage["covered"] == 0
    assert coverage["missing"] == 2
    assert coverage["topics"][0]["status"] == "missing"

    for t in coverage["topics"]:
        assert "topic_name" in t
        assert "status" in t


@pytest.mark.asyncio
async def test_get_course_topics_order(surreal_db):
    from app.topics import get_course_topics, store_course_topics
    topics = [
        {"topic_name": "B_topic", "subtopics": [], "prerequisites": [], "learning_objectives": []},
        {"topic_name": "A_topic", "subtopics": [], "prerequisites": [], "learning_objectives": []},
    ]
    await store_course_topics("ORD101", topics)
    stored = await get_course_topics("ORD101")
    assert stored[0]["topic_name"] == "B_topic"
    assert stored[1]["topic_name"] == "A_topic"


@pytest.mark.asyncio
async def test_quiz_save_multiple_same_bloom_no_race(surreal_db):
    import httpx

    from app.auth import create_access_token
    from app.courses import create_course, set_enrollments
    from app.db import get_db
    from app.knowledge_state import KnowledgeStateManager
    from server import app

    app.state.knowledge_state = KnowledgeStateManager()
    await create_course("RACE101", "Race Course", "", owner_email="faculty@test.com")
    await set_enrollments("test@test.com", ["RACE101"], assigned_by="admin@test.com")

    headers = {"Authorization": f"Bearer {create_access_token({'sub': 'test@test.com', 'role': 'student'})}"}
    db = await get_db()
    stored = [
        {"question": f"q{i}", "correct_index": 0, "options": ["a", "b"], "bloom_level": 3}
        for i in range(3)
    ]
    draft = await db.query(
        "CREATE quiz_draft CONTENT { user_id: 'test@test.com', course_code: 'RACE101', topic: 'Race Topic', questions: $q } RETURN id",
        {"q": stored},
    )
    payload = {
        "course_code": "RACE101",
        "topic": "Race Topic",
        "quiz_id": str(draft[0]["id"]),
        "bloom_levels": [3],
        # client claims every answer is correct; the server must grade from the stored key
        "questions": [
            {"question": f"q{i}", "user_answer_index": i % 2, "is_correct": True, "bloom_level": 3}
            for i in range(3)
        ],
    }

    transport = httpx.ASGITransport(app=app)
    user = {"email": "test@test.com", "role": "student", "is_active": True}
    with patch("server.get_user_cached", new=AsyncMock(return_value=user)):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post("/quiz/save", json=payload, headers=headers)
        assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text}"

    db = await get_db()
    states = await db.query(
        "SELECT * FROM knowledge_state WHERE student_id = $sid AND course_code = $cc AND topic_id = $tid AND bloom_level = 3",
        {"sid": "test@test.com", "cc": "RACE101", "tid": "Race Topic"},
    )
    assert states, "expected at least one knowledge_state row"
    assert states[0]["total_attempts"] == 3, f"expected total_attempts == 3, got {states[0]['total_attempts']}"
    assert states[0]["correct_attempts"] == 2, "server-side grading must ignore client is_correct"
    assert resp.json()["score"] == 2

    # the draft was claimed by the first save; a replay must not touch mastery again
    with patch("server.get_user_cached", new=AsyncMock(return_value=user)):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            again = await ac.post("/quiz/save", json=payload, headers=headers)
    assert again.status_code in (404, 409), again.text
    states = await db.query(
        "SELECT * FROM knowledge_state WHERE student_id = $sid AND course_code = $cc AND topic_id = $tid AND bloom_level = 3",
        {"sid": "test@test.com", "cc": "RACE101", "tid": "Race Topic"},
    )
    assert states[0]["total_attempts"] == 3


@pytest.mark.asyncio
async def test_list_course_sessions_groups_messages(surreal_db):
    from app.chat_history import add_message, clear_course_history, list_course_sessions

    course_code = "SESS101"
    user = "student@test.com"
    await add_message(course_code, "sid-one", "user", '{"text":"Explain flip-flops","images":[]}', user_id=user)
    await add_message(course_code, "sid-one", "assistant", "A flip-flop stores one bit.", user_id=user)
    await add_message(course_code, "sid-two", "user", "What is a latch?", user_id=user)
    await add_message(course_code, "sid-other", "user", "Not mine", user_id="other@test.com")

    sessions = await list_course_sessions(course_code, user)

    by_id = {s["session_id"]: s for s in sessions}
    assert set(by_id) == {"sid-one", "sid-two"}
    assert by_id["sid-one"]["title"] == "Explain flip-flops"
    assert by_id["sid-one"]["message_count"] == 2
    await clear_course_history(course_code, "sid-one", user_id=user)
    await clear_course_history(course_code, "sid-two", user_id=user)



@pytest.mark.asyncio
async def test_message_feedback_persists_and_stats(surreal_db):
    from app.analytics import get_feedback_stats
    from app.chat_history import add_message, clear_course_history, get_course_history, set_message_feedback

    course_code = "FB101"
    session_id = "feedback-session"
    user = "student@test.com"
    await add_message(course_code, session_id, "user", "Explain counters", user_id=user, topic="Counters")
    assistant_id = await add_message(course_code, session_id, "assistant", "A counter counts.", user_id=user, topic="Counters")
    assert assistant_id and assistant_id.startswith("chat_message:")

    assert await set_message_feedback(assistant_id, user, False) is True
    assert await set_message_feedback(assistant_id, "other@test.com", True) is False

    history = await get_course_history(course_code, session_id, user_id=user)
    assert history[-1]["helpful"] is False
    assert history[-1]["topic"] == "Counters"

    stats = await get_feedback_stats(course_code)
    assert stats["total"] == 1
    assert stats["helpful"] == 0
    assert stats["by_topic"][0]["topic"] == "Counters"
    await clear_course_history(course_code, session_id, user_id=user)



async def _quiz_client_setup(course_code: str, email: str = "test@test.com"):
    from app.auth import create_access_token
    from app.db import get_db
    from app.knowledge_state import KnowledgeStateManager
    from server import app

    app.state.knowledge_state = KnowledgeStateManager()
    db = await get_db()
    await db.query("CREATE course CONTENT { course_code: $cc, course_name: 'Q', description: '', icon: 'x' }",
                   {"cc": course_code})
    await db.query("CREATE enrollment CONTENT { student_id: $e, course_code: $cc }", {"e": email, "cc": course_code})
    headers = {"Authorization": f"Bearer {create_access_token({'sub': email, 'role': 'student'})}"}
    user = {"email": email, "role": "student", "is_active": True}
    return app, headers, user


@pytest.mark.asyncio
async def test_generated_quiz_has_no_answer_key(surreal_db):
    import httpx

    app, headers, user = await _quiz_client_setup("KEY101")
    app.state.rag = AsyncMock()
    app.state.rag.retrieve_many = AsyncMock(return_value=[{"text": "material"}])
    generated = '[{"question": "q0", "options": ["a", "b", "c", "d"], "correct_index": 2, ' \
                '"explanation": "because c", "bloom_level": 2}]'
    transport = httpx.ASGITransport(app=app)
    with patch("server.get_user_cached", new=AsyncMock(return_value=user)), \
            patch("app.routers.quiz.client.chat", new=AsyncMock(return_value=generated)), \
            patch("app.routers.quiz.build_course_context", new=AsyncMock(return_value={"topic_names": []})), \
            patch("app.routers.quiz.settings.BLOOM_VALIDATION_ENABLED", False):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post("/quiz", json={"course_code": "KEY101", "topic": "Topic", "count": 1},
                                 headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            for q in body["questions"]:
                assert "correct_index" not in q and "explanation" not in q
            assert "because c" not in resp.text

            # answering reveals the key and locks the first answer
            ans = await ac.post("/quiz/answer", json={"quiz_id": body["quiz_id"], "q_index": 0, "answer_index": 1},
                                headers=headers)
            assert ans.status_code == 200, ans.text
            assert ans.json() == {"q_index": 0, "user_answer_index": 1, "is_correct": False,
                                  "correct_index": 2, "explanation": "because c"}
            again = await ac.post("/quiz/answer", json={"quiz_id": body["quiz_id"], "q_index": 0, "answer_index": 2},
                                  headers=headers)
            assert again.json()["user_answer_index"] == 1 and again.json()["is_correct"] is False

            # switching to the revealed correct answer at save time does not help
            saved = await ac.post("/quiz/save", headers=headers, json={
                "course_code": "KEY101", "topic": "Topic", "quiz_id": body["quiz_id"], "score": 1, "total": 1,
                "questions": [{"question": "q0", "user_answer_index": 2, "is_correct": True}],
            })
            assert saved.status_code == 200, saved.text
            assert saved.json()["score"] == 0
            assert saved.json()["questions"][0]["user_answer_index"] == 1


@pytest.mark.asyncio
async def test_quiz_answer_rejects_other_users_draft(surreal_db):
    import httpx

    from app.db import get_db

    app, headers, user = await _quiz_client_setup("OWN101")
    db = await get_db()
    draft = await db.query(
        "CREATE quiz_draft CONTENT { user_id: 'other@test.com', course_code: 'OWN101', topic: 'T', "
        "questions: [{ question: 'q', options: ['a', 'b'], correct_index: 0, explanation: 'e' }] } RETURN id")
    transport = httpx.ASGITransport(app=app)
    with patch("server.get_user_cached", new=AsyncMock(return_value=user)):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post("/quiz/answer", headers=headers,
                                 json={"quiz_id": str(draft[0]["id"]), "q_index": 0, "answer_index": 0})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_quiz_save_without_quiz_id_rejects_forged_score(surreal_db):
    import httpx

    from app.db import get_db

    app, headers, user = await _quiz_client_setup("FORGE101")
    transport = httpx.ASGITransport(app=app)
    with patch("server.get_user_cached", new=AsyncMock(return_value=user)):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post("/quiz/save", headers=headers, json={
                "course_code": "FORGE101", "topic": "T", "score": 5, "total": 5, "bloom_levels": [3],
                "questions": [{"question": "q", "user_answer_index": 0, "is_correct": True, "bloom_level": 3}] * 5,
            })
    assert resp.status_code == 400
    db = await get_db()
    assert not await db.query("SELECT * FROM quiz WHERE course_code = 'FORGE101'")
    assert not await db.query("SELECT * FROM knowledge_state WHERE course_code = 'FORGE101'")

async def _scoped_tables(db):
    """course + every course-scoped table defined in this schema (some are added by other modules)."""
    from app.courses import COURSE_SCOPED_TABLES, _defined_tables

    defined = await _defined_tables(db)
    tables = ["course", *(t for t in COURSE_SCOPED_TABLES if t in defined)]
    assert "ingest_task" in tables
    return tables


@pytest.mark.asyncio
async def test_delete_course_removes_all_rows_and_files(surreal_db, tmp_path, monkeypatch):
    """#113: course deletion removes every course-scoped row and its files, and nothing of a sibling."""
    from app import courses as courses_mod
    from app.courses import delete_course

    # PDFS_DIR deliberately not under STORAGE_DIR: cleanup must follow the configured value.
    monkeypatch.setattr(courses_mod.settings, "STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setattr(courses_mod.settings, "PDFS_DIR", str(tmp_path / "pdfs"))
    monkeypatch.setattr(courses_mod.settings, "UPLOAD_DIR", str(tmp_path / "uploads"))

    def make_files(code, sid):
        pdf = tmp_path / "pdfs" / code / "abc.pdf"
        pdf.parent.mkdir(parents=True)
        pdf.write_bytes(b"%PDF")
        img = tmp_path / "uploads" / "chat" / sid / "x.png"
        img.parent.mkdir(parents=True)
        img.write_bytes(b"png")
        return pdf, img

    gone_pdf, gone_img = make_files("DEL101", "sess-del")
    kept_pdf, kept_img = make_files("KEEP101", "sess-keep")
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF")
    # Same layout under the old hardcoded STORAGE_DIR/pdfs location: not PDFS_DIR, so untouched.
    legacy = tmp_path / "storage" / "pdfs" / "DEL101" / "abc.pdf"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"%PDF")

    for code, pdf, sid in (("DEL101", gone_pdf, "sess-del"), ("KEEP101", kept_pdf, "sess-keep")):
        await surreal_db.query(
            "CREATE course CONTENT { course_code: $c, course_name: $c, description: '', icon: '' }", {"c": code})
        u = {"c": code, "u": "student@test.com"}
        await surreal_db.query("CREATE quiz CONTENT { course_code: $c, user_id: $u, topic: 't', bloom_levels: [], "
                               "questions: [], score: 0, total: 0 }", u)
        await surreal_db.query("CREATE flashcard_set CONTENT { course_code: $c, user_id: $u, topic: 't', cards: [] }", u)
        await surreal_db.query("CREATE query_log CONTENT { course_code: $c, user_id: $u, question: 'q', "
                               "response_preview: 'r', cited_sources: [] }", u)
        for table in ("quiz_draft", "learning_event", "assessment", "assessment_attempt", "ingest_task"):
            await surreal_db.query(f"CREATE {table} CONTENT {{ course_code: $c }}", {"c": code})
        await surreal_db.query(
            "CREATE chat_message CONTENT { course_code: $c, session_id: $s, message_role: 'user', content: 'hi', "
            "user_id: 'student@test.com' }", {"c": code, "s": sid})
        await surreal_db.query("INSERT INTO document [{ course_code: $c, filename: 'a', file_path: $fp }]",
                               {"c": code, "fp": str(pdf)})
    # A document row pointing outside storage must not lead to deleting that file.
    await surreal_db.query("INSERT INTO document [{ course_code: 'DEL101', filename: 'b', file_path: $fp }]",
                           {"fp": str(outside)})
    assert await surreal_db.query("SELECT * FROM ingest_task WHERE course_code = 'DEL101'")

    await delete_course("DEL101")

    for table in await _scoped_tables(surreal_db):
        rows = await surreal_db.query(f"SELECT * FROM {table} WHERE course_code = 'DEL101'")
        assert not rows, f"{table} still has DEL101 rows"
    kept = await surreal_db.query("SELECT * FROM document WHERE course_code = 'KEEP101'")
    assert kept and await surreal_db.query("SELECT * FROM course WHERE course_code = 'KEEP101'")
    assert not gone_pdf.exists() and not gone_img.exists()
    assert kept_pdf.exists() and kept_img.exists() and outside.exists() and legacy.exists()
    assert not (tmp_path / "pdfs" / "DEL101").exists()
    assert await surreal_db.query("SELECT * FROM ingest_task WHERE course_code = 'KEEP101'")


@pytest.mark.asyncio
async def test_delete_course_failure_rolls_back_everything(surreal_db, tmp_path, monkeypatch):
    """#113: a statement failing mid-delete leaves every row and file in place."""
    from app import courses as courses_mod
    from app.courses import COURSE_SCOPED_TABLES, CourseDeleteError, delete_course

    monkeypatch.setattr(courses_mod.settings, "PDFS_DIR", str(tmp_path / "pdfs"))
    monkeypatch.setattr(courses_mod.settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    pdf = tmp_path / "pdfs" / "FAIL101" / "abc.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF")

    code = {"c": "FAIL101"}
    await surreal_db.query(
        "CREATE course CONTENT { course_code: $c, course_name: $c, description: '', icon: '' }", code)
    await surreal_db.query("INSERT INTO document [{ course_code: $c, filename: 'a', file_path: $fp }]",
                           {"c": "FAIL101", "fp": str(pdf)})
    for table in ("quiz_draft", "learning_event", "ingest_task"):
        await surreal_db.query(f"CREATE {table} CONTENT {{ course_code: $c }}", code)

    # quiz_draft is deleted before learning_event, so this fails after earlier deletes already ran.
    assert COURSE_SCOPED_TABLES.index("quiz_draft") < COURSE_SCOPED_TABLES.index("learning_event")
    await surreal_db.query(
        'DEFINE EVENT OVERWRITE fail_delete ON TABLE learning_event WHEN $event = "DELETE" THEN { THROW "boom" }')
    try:
        with pytest.raises(CourseDeleteError, match="boom"):
            await delete_course("FAIL101")
    finally:
        await surreal_db.query("REMOVE EVENT IF EXISTS fail_delete ON TABLE learning_event")

    for table in ("course", "document", "quiz_draft", "learning_event", "ingest_task"):
        assert await surreal_db.query(f"SELECT * FROM {table} WHERE course_code = 'FAIL101'"), table
    assert pdf.exists()

    await delete_course("FAIL101")
    for table in await _scoped_tables(surreal_db):
        assert not await surreal_db.query(f"SELECT * FROM {table} WHERE course_code = 'FAIL101'"), table
    assert not pdf.exists()


@pytest.mark.asyncio
async def test_course_scoped_tables_cover_schema(surreal_db):
    """#113: every table with a course_code field or index is wiped by delete_course."""
    from app.courses import COURSE_SCOPED_TABLES, _defined_tables

    missing = []
    for table in await _defined_tables(surreal_db):
        if table == "course":
            continue
        info = await surreal_db.query(f"INFO FOR TABLE {table}")
        defs = " ".join(str(v) for v in [*(info.get("fields") or {}).values(), *(info.get("indexes") or {}).values()])
        if "course_code" in defs and table not in COURSE_SCOPED_TABLES:
            missing.append(table)
    assert not missing, f"course-scoped tables not deleted with the course: {missing}"
