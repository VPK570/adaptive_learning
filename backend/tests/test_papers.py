"""Saved question papers (#170): every generated paper is kept per course for the faculty who
generated it, single questions can be edited or regenerated, and export uses the stored copy."""
import copy
from unittest.mock import AsyncMock, patch

import httpx
import pytest

import server  # noqa: F401  (import before any event loop exists; it installs the worker loop)

OWNER = {"email": "fac170@test.com", "role": "faculty", "is_active": True}
OTHER = {"email": "other170@test.com", "role": "faculty", "is_active": True}
STUDENT = {"email": "stu170@test.com", "role": "student", "is_active": True}
USERS = {u["email"]: u for u in (OWNER, OTHER, STUDENT)}
COURSE, OTHER_COURSE = "PAP170", "OTH170"

PAPER = {
    "course_code": COURSE, "total_marks": 12, "duration_mins": 60,
    "sections": [
        {"name": "Section A", "question_type": "mcq", "questions": [
            {"question": "Which law relates V and I?", "options": ["Ohm", "Hooke", "Boyle", "Snell"],
             "answer": "Ohm", "marks": 1, "taxonomy": "Remember", "difficulty": "Easy", "topic": "Circuits"},
            {"question": "Unit of resistance?", "options": ["Ohm", "Volt", "Amp", "Watt"],
             "answer": "Ohm", "marks": 1, "taxonomy": "Remember", "difficulty": "Easy", "topic": "Units"},
        ]},
        {"name": "Section B", "question_type": "long_answer", "questions": [
            {"question": "Derive the power formula.", "answer": "P = VI", "marks": 10,
             "taxonomy": "Apply", "difficulty": "Hard", "topic": "Power"},
        ]},
    ],
}
BODY = {"course_code": COURSE, "duration_mins": 60, "sections": [
    {"name": "Section A", "question_type": "mcq", "count": 2, "marks_per_question": 1},
    {"name": "Section B", "question_type": "long_answer", "count": 1, "marks_per_question": 10},
]}


def _headers(user):
    from app.auth import create_access_token
    return {"Authorization": f"Bearer {create_access_token({'sub': user['email'], 'role': user['role']})}"}


async def _setup(db):
    from app.courses import create_course
    await create_course(COURSE, "Circuits", "d", owner_email=OWNER["email"])
    await create_course(OTHER_COURSE, "Other", "d", owner_email=OTHER["email"])
    await db.query("CREATE enrollment CONTENT { student_id: $s, course_code: $c }",
                   {"s": STUDENT["email"], "c": COURSE})


@pytest.fixture
def api():
    from server import app

    rag = AsyncMock()
    rag.retrieve = AsyncMock(return_value=[{"text": "material", "source_title": "Notes", "page": 1}])
    app.state.rag = rag
    with patch("server.get_user_cached", new=AsyncMock(side_effect=lambda email: USERS.get(email))), \
         patch("app.routers.paper.generate_paper", new=AsyncMock(side_effect=lambda **_: copy.deepcopy(PAPER))):
        yield lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _generate(ac) -> dict:
    r = await ac.post("/generate-paper", json=BODY, headers=_headers(OWNER))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.asyncio
async def test_generated_paper_is_saved_listed_and_loaded(surreal_db, api):
    await _setup(surreal_db)
    async with api() as ac:
        first = await _generate(ac)
        second = await _generate(ac)
        assert first["paper_id"] and first["paper_id"] != second["paper_id"]
        assert first["sections"] == PAPER["sections"]  # the paper itself is still returned

        r = await ac.get("/papers", params={"course": COURSE}, headers=_headers(OWNER))
        assert r.status_code == 200, r.text
        listed = r.json()
        assert [p["paper_id"] for p in listed] == [second["paper_id"], first["paper_id"]]  # newest first
        assert listed[0]["title"] == "Whole course"
        assert listed[0]["total_marks"] == 12 and listed[0]["question_count"] == 3
        assert listed[0]["created_at"]

        r = await ac.get(f"/papers/{first['paper_id']}", headers=_headers(OWNER))
        assert r.status_code == 200
        assert r.json()["paper"]["sections"] == PAPER["sections"]


