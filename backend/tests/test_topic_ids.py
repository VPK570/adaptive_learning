"""Topic pickers send course_topic ids (#166): ids come from GET /courses/{code}/curriculum,
are resolved server-side, and an id from another course is rejected."""
from unittest.mock import AsyncMock, patch

import httpx
import pytest

import server  # noqa: F401  (import before any event loop exists; it installs the worker loop)

FACULTY = {"email": "fac166@test.com", "role": "faculty", "is_active": True}
STUDENT = {"email": "stu166@test.com", "role": "student", "is_active": True}
USERS = {u["email"]: u for u in (FACULTY, STUDENT)}
COURSE, OTHER = "TOP166", "OTH166"


def _headers(user):
    from app.auth import create_access_token
    return {"Authorization": f"Bearer {create_access_token({'sub': user['email'], 'role': user['role']})}"}


def _payload(prefix: str) -> dict:
    # Both courses share topic names, so a name alone cannot tell whose topic it is; the id can.
    return {"modules": [
        {"module_no": 1, "title": f"{prefix} Basics", "topics": [{"topic_name": "Introduction"},
                                                               {"topic_name": "Units"}]},
        {"module_no": 2, "title": f"{prefix} Advanced", "topics": [{"topic_name": "Kinematics"}]},
    ], "outcomes": []}


async def _setup(db):
    from app.courses import create_course
    from app.topics import store_curriculum
    for code in (COURSE, OTHER):
        await create_course(code, f"Course {code}", "d", owner_email=FACULTY["email"])
        await db.query("CREATE enrollment CONTENT { student_id: $s, course_code: $c }",
                       {"s": STUDENT["email"], "c": code})
        await store_curriculum(code, _payload(code))


async def _ids(code: str) -> dict[tuple[int, str], str]:
    from app.topics import get_curriculum_structure
    tree = await get_curriculum_structure(code)
    return {(m["module_no"], t["topic_name"]): t["id"] for m in tree["modules"] for t in m["topics"]}


@pytest.fixture
def api():
    from server import app

    rag = AsyncMock()
    rag.retrieve_many = AsyncMock(return_value=[{"text": "material"}])
    rag.retrieve = AsyncMock(return_value=[{"text": "material"}])
    app.state.rag = rag
    with patch("server.get_user_cached", new=AsyncMock(side_effect=lambda email: USERS.get(email))):
        yield lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_curriculum_topics_carry_distinct_ids(surreal_db):
    await _setup(surreal_db)
    ids = await _ids(COURSE)
    other = await _ids(OTHER)
    assert len(set(ids.values())) == 3
    assert all(i.startswith("course_topic:") for i in ids.values())
    assert ids[(1, "Introduction")] != other[(1, "Introduction")]


@pytest.mark.asyncio
async def test_resolve_keeps_order_and_rejects_other_course(surreal_db):
    from app.topics import UnknownTopicError, resolve_topic_ids
    await _setup(surreal_db)
    ids = await _ids(COURSE)
    got = await resolve_topic_ids(COURSE, [ids[(2, "Kinematics")], ids[(1, "Units")], ids[(1, "Units")]])
    assert [(t["topic_name"], t["module_title"], t["label"]) for t in got] == [
        ("Kinematics", "Module 2: TOP166 Advanced", "Kinematics"), ("Units", "Module 1: TOP166 Basics", "Units")]
    other = await _ids(OTHER)
    with pytest.raises(UnknownTopicError):
        await resolve_topic_ids(COURSE, [other[(1, "Units")]])
    with pytest.raises(UnknownTopicError):
        await resolve_topic_ids(COURSE, ["course_topic:nope"])


@pytest.mark.asyncio
async def test_quiz_by_topic_id(surreal_db, api):
    await _setup(surreal_db)
    ids, other = await _ids(COURSE), await _ids(OTHER)
    questions = [{"question": "q", "options": ["a", "b"], "correct_index": 0, "bloom_level": 2}]
    with patch("app.routers.quiz._generate_questions", new=AsyncMock(return_value=questions)) as gen:
        async with api() as ac:
            r = await ac.post("/quiz", json={"course_code": COURSE, "topic_id": ids[(2, "Kinematics")]},
                              headers=_headers(STUDENT))
            assert r.status_code == 200, r.text
            assert r.json()["topic"] == "Kinematics"
            assert gen.call_args.args[2] == "Kinematics"
            assert gen.call_args.args[5] == "Module 2: TOP166 Advanced"

            r = await ac.post("/quiz", json={"course_code": COURSE, "topic_id": other[(1, "Units")]},
                              headers=_headers(STUDENT))
            assert r.status_code == 400
            # Free-text topics still work, and an empty topic is still refused.
            r = await ac.post("/quiz", json={"course_code": COURSE, "topic": "My own topic"},
                              headers=_headers(STUDENT))
            assert r.status_code == 200
            r = await ac.post("/quiz", json={"course_code": COURSE}, headers=_headers(STUDENT))
            assert r.status_code == 400


