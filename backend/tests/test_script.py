"""Taking a module test (#213): the lock, saving, and handing in once."""
import asyncio
import json

import pytest
import pytest_asyncio

from app.roadmap import finish_step
from app.script import MAX_WRITERS, merge, merge_answer
from tests.test_module_test import MODEL, PAPER, POINT, paper  # noqa: F401
from tests.test_unit_practice import ME, OTHER, UNIT, api  # noqa: F401

TEST = "/courses/A101/modules/1/test"


def edit(qid="q", text="", choice=None, flagged=False, base_rev=0, writer="tab1", seq=1, ms=0):
    return dict(question_id=qid, text=text, choice=choice, flagged=flagged, base_rev=base_rev, writer=writer, seq=seq, ms=ms)


# ── Merging ──

def test_an_older_save_never_replaces_a_newer_one():
    one, _ = merge_answer(None, edit(text="a", seq=1), "long_answer")
    two, _ = merge_answer(one, edit(text="ab", seq=2), "long_answer")       # the reply to save 1 was lost: base_rev is still 0
    assert (two["text"], two["rev"]) == ("ab", 2)
    late, conflict = merge_answer(two, edit(text="a", seq=1), "long_answer")  # save 1 once more, late
    assert late["text"] == "ab" and not conflict
    # Another tab that was opened before save 2.
    other, conflict = merge_answer(two, edit(text="zzz", base_rev=1, writer="tab2"), "long_answer")
    assert other["text"] == "ab" and conflict
    # It has seen what is there and goes on from it.
    other, conflict = merge_answer(two, edit(text="abc", base_rev=2, writer="tab2"), "long_answer")
    assert (other["text"], other["rev"]) == ("abc", 3) and not conflict
    # Now the first tab is the old one, whatever its own count says.
    back, conflict = merge_answer(other, edit(text="ab!", base_rev=2, writer="tab1", seq=3), "long_answer")
    assert back["text"] == "abc" and conflict
    # The same answer from two tabs is no conflict.
    same, conflict = merge_answer(other, edit(text="abc", base_rev=0, writer="tab3"), "long_answer")
    assert same["rev"] == 3 and not conflict


def test_time_counts_once_per_tab():
    a, _ = merge_answer(None, edit(text="a", ms=5000), "short_answer")
    a, _ = merge_answer(a, edit(text="a", ms=5000), "short_answer")
    a, conflict = merge_answer(a, edit(text="b", base_rev=0, writer="tab2", ms=2000), "short_answer")
    assert conflict and sum(a["spent"].values()) == 7000                    # also of an answer that wasn't taken
    a, _ = merge_answer(a, edit(text="a", seq=0, ms=3000), "short_answer")
    assert sum(a["spent"].values()) == 7000
    for i in range(3 * MAX_WRITERS):
        a, _ = merge_answer(a, edit(text="a", writer=f"w{i}", ms=10), "short_answer")
    assert len(a["spent"]) == MAX_WRITERS and sum(a["spent"].values()) == 7000 + 30 * MAX_WRITERS


def test_answers_fit_their_question():
    questions = [{"id": "m", "type": "mcq"}, {"id": "w", "type": "long_answer"}]
    out, conflicts = merge({}, [edit("m", text="no", choice=2), edit("w", text="yes\x00", choice=2), edit("gone", text="x")], questions)
    assert set(out) == {"m", "w"} and not conflicts
    assert (out["m"]["text"], out["m"]["choice"], out["w"]["text"], out["w"]["choice"]) == ("", 2, "yes", None)


# ── The routes ──

async def finish(*units, who=ME):
    for unit in units:
        for step in ("read", "flashcards", "quiz"):
            await finish_step("A101", who, unit, step)


@pytest_asyncio.fixture
async def taking(paper):  # noqa: F811
    """A published test, and a student who may take it."""
    paper.items = (await paper.make())["items"]
    await paper("POST", f"{PAPER}/publish", "prof")
    await finish("unit:u1", "unit:u2")
    yield paper