@pytest.mark.asyncio
async def test_papers_are_owner_only(surreal_db, api):
    await _setup(surreal_db)
    async with api() as ac:
        pid = (await _generate(ac))["paper_id"]
        url = f"/papers/{pid}"
        q = f"{url}/sections/0/questions/0"
        for user in (OTHER,):
            assert (await ac.get(url, headers=_headers(user))).status_code == 404
            assert (await ac.delete(url, headers=_headers(user))).status_code == 404
            assert (await ac.patch(q, json={"question": "x"}, headers=_headers(user))).status_code == 404
            assert (await ac.post(f"{q}/regenerate", headers=_headers(user))).status_code == 404
            r = await ac.post("/export-paper", json={"format": "latex", "paper_id": pid}, headers=_headers(user))
            assert r.status_code == 404
            assert (await ac.get("/papers", params={"course": COURSE}, headers=_headers(user))).status_code == 403
            r = await ac.get("/papers", params={"course": OTHER_COURSE}, headers=_headers(user))
            assert r.json() == []
        assert (await ac.get(url, headers=_headers(STUDENT))).status_code == 403
        assert (await ac.get("/papers", params={"course": COURSE}, headers=_headers(STUDENT))).status_code == 403
        assert (await ac.get("/papers/not-an-id", headers=_headers(OWNER))).status_code == 404
    assert len(await surreal_db.query("SELECT * FROM question_paper")) == 1


@pytest.mark.asyncio
async def test_edit_question_is_persisted_and_used_by_export(surreal_db, api):
    await _setup(surreal_db)
    async with api() as ac:
        pid = (await _generate(ac))["paper_id"]
        r = await ac.patch(f"/papers/{pid}/sections/1/questions/0", headers=_headers(OWNER),
                           json={"question": "Explain electrical power in detail.", "marks": 8, "answer": "P = IV"})
        assert r.status_code == 200, r.text
        edited = r.json()
        q = edited["paper"]["sections"][1]["questions"][0]
        assert (q["question"], q["marks"], q["answer"]) == ("Explain electrical power in detail.", 8, "P = IV")
        assert q["taxonomy"] == "Apply"  # untouched fields stay
        assert edited["total_marks"] == 10 and edited["paper"]["total_marks"] == 10
        assert edited["paper"]["sections"][0] == PAPER["sections"][0]

        stored = (await ac.get(f"/papers/{pid}", headers=_headers(OWNER))).json()
        assert stored["paper"] == edited["paper"]

        r = await ac.post("/export-paper", json={"format": "latex", "paper_id": pid}, headers=_headers(OWNER))
        assert r.status_code == 200
        assert "Explain electrical power in detail." in r.text
        assert "Derive the power formula." not in r.text
        assert "Maximum Marks: 10" in r.text

        bad = [({"question": "   "}, 400), ({}, 400), ({"marks": 0}, 422)]
        for body, code in bad:
            r = await ac.patch(f"/papers/{pid}/sections/0/questions/0", json=body, headers=_headers(OWNER))
            assert r.status_code == code, (body, r.text)
        r = await ac.patch(f"/papers/{pid}/sections/5/questions/0", json={"marks": 2}, headers=_headers(OWNER))
        assert r.status_code == 404
        r = await ac.patch(f"/papers/{pid}/sections/0/questions/9", json={"marks": 2}, headers=_headers(OWNER))
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_edit_mcq_options_needs_exactly_four(surreal_db, api):
    await _setup(surreal_db)
    async with api() as ac:
        pid = (await _generate(ac))["paper_id"]
        url = f"/papers/{pid}/sections/0/questions/0"
        for options in (["a", "b"], ["a", "b", "c"], ["a", "b", "c", "d", "e"], ["a", "b", "c", "d", "e", "f"]):
            r = await ac.patch(url, json={"options": options}, headers=_headers(OWNER))
            assert r.status_code == 422, (options, r.text)
            assert "exactly 4 options" in r.text
        stored = (await ac.get(f"/papers/{pid}", headers=_headers(OWNER))).json()
        assert stored["paper"]["sections"][0] == PAPER["sections"][0]

        r = await ac.patch(url, json={"options": ["Ohm", "Hooke", "Boyle", "Kirchhoff"]}, headers=_headers(OWNER))
        assert r.status_code == 200, r.text
        assert r.json()["paper"]["sections"][0]["questions"][0]["options"][3] == "Kirchhoff"


