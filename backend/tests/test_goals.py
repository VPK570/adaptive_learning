"""The subject boxes of the home screen (#221)."""
# ruff: noqa: F811
from datetime import datetime

import pytest

from app.courses import create_course, set_enrollments
from app.db import SurrealPool
from app.goals import next_goal
from app.marking import mark_script
from app.units import course_modules, module_names
from tests.test_marking import marking  # noqa: F401
from tests.test_module_test import PAPER, paper  # noqa: F401
from tests.test_script import ME, finish, taking  # noqa: F401
from tests.test_unit_practice import api  # noqa: F401


async def goals(api):
    return {s["course_code"]: s for s in (await api("GET", "/students/me/goals")).json()["subjects"]}


def unit(title, *states, last_at=None):
    return {"title": title, "steps": dict(zip(("read", "flashcards", "quiz"), states)), "last_at": last_at}


def module(no, *units, percent=0):
    return {"module_no": no, "title": f"M{no}", "percent": percent, "units": list(units)}


def test_the_current_module_is_the_one_last_worked_in():
    done, half, new = ("done",) * 3, ("done", "open", "locked"), ("open", "locked", "locked")
    left, over = {"submitted_at": None, "state": "locked"}, {"submitted_at": "x", "state": "ready"}
    modules = [module(1, unit("a", *done, last_at=1)), module(2, unit("b", *new)), module(3, unit("c", *half, last_at=5)), module(4)]

    def now(*tests, mods=modules):
        got = next_goal(mods, dict(zip((1, 2, 3), tests)))
        return got["module_no"], got["state"], got["next_unit"]
    taken, waiting = {**left, "state": "open"}, {**left, "state": "making"}
    assert now(taken, left, left) == (3, "units", "c")
    ready = [module(1, unit("a", *done, last_at=9)), module(2, unit("b", *new)), module(3, unit("c", *done, last_at=5))]
    assert now(taken, left, over, mods=ready) == (1, "test", None)
    assert now(over, left, over, mods=ready) == (2, "units", "b")          # the first one with something left
    assert now(waiting, left, over, mods=ready) == (2, "units", "b")
    ready[1] = module(2, unit("b", *done, last_at=2))
    assert now(over, waiting, over, mods=ready) == (2, "waiting", None)
    assert now(over, over, over, mods=ready) == (3, "done", None)
    assert next_goal([module(4)], {}) is None and next_goal([], {}) is None


@pytest.mark.asyncio
async def test_the_percentage_is_the_roadmaps(marking):
    async def both():
        roadmap = (await marking("GET", "/courses/A101/roadmap")).json()["modules"][0]
        goal = (await goals(marking))["A101"]["goal"]
        assert (goal["percent"], goal["title"]) == (roadmap["percent"], roadmap["title"])
        return goal
    await marking.db.query("DELETE unit_progress")
    assert (await both())["percent"] == 0
    await finish("unit:u1")
    goal = await both()
    assert (goal["percent"], goal["state"], goal["next_unit"]) == (50, "units", "u2")
    # The roadmap picks the module to go on with by the same dates (lib/roadmapNext.ts).
    units = (await marking("GET", "/courses/A101/roadmap")).json()["modules"][0]["units"]
    assert datetime.fromisoformat(units[0]["last_at"]) and units[1]["last_at"] is None
    await finish("unit:u2")
    assert (await both())["state"] == "test"
    script = await marking.hand_in()
    await mark_script(script, "run")
    goal = await both()
    assert (goal["state"], goal["modules_done"], goal["modules"]) == ("done", 1, 1)
    # A unit that faculty add later: the roadmap says so, and so does this.
    await marking.db.query("CREATE unit:u3 CONTENT $u", {"u": {
        "course_code": "A101", "module_no": 1, "position": 3, "title": "u3", "topics": ["New"], "status": "published", "pages": []}})
    goal = await both()
    assert (goal["percent"], goal["state"], goal["next_unit"]) == (67, "units", "u3")


@pytest.mark.asyncio
async def test_one_request_for_all_subjects(taking, monkeypatch):
    """More subjects don't mean more queries. One has no roadmap, one no faculty."""
    count, checkout = 0, SurrealPool._checkout

    async def counting(self):
        nonlocal count
        count += 1
        return await checkout(self)
    monkeypatch.setattr(SurrealPool, "_checkout", counting)
    await goals(taking)                 # who the user is, is looked up once and kept
    count = 0
    await goals(taking)
    one, codes = count, [f"C10{i}" for i in range(1, 6)]
    for code in codes:
        await create_course(code, code, "d", owner_email="prof@test.com")
    await set_enrollments(ME, ["A101", *codes], assigned_by="boss@test.com")
    await taking.db.query("UPDATE course SET owner_email = NONE WHERE course_code = 'C101'")
    count = 0
    got = await goals(taking)
    assert count == one and set(got) == {"A101", *codes}
    assert got["C101"]["goal"] is None and got["C101"]["owner_name"] is None and got["C102"]["owner_name"]
    assert "owner_email" not in str(got) and "prof@test.com" not in str(got)
    await set_enrollments(ME, [], assigned_by="boss@test.com")
    assert await goals(taking) == {}
    for who in ("prof", "admin"):
        assert (await taking("GET", "/students/me/goals", who)).status_code == 403


@pytest.mark.asyncio
async def test_a_test_that_is_taken_back_leaves_the_module_waiting(taking):
    await taking("POST", f"{PAPER}/unpublish", "prof")
    goal = (await goals(taking))["A101"]["goal"]
    assert (goal["state"], goal["percent"]) == ("waiting", 100)


@pytest.mark.asyncio
async def test_the_short_module_list_is_the_curriculums(taking):
    """Also with a module that isn't assessed and topics without a module."""
    async def same():
        full = [{"module_no": m["module_no"], "title": m["title"]} for m in await course_modules("A101")]
        assert (await module_names(["A101"]))["A101"] == full
        return [m["module_no"] for m in full]
    await taking.db.query("CREATE course_module SET course_code = 'A101', module_no = 2, title = 'Guest talk', assessable = false")
    assert await same() == [1]
    await taking.db.query("UPDATE course_topic SET module_no = NONE WHERE topic_name = 'BJT'")
    assert await same() == [1, 0]