async def state(api, who=ME):  # noqa: F811
    return (await api("GET", "/courses/A101/roadmap", who)).json()["modules"][0]["test"]["state"]


@pytest.mark.asyncio
async def test_the_test_opens_once_the_units_are_done(paper):  # noqa: F811
    async def refused(why):
        for method, path, body in (("POST", "/start", None), ("PUT", "/answers", {"answers": []}), ("POST", "/submit", {"answers": []})):
            res = await paper(method, TEST + path, json=body)
            assert res.status_code == 403, path
            if path == "/start":
                assert why in res.json()["detail"]
    await paper.make()
    await paper("POST", f"{PAPER}/publish", "prof")
    await finish("unit:u1")
    assert await state(paper) == "locked"
    await refused("Finish every unit")
    got = (await paper("GET", TEST)).json()
    assert got["units_left"] == [{"id": "unit:u2", "title": "u2"}] and "items" not in got
    # Skipped counts as done.
    await paper.db.query("CREATE unit_progress SET user_id = $u, course_code = 'A101', unit_id = 'unit:u2', skipped_at = time::now(), quiz_at = time::now()", {"u": ME})
    assert await state(paper) == "open"
    got = (await paper("GET", TEST)).json()
    assert (got["questions"], got["marks"], got["kinds"]) == (9, 20, {"mcq": 6, "short_answer": 2, "long_answer": 1})
    assert "items" not in got and "Exam question" not in json.dumps(got)     # not a word before it is started
    await paper("POST", f"{PAPER}/unpublish", "prof")
    assert await state(paper) == "making"
    await refused("isn’t ready")
    assert await state(paper, OTHER) == "locked"
    assert (await paper("GET", "/courses/A101/modules/7/test")).status_code == 404


@pytest.mark.asyncio
async def test_the_answers_are_not_in_anything_a_student_gets(taking):
    got = [await taking("POST", f"{TEST}/start"), await taking("GET", TEST)]
    qid = got[1].json()["items"][0]["id"]
    got += [await taking("PUT", f"{TEST}/answers", json={"answers": [edit(qid, choice=1)]}), await taking("GET", TEST),
            await taking("GET", "/courses/A101/roadmap"), await taking("GET", UNIT)]
    for res in got:
        assert res.status_code == 200
        for secret in (MODEL, POINT, "SECRET", "correct_index", "points", "quote", "source", "topic\"", "bloom", "difficulty"):
            assert secret not in res.text or (secret in ("topic\"",) and res is got[4]), (secret, res.url)
    assert (await taking("GET", PAPER)).status_code == 403
    items = got[1].json()["items"]
    assert len(items) == 9 and set(items[0]) == {"id", "type", "marks", "question", "options"}


@pytest.mark.asyncio
async def test_saving_reloading_and_a_second_tab(taking):
    items = (await taking("POST", f"{TEST}/start")).json()["items"]
    long = items[-1]["id"]

    async def save(**kw):
        res = await taking("PUT", f"{TEST}/answers", json={"answers": [edit(long, **kw)]})
        assert res.status_code == 200, res.text
        return res.json()["saved"][long]
    assert await save(text="First", flagged=True, ms=4000) == {"rev": 1}
    assert await state(taking) == "in_progress"
    # Starting again goes on with the same script.
    again = (await taking("POST", f"{TEST}/start")).json()
    assert again["answers"] == {long: {"text": "First", "choice": None, "flagged": True, "rev": 1}}
    assert await save(text="First and more", writer="tab2", base_rev=1) == {"rev": 2}
    got = await save(text="First, older", seq=2, base_rev=1)
    assert got["rev"] == 2 and got["newer"]["text"] == "First and more"
    assert (await taking("GET", TEST)).json()["answers"][long]["text"] == "First and more"
    # The student picks the text of this tab after all.
    assert await save(text="First, older", seq=3, base_rev=2) == {"rev": 3}
    # Several saves at once: every question keeps its answer.
    await asyncio.gather(*(taking("PUT", f"{TEST}/answers", json={"answers": [edit(q["id"], text=f"A{i}", choice=i % 4)]}) for i, q in enumerate(items[:6])))
    assert len((await taking("GET", TEST)).json()["answers"]) == 7
    assert (await taking("PUT", f"{TEST}/answers", json={"answers": [edit(long, text="x" * 10_001)]})).status_code == 422