@pytest.mark.asyncio
async def test_regenerate_one_question_keeps_the_others(surreal_db, api):
    from app.paper_generator import client

    await _setup(surreal_db)
    reply = {"question": "Which unit measures current?", "options": ["Ampere", "Volt", "Ohm", "Watt"],
             "answer": "Ampere"}
    async with api() as ac:
        pid = (await _generate(ac))["paper_id"]
        with patch.object(client, "chat_with_schema", new=AsyncMock(return_value=reply)) as llm:
            r = await ac.post(f"/papers/{pid}/sections/0/questions/1/regenerate", headers=_headers(OWNER))
        assert r.status_code == 200, r.text
        prompt = llm.call_args.args[0][1]["content"]
        assert "Units" in prompt and "Remember" in prompt and "Marks: 1" in prompt
        assert "Unit of resistance?" in prompt  # told to avoid the paper's existing questions

        paper = r.json()["paper"]
        new = paper["sections"][0]["questions"][1]
        assert new["question"] == "Which unit measures current?" and new["options"][0] == "Ampere"
        assert (new["marks"], new["taxonomy"], new["difficulty"], new["topic"]) == (1, "Remember", "Easy", "Units")
        assert paper["sections"][0]["questions"][0] == PAPER["sections"][0]["questions"][0]
        assert paper["sections"][1] == PAPER["sections"][1]
        stored = (await ac.get(f"/papers/{pid}", headers=_headers(OWNER))).json()["paper"]
        assert stored == paper

        # An MCQ without four options is retried, then refused without touching the paper.
        with patch.object(client, "chat_with_schema", new=AsyncMock(return_value={"question": "q", "answer": "a"})):
            r = await ac.post(f"/papers/{pid}/sections/0/questions/0/regenerate", headers=_headers(OWNER))
        assert r.status_code == 502
        assert (await ac.get(f"/papers/{pid}", headers=_headers(OWNER))).json()["paper"] == paper


@pytest.mark.asyncio
async def test_delete_paper_and_course_cascade(surreal_db, api):
    from app.courses import delete_course

    await _setup(surreal_db)
    async with api() as ac:
        pid = (await _generate(ac))["paper_id"]
        keep = (await _generate(ac))["paper_id"]
        r = await ac.delete(f"/papers/{pid}", headers=_headers(OWNER))
        assert r.status_code == 200
        assert (await ac.get(f"/papers/{pid}", headers=_headers(OWNER))).status_code == 404
        listed = (await ac.get("/papers", params={"course": COURSE}, headers=_headers(OWNER))).json()
        assert [p["paper_id"] for p in listed] == [keep]
    await delete_course(COURSE)
    assert await surreal_db.query("SELECT * FROM question_paper WHERE course_code = $c", {"c": COURSE}) == []


@pytest.mark.asyncio
async def test_course_row_delete_cascades_papers(surreal_db, api):
    await _setup(surreal_db)
    async with api() as ac:
        await _generate(ac)
    await surreal_db.query("DELETE course WHERE course_code = $c", {"c": COURSE})
    assert await surreal_db.query("SELECT * FROM question_paper WHERE course_code = $c", {"c": COURSE}) == []