@pytest.mark.asyncio
async def test_flashcards_by_topic_id(surreal_db, api):
    await _setup(surreal_db)
    ids, other = await _ids(COURSE), await _ids(OTHER)
    cards = '[{"question": "q", "answer": "a", "bloom_level": 1}]'
    with patch("app.routers.flashcards.client.chat", new=AsyncMock(return_value=cards)):
        async with api() as ac:
            r = await ac.post("/flashcards", json={"course_code": COURSE, "topic_id": ids[(1, "Units")]},
                              headers=_headers(STUDENT))
            assert r.status_code == 200, r.text
            r = await ac.post("/flashcards", json={"course_code": COURSE, "topic_id": other[(1, "Units")]},
                              headers=_headers(STUDENT))
            assert r.status_code == 400
            r = await ac.post("/flashcards/save", json={"course_code": COURSE, "topic_id": ids[(1, "Units")],
                                                        "cards": [{"question": "q", "answer": "a"}]},
                              headers=_headers(STUDENT))
            assert r.status_code == 200
            r = await ac.post("/flashcards/save", json={"course_code": COURSE, "topic_id": other[(1, "Units")],
                                                        "cards": []}, headers=_headers(STUDENT))
            assert r.status_code == 400
    rows = await surreal_db.query("SELECT topic FROM flashcard_set WHERE course_code = $c", {"c": COURSE})
    assert [r["topic"] for r in rows] == ["Units"]


@pytest.mark.asyncio
async def test_paper_by_topic_ids(surreal_db, api):
    await _setup(surreal_db)
    ids, other = await _ids(COURSE), await _ids(OTHER)
    body = {"course_code": COURSE, "sections": [{"name": "A", "question_type": "mcq", "count": 2,
                                                 "marks_per_question": 1}]}
    with patch("app.routers.paper.generate_paper", new=AsyncMock(return_value={"ok": True})) as gen:
        async with api() as ac:
            r = await ac.post("/generate-paper", headers=_headers(FACULTY), json={
                **body, "topic_ids": [ids[(1, "Introduction")], ids[(2, "Kinematics")]],
                "topic_id_distribution": {ids[(2, "Kinematics")]: 2}})
            assert r.status_code == 200, r.text
            kwargs = gen.call_args.kwargs
            assert kwargs["topics"] == ["Introduction", "Kinematics"]
            assert kwargs["topic_distribution"] == {"Kinematics": 2}

            r = await ac.post("/generate-paper", headers=_headers(FACULTY),
                              json={**body, "topic_ids": [other[(1, "Units")]]})
            assert r.status_code == 400
            r = await ac.post("/generate-paper", headers=_headers(FACULTY),
                              json={**body, "topic_id_distribution": {other[(1, "Units")]: 1}})
            assert r.status_code == 400


@pytest.mark.asyncio
async def test_ingest_tag_by_topic_id(surreal_db, api, tmp_path):
    await _setup(surreal_db)
    ids, other = await _ids(COURSE), await _ids(OTHER)
    files = {"file": ("notes.pdf", b"%PDF-1.4 x", "application/pdf")}
    with patch("app.routers.ingestion.validate_pdf_bytes"), \
         patch("app.routers.ingestion.record_task", new=AsyncMock()), \
         patch("app.routers.ingestion.ingest_pdf_task") as task, \
         patch("app.routers.ingestion.settings.STORAGE_DIR", str(tmp_path)):
        async with api() as ac:
            r = await ac.post("/ingest", data={"course_code": COURSE, "topic_id": ids[(2, "Kinematics")]},
                              files=files, headers=_headers(FACULTY))
            assert r.status_code == 200, r.text
            assert task.apply_async.call_args.kwargs["kwargs"]["topic"] == "Kinematics"
            r = await ac.post("/ingest", data={"course_code": COURSE, "topic_id": other[(1, "Units")]},
                              files=files, headers=_headers(FACULTY))
            assert r.status_code == 400
