"""Faculty read scripts (#217) and look at marks again (#218)."""
# ruff: noqa: F811
import asyncio
import json

import pytest

from app.courses import create_course
from app.knowledge_state import KnowledgeStateManager
from app.marking import due_scripts, mark_script
from tests.test_marking import marking  # noqa: F401
from tests.test_module_test import PAPER, paper  # noqa: F401
from tests.test_report_card import REPORT
from tests.test_script import ME, OTHER, TEST, finish, taking  # noqa: F401
from tests.test_unit_practice import api  # noqa: F401

SCRIPTS = f"{TEST}/scripts"


async def key_of(marking, who=ME):
    return next(s["script"] for s in (await marking("GET", SCRIPTS, "prof")).json()["scripts"] if s["email"] == who)


async def change(marking, qid, points, who="prof", key=None, **body):
    return await marking("PUT", f"{SCRIPTS}/{key or await key_of(marking)}/questions/{qid}", who, json={"points": points, **body})


async def long_with(marking, marks_given):
    """A marked script whose long answer got `marks_given` (0 or all) of its 8 marks."""
    long = marking.by["long_answer"][0]
    script = await marking.hand_in(None if marks_given else {
        **{q: f"SECRET POINT model answer number {i}" for i, q in enumerate(marking.by["short_answer"])}, long: "Something else entirely"})
    await mark_script(script, "run")
    return script, long


@pytest.mark.asyncio
async def test_faculty_list_and_read_scripts(marking):
    assert (await marking("GET", SCRIPTS, "prof")).json() == {"scripts": [], "rechecks": []}
    script = await marking.hand_in(right=4)
    await finish("unit:u1", "unit:u2", who=OTHER)
    await marking("POST", f"{TEST}/start", OTHER)
    await mark_script(script, "run")
    for who in ("prof", "admin"):
        rows = (await marking("GET", SCRIPTS, who)).json()["scripts"]
        assert [(r["email"], r["marks"], r["total"], r["unmarked"]) for r in rows] == [(ME, 18, 20, 0), (OTHER, None, 20, 0)]
        assert all(r["name"] for r in rows)
        got = (await marking("GET", f"{SCRIPTS}/{rows[0]['script']}", who)).json()
        assert got["email"] == ME and got["marks"] == 18 == sum(i["marks"] for i in got["items"])
        assert got["items"][-1]["text"].startswith("SECRET POINT") and got["items"][-1]["points"]
        # Still being written: nobody's business yet.
        assert (await marking("GET", f"{SCRIPTS}/{rows[1]['script']}", who)).status_code == 404


@pytest.mark.asyncio
async def test_only_the_courses_own_faculty(marking):
    script, long = await long_with(marking, 0)
    key = await key_of(marking)
    await create_course("B202", "B", "d", owner_email="stranger@test.com")
    for who in ("stranger", ME, OTHER):
        for res in (await marking("GET", SCRIPTS, who), await marking("GET", f"{SCRIPTS}/{key}", who),
                    await change(marking, long, [8], who, key, seen=0)):
            assert res.status_code == 403 and "SECRET" not in res.text and ME not in res.text
    # Not through a course of their own either.
    for method, path, body in (("GET", "", None), ("PUT", f"/questions/{long}", {"points": [8], "seen": 0})):
        assert (await marking(method, f"/courses/B202/modules/1/test/scripts/{key}{path}", "stranger", json=body)).status_code == 404
    assert (await marking("GET", f"/courses/A101/modules/2/test/scripts/{key}", "prof")).status_code == 404
    assert (await marking.marks(script))[long]["marks"] == 0


@pytest.mark.asyncio
async def test_names_are_in_the_scripts_only(marking):
    await long_with(marking, 0)
    for url in ("/courses/A101/units", PAPER, "/analytics?course_code=A101", "/analytics/mastery?course_code=A101", "/analytics/report/A101"):
        res = await marking("GET", url, "prof")
        assert res.status_code == 200 and ME not in res.text, url


@pytest.mark.asyncio
async def test_a_recheck_from_asking_to_the_answer(marking):
    script, long = await long_with(marking, 0)
    ask = f"{REPORT}/questions/{long}/recheck"
    before = (await marking("GET", REPORT)).json()
    assert before["marks"] == 12 and before["items"][-1]["can_recheck"] and before["items"][-1]["recheck"] is None
    got = (await marking("POST", ask, json={"reason": "I did name\x00 the point."})).json()["items"][-1]
    assert got["recheck"] == {"status": "open", "reason": "I did name the point."} and not got["can_recheck"]
    # One request per question: the first stays.
    assert (await marking("POST", ask, json={"reason": "Again"})).json()["items"][-1]["recheck"]["reason"] == "I did name the point."
    listed = (await marking("GET", SCRIPTS, "prof")).json()
    assert listed["scripts"][0]["rechecks"] == 1
    assert [(r["number"], r["reason"]) for r in listed["rechecks"]] == [(9, "I did name the point.")]
    assert (await marking("GET", "/courses/A101/units", "prof")).json()["modules"][0]["test"]["rechecks"] == 1

    points = [p["marks"] for p in got["points"]]
    log, states = await marking.log(), await KnowledgeStateManager().get_student_course_states(ME, "A101")
    res = await change(marking, long, points, seen=0, note="You did, sorry.")
    item = res.json()["items"][-1]
    assert (item["marks"], item["recheck"]["status"]) == (8, "answered") and res.json()["marks"] == 20
    assert [(c["before"], c["after"], c["note"]) for c in item["changes"]] == [(0, 8, "You did, sorry.")] and item["changes"][0]["by"]
    row = (await marking.marks(script))[long]
    assert row["marked_by"] == "prof@test.com" and row["changes"][0]["by"] == "prof@test.com" and row["changes"][0]["before"]["marks"] == 0
    # The student sees it, but not who it was.
    mine = await marking("GET", REPORT)
    assert mine.json()["marks"] == 20 == sum(i["marks"] for i in mine.json()["items"]) and "prof@test.com" not in mine.text
    assert "by" not in mine.json()["items"][-1]["changes"][0]
    assert (await marking("GET", "/courses/A101/roadmap")).json()["modules"][0]["test"]["score"] == 20
    assert (await marking("GET", "/courses/A101/units", "prof")).json()["modules"][0]["test"]["rechecks"] == 0
    # Mastery: the same answer, now right. Not another one.
    assert await due_scripts() == [script]
    await mark_script(script, "recheck")
    after, new = await marking.log(), await KnowledgeStateManager().get_student_course_states(ME, "A101")
    assert len(after) == len(log) and sum(r["is_correct"] for r in after) == sum(r["is_correct"] for r in log) + 1
    assert sum(s["total_attempts"] for s in new) == sum(s["total_attempts"] for s in states)
    assert sum(s["correct_attempts"] for s in new) == sum(s["correct_attempts"] for s in states) + 1
    assert len(marking.marker.calls) == 3 and await due_scripts() == []


