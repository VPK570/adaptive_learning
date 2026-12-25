"""Exam portions (#199) and what is locked, open and done for a student (#200)."""
import httpx
import pytest
import pytest_asyncio

from app.courses import create_course, set_enrollments
from app.roadmap import StepLockedError, finish_step
from app.topics import store_curriculum
from tests.conftest import auth_headers

ME, OTHER, OUTSIDER = "me@test.com", "other@test.com", "outsider@test.com"
ROADMAP = "/courses/A101/roadmap"


def _module(no):
    topic = {"topic_name": f"T{no}", "subtopics": [], "prerequisites": []}
    return {"module_no": no, "title": f"Module title {no}", "assessable": True, "topics": [topic]}


@pytest_asyncio.fixture
async def api(surreal_db, make_user):
    from server import app
    users = {e: await make_user(e) for e in (ME, OTHER, OUTSIDER)}
    users["prof"] = await make_user("prof@test.com", "faculty")
    users["stranger"] = await make_user("stranger@test.com", "faculty")
    await create_course("A101", "A", "d", owner_email="prof@test.com")
    await create_course("B101", "B", "d", owner_email="prof@test.com")
    for student in (ME, OTHER):
        await set_enrollments(student, ["A101"], assigned_by="boss@test.com")
    await store_curriculum("A101", {"modules": [_module(1), _module(2), _module(3)], "outcomes": []})

    async def unit(key, module_no, position, status="published"):
        await surreal_db.query("CREATE type::record('unit', $key) CONTENT $u", {"key": key, "u": {
            "course_code": "A101", "module_no": module_no, "position": position, "title": key, "topics": [key],
            "status": status, "pages": [{"document_id": "document:x", "document": "N.pdf", "first": 1, "last": 2}]}})
    await unit("a1", 1, 1)
    await unit("a2", 1, 2)
    await unit("a3", 1, 3)
    await unit("b1", 2, 1)
    await unit("hidden", 2, 2, "draft")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as ac:
        async def call(method, url, who=ME, **kw):
            return await ac.request(method, url, headers=auth_headers(users[who]), **kw)

        async def states(who=ME):
            data = (await call("GET", ROADMAP, who)).json()
            return {u["title"]: "".join(s[0] for s in u["steps"].values()) for m in data["modules"] for u in m["units"]}

        async def finish(key, *steps, who=ME):
            for step in steps:
                await finish_step("A101", who, f"unit:{key}", step)
        call.states, call.finish, call.unit = states, finish, unit
        yield call


@pytest.mark.asyncio
async def test_each_step_opens_the_next(api):
    # d = done, o = open, l = locked; read, flashcards, quiz.
    assert await api.states() == {"a1": "oll", "a2": "lll", "a3": "lll", "b1": "oll"}
    res = await api("POST", "/courses/A101/units/unit:a1/read")
    assert res.status_code == 200
    assert {k: v for k, v in res.json().items() if k != "step_reward"} == (await api("GET", ROADMAP)).json()
    assert (await api.states())["a1"] == "dol"
    await api.finish("a1", "flashcards")
    assert await api.states() == {"a1": "ddo", "a2": "lll", "a3": "lll", "b1": "oll"}
    await api.finish("a1", "quiz")
    assert await api.states() == {"a1": "ddd", "a2": "oll", "a3": "lll", "b1": "oll"}
    await api.finish("a1", "quiz")  # again: nothing changes
    data = (await api("GET", ROADMAP)).json()
    assert [m["percent"] for m in data["modules"]] == [33, 0, 0]
    assert data["modules"][2]["units"] == []
    assert await api.states(OTHER) == {"a1": "oll", "a2": "lll", "a3": "lll", "b1": "oll"}


@pytest.mark.asyncio
async def test_locked_steps_are_refused(api):
    for key, step in (("a1", "flashcards"), ("a1", "quiz"), ("a2", "read"), ("a2", "quiz")):
        with pytest.raises(StepLockedError):
            await api.finish(key, step)
    refused = await api("POST", "/courses/A101/units/unit:a2/read")
    assert refused.status_code == 403 and "before this one" in refused.json()["detail"]
    assert (await api("GET", "/courses/A101/units/unit:a2")).status_code == 403   # nor its pages
    assert (await api("GET", "/courses/A101/units/unit:a2", "prof")).status_code == 200
    assert (await api("GET", "/courses/A101/units/unit:a1")).json()["read"] is False
    await api.finish("a1", "read")
    assert (await api("GET", "/courses/A101/units/unit:a1")).json()["read"] is True


@pytest.mark.asyncio
async def test_roadmap_needs_enrolment_and_published_units(api):
    assert (await api("GET", ROADMAP, OUTSIDER)).status_code == 403
    assert (await api("GET", ROADMAP, "prof")).status_code == 403
    assert (await api("POST", "/courses/A101/units/unit:a1/read", OUTSIDER)).status_code == 403
    for unit in ("unit:hidden", "unit:none", "nonsense"):
        assert (await api("POST", f"/courses/A101/units/{unit}/read")).status_code == 404


@pytest.mark.asyncio
async def test_a_begun_unit_stays_open_when_one_is_put_before_it(api):
    await api.finish("a1", "read", "flashcards", "quiz")
    await api.finish("a2", "read")
    await api.unit("new", 1, 1)  # same position as a1, made later: right after it
    states = await api.states()
    assert states["new"] == "oll" and states["a2"] == "dol"


@pytest.mark.asyncio
async def test_faculty_set_confirm_and_change_portions(api):
    async def put(name="CAT1", who="prof", course="A101", **body):
        return await api("PUT", f"/courses/{course}/exams/{name}", who, json=body)
    start = (await api("GET", "/courses/A101/exams", "prof")).json()
    assert start["exams"] == [{"name": n, "modules": [], "confirmed": False} for n in ("CAT1", "CAT2", "FAT")]
    assert [m["module_no"] for m in start["modules"]] == [1, 2, 3]

    assert (await put(modules=[2, 1, 2], confirmed=False)).json()["exams"][0]["modules"] == [1, 2]
    student = (await api("GET", ROADMAP)).json()["exams"]
    assert student[0] == {"name": "CAT1", "modules": [], "confirmed": False}      # not final: not shown

    await api.finish("a1", "read")
    before = await api.states()
    assert (await put(modules=[1, 2], confirmed=True)).status_code == 200
    assert (await api("GET", ROADMAP)).json()["exams"][0] == {"name": "CAT1", "modules": [1, 2], "confirmed": True}
    await put(modules=[1], confirmed=True)
    await put("FAT", modules=[1, 2, 3], confirmed=True)
    assert [e["modules"] for e in (await api("GET", ROADMAP)).json()["exams"]] == [[1], [], [1, 2, 3]]
    assert await api.states() == before

    assert (await put(modules=[], confirmed=True)).status_code == 422
    assert (await put(modules=[9], confirmed=False)).status_code == 422
    assert (await put("CAT3", modules=[1], confirmed=False)).status_code == 422
    for who in (ME, "stranger"):
        assert (await put(who=who, modules=[1], confirmed=True)).status_code == 403
        assert (await api("GET", "/courses/A101/exams", who)).status_code == 403


@pytest.mark.asyncio
async def test_portions_lose_modules_the_syllabus_dropped(api):
    await api("PUT", "/courses/A101/exams/CAT1", "prof", json={"modules": [3], "confirmed": True})
    await store_curriculum("A101", {"modules": [_module(1), _module(2)], "outcomes": []})
    assert (await api("GET", ROADMAP)).json()["exams"][0] == {"name": "CAT1", "modules": [], "confirmed": False}