@pytest.mark.asyncio
async def test_handing_in_takes_unsaved_answers_along_and_happens_once(taking):
    items = (await taking("POST", f"{TEST}/start")).json()["items"]
    short, long = items[-2]["id"], items[-1]["id"]
    await taking("PUT", f"{TEST}/answers", json={"answers": [edit(long, text="mine"), edit(short, text="tab two", writer="tab2")]})
    # A conflict comes first: nothing is handed in until the student has chosen.
    res = (await taking("POST", f"{TEST}/submit", json={"answers": [edit(short, text="tab one", seq=2)]})).json()
    assert res["submitted"] is False and res["saved"][short]["newer"]["text"] == "tab two"
    assert await state(taking) == "in_progress"
    bodies = [[edit(short, text="not saved yet", base_rev=1, seq=3)], [edit(short, text="not saved yet", base_rev=1, seq=3)], []]
    done = await asyncio.gather(*(taking("POST", f"{TEST}/submit", json={"answers": b}) for b in bodies[:2]))
    assert all(r.status_code == 200 and r.json()["submitted"] for r in done)
    assert sum(bool(r.json()["step_reward"]) for r in done) == 1             # XP once
    assert (await taking("POST", f"{TEST}/submit", json={"answers": [edit(short, text="too late", base_rev=2)]})).json()["submitted"]
    scripts = await taking.db.query("SELECT * FROM test_script")
    assert len(scripts) == 1 and scripts[0]["answers"][short]["text"] == "not saved yet"
    assert scripts[0]["answers"][long]["text"] == "mine"
    assert (await taking("PUT", f"{TEST}/answers", json={"answers": [edit(long, text="too late")]})).status_code == 409
    assert (await taking("POST", f"{TEST}/start")).json()["state"] == "marking"
    got = (await taking("GET", TEST)).json()
    assert got["state"] == "marking" and "items" not in got


@pytest.mark.asyncio
async def test_two_tabs_start_one_script_and_starting_locks_the_paper(taking):
    done = await asyncio.gather(*(taking("POST", f"{TEST}/start") for _ in range(3)))
    assert all(r.status_code == 200 and r.json()["state"] == "in_progress" for r in done)
    assert len(await taking.db.query("SELECT id FROM test_script")) == 1
    got = (await taking("GET", PAPER, "prof")).json()
    assert got["locked"]
    assert (await taking("DELETE", f"{PAPER}/questions/{taking.items[0]['id']}", "prof")).status_code == 422
    # What faculty do to the units afterwards doesn't take the test away.
    await taking.db.query("CREATE unit:u3 CONTENT { course_code: 'A101', module_no: 1, position: 3, title: 'New', topics: ['Zener'], status: 'published', pages: [] }")
    assert await state(taking) == "in_progress"
    # A cancelled question is gone from the booklet, and its answer is ignored.
    await taking("POST", f"{PAPER}/questions/{taking.items[0]['id']}/cancel", "prof")
    got = (await taking("GET", TEST)).json()
    assert len(got["items"]) == 8 and got["marks"] == 19


@pytest.mark.asyncio
async def test_only_students_of_the_course_take_it(taking):
    for who in ("outsider@test.com", "prof", "stranger"):
        for method, path, body in (("GET", "", None), ("POST", "/start", None), ("PUT", "/answers", {"answers": []}), ("POST", "/submit", {"answers": []})):
            assert (await taking(method, TEST + path, who, json=body)).status_code == 403, (who, path)


@pytest.mark.asyncio
async def test_scripts_go_with_the_test(taking):
    await taking("POST", f"{TEST}/start")
    await taking.db.query("DELETE module_test")
    assert not await taking.db.query("SELECT id FROM test_script")