@pytest.mark.asyncio
async def test_keeping_the_marks_answers_too(marking):
    script, long = await long_with(marking, 0)
    await marking("POST", f"{REPORT}/questions/{long}/recheck", json={})
    n = len((await marking.marks(script))[long]["points"])
    assert (await change(marking, long, [0] * n, seen=0)).status_code == 200
    item = (await marking("GET", REPORT)).json()["items"][-1]
    assert item["recheck"] == {"status": "answered", "reason": None} and [(c["before"], c["after"]) for c in item["changes"]] == [(0, 0)]
    assert item["marks"] == 0 and not item["can_recheck"]


@pytest.mark.asyncio
async def test_what_can_be_asked(marking):
    short, blank = marking.by["short_answer"]
    long = marking.by["long_answer"][0]
    assert (await marking("POST", f"{REPORT}/questions/{long}/recheck", json={})).status_code == 403     # not handed in
    script = await marking.hand_in({short: "SECRET POINT model answer number 0", long: "Something else"}, right=0)
    assert (await marking("POST", f"{REPORT}/questions/{long}/recheck", json={})).status_code == 422     # not marked yet
    await mark_script(script, "run")
    items = {i["id"]: i for i in (await marking("GET", REPORT)).json()["items"]}
    assert [q for q, i in items.items() if i["can_recheck"]] == [long]
    for q, status in ((marking.by["mcq"][0], 422), (blank, 422), (short, 422), ("nope", 404)):   # short: full marks
        assert (await marking("POST", f"{REPORT}/questions/{q}/recheck", json={})).status_code == status, q
    assert (await marking("POST", f"{REPORT}/questions/{long}/recheck", json={"reason": "x" * 501})).status_code == 422
    for who, status in ((OTHER, 403), ("prof", 403)):
        assert (await marking("POST", f"{REPORT}/questions/{long}/recheck", who, json={})).status_code == status
    assert all(not r.get("recheck") for r in (await marking.marks(script)).values())
    # A question that is cancelled later has nothing left to decide.
    await marking("POST", f"{REPORT}/questions/{long}/recheck", json={})
    await marking("POST", f"{PAPER}/questions/{long}/cancel", "prof")
    assert (await marking("GET", "/courses/A101/units", "prof")).json()["modules"][0]["test"]["rechecks"] == 0
    assert (await marking("GET", SCRIPTS, "prof")).json()["rechecks"] == []
    assert (await change(marking, long, [0], seen=0)).status_code == 404


@pytest.mark.asyncio
async def test_marks_stay_within_their_points(marking):
    script, long = await long_with(marking, 0)
    full = [p["marks"] for p in (await marking("GET", REPORT)).json()["items"][-1]["points"]]
    for bad in ([full[0] + 1, *full[1:]], [-1, *full[1:]], [*full, 1], []):
        assert (await change(marking, long, bad, seen=0)).status_code == 422, bad
    assert (await change(marking, marking.by["mcq"][0], [1], seen=0)).status_code == 422
    assert (await marking.marks(script))[long]["marks"] == 0


@pytest.mark.asyncio
async def test_two_decisions_at_once(marking):
    """The second was made on marks that are gone by then."""
    script, long = await long_with(marking, 0)
    full = [p["marks"] for p in (await marking("GET", REPORT)).json()["items"][-1]["points"]]
    got = await asyncio.gather(*(change(marking, long, full, seen=0) for _ in range(3)))
    assert sorted(r.status_code for r in got) == [200, 422, 422]
    assert len((await marking.marks(script))[long]["changes"]) == 1


@pytest.mark.asyncio
async def test_faculty_can_mark_what_the_model_could_not(marking):
    script = await marking.hand_in()
    long = marking.by["long_answer"][0]
    yes = marking.marker.yes
    marking.marker.reply = lambda answer, n: "?" if "number 2" in answer else yes(answer, n)
    await mark_script(script, "run")
    got = (await marking("GET", REPORT)).json()
    assert got["unmarked"] == 1 and not got["items"][-1]["can_recheck"]
    full = [p["marks"] for p in got["items"][-1]["points"]]
    res = (await change(marking, long, full, seen=None)).json()
    assert (res["marks"], res["unmarked"]) == (20, 0) and res["items"][-1]["changes"][0]["before"] is None
    calls = len(marking.marker.calls)
    await mark_script(script, "after")
    assert len(marking.marker.calls) == calls and len(await marking.log()) == 9
    assert json.dumps((await marking.db.query("SELECT status FROM test_script"))[0]["status"]) == '"marked"'
