"""Making, editing and publishing the test of a module (#212)."""
import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from app.module_test import (
    KINDS,
    blueprint,
    load_test,
    make_test,
    problem,
    uncovered,
    usable,
)
from app.paper_generator import PaperMismatchError
from app.provider_router import router as provider
from app.unit_content import ContentError
from tests.test_unit_practice import api  # noqa: F401  (fixture)

PAPER = "/courses/A101/modules/1/test/paper"
KEY, MODEL, POINT = "The right option", "SECRET MODEL ANSWER", "SECRET POINT"


class Examiner:
    """Stands in for the LLM: as many questions as it is asked for, quoting passage 1."""

    def __init__(self):
        self.prompts, self.n, self.change = [], 0, lambda q, kind: q

    async def chat(self, messages, **kw):
        assert kw["purpose"] == "module_test"
        prompt = messages[0]["content"]
        self.prompts.append(prompt)
        count, name = prompt.split("Write ")[1].split()[:2]
        kind = next(k for k, v in KINDS.items() if v.name == name)
        out = []
        for _ in range(int(count)):
            self.n += 1
            q = {"question": f"Exam question {self.n}?", "bloom_level": 2, "source": 1, "quote": "conducts current in one direction only"}
            q |= ({"options": [f"A) wrong {self.n}", f"B) {KEY} {self.n}", "C) other", "D) none"], "answer": f"{KEY} {self.n}",
                   "explanation": f"SECRET WHY {self.n}"} if kind == "mcq"
                  else {"answer": f"{MODEL} {self.n}", "points": [f"{POINT} {self.n} number {i}" for i in range(KINDS[kind].points)]})
            out.append(self.change(q, kind))
        return json.dumps(out)


@pytest_asyncio.fixture
async def paper(api, monkeypatch, no_background_test):  # noqa: F811
    """The course of `api` with its two units published, and a test that can be made."""
    await api.db.query("UPDATE unit SET status = 'published'")
    api.examiner = Examiner()
    monkeypatch.setattr(provider, "chat", AsyncMock(side_effect=api.examiner.chat))
    api.test_jobs = no_background_test

    async def make():
        res = await api("POST", PAPER, "prof")
        assert res.status_code == 202, res.text
        job = {k: v for k, v in no_background_test.await_args.kwargs.items() if k != "owner_email"}
        await make_test(**job)
        return (await api("GET", PAPER, "prof")).json()
    api.make = make
    yield api


def test_every_unit_gets_questions_and_big_modules_stay_short():
    for units in range(1, 13):
        plan = blueprint(units)
        assert len(plan) == units and all(p["mcq"] >= 2 and p["short_answer"] >= 1 for p in plan)
        assert 1 <= sum(p["long_answer"] for p in plan) <= 3
        marks = sum(p[k] * KINDS[k].marks for p in plan for k in KINDS)
        assert 20 <= marks <= 30 + 5 * units


def test_coverage_goes_by_topic():
    units = [{"title": "One", "topics": ["a", "b"]}, {"title": "Two", "topics": ["c"]}]
    q = {"topic": "b", "type": "mcq", "marks": 1}
    assert uncovered(units, [q]) == ["Two"]
    assert uncovered(units, [q, {**q, "topic": "c", "cancelled": True}]) == ["Two"]
    assert "“Two”" in problem(units, [q])
    assert "short-answer and no long-answer" in problem(units[:1], [q])


def test_only_whole_questions_are_usable():
    mcq = {"question": "Q?", "options": ["a", "b", "c", "d"], "answer": "B", "explanation": "x"}
    assert usable(mcq, "mcq")["correct_index"] == 1       # the letter of an option will do, as in papers
    written = {"question": "Q?", "answer": "A", "points": ["one", "two"]}
    assert [p["marks"] for p in usable(written, "short_answer")["points"]] == [2, 1]
    assert [p["marks"] for p in usable({**written, "points": list("abcd")}, "long_answer")["points"]] == [2, 2, 2, 2]
    for bad, kind in ((None, "mcq"), ({**mcq, "answer": "e"}, "mcq"), ({**mcq, "options": ["a", "a", "b", "c"]}, "mcq"),
                      ({**written, "points": ["same", "same"]}, "short_answer"), ({**written, "answer": ""}, "long_answer"),
                      ({**written, "question": 3}, "short_answer"), ({**written, "points": list("abcd")}, "short_answer")):
        with pytest.raises(PaperMismatchError):
            usable(bad, kind)


@pytest.mark.asyncio
async def test_the_test_is_made_in_the_background_and_covers_every_unit(paper):
    got = (await paper("GET", PAPER, "prof")).json()
    assert got["status"] == "none" and got["items"] == []
    res = (await paper("POST", PAPER, "prof")).json()
    assert res["status"] == "making" and not paper.examiner.prompts
    got = await paper.make()
    assert (got["status"], got["published"], got["missing"], got["outdated"]) == ("ready", False, [], False)
    assert [q["type"] for q in got["items"]] == ["mcq"] * 6 + ["short_answer"] * 2 + ["long_answer"]
    assert {q["unit"] for q in got["items"]} == {"u1", "u2"}
    assert got["marks"] == 6 + 2 * 3 + 8 == sum(q["marks"] for q in got["items"])
    for q in got["items"]:
        assert q["source"]["page"] == 1 and q["answer"]
        if q["type"] != "mcq":
            assert sum(p["marks"] for p in q["points"]) == q["marks"]
    row = (await paper("GET", "/courses/A101/units", "prof")).json()["modules"][0]["test"]
    assert row["status"] == "ready" and row["questions"] == 9


@pytest.mark.asyncio
async def test_a_unit_without_questions_fails_the_whole_test(paper):
    """The prompt asks for every unit; the code checks it."""
    paper.examiner.change = lambda q, kind: {} if "on: BJT" in paper.examiner.prompts[-1] else q
    await paper("POST", PAPER, "prof")
    with pytest.raises(ContentError, match="Nothing is asked about “u2”"):
        await make_test("A101", 1, paper.test_jobs.await_args.kwargs["run"])
    paper.examiner.change = lambda q, kind: {} if kind == "long_answer" else q
    with pytest.raises(ContentError, match="no long-answer question"):
        await make_test("A101", 1, paper.test_jobs.await_args.kwargs["run"])


@pytest.mark.asyncio
async def test_replaced_runs_and_a_queue_that_is_down(paper):
    await paper("POST", PAPER, "prof")
    old = paper.test_jobs.await_args.kwargs["run"]
    await paper.make()
    assert await make_test("A101", 1, old) == 0
    paper.test_jobs.side_effect = OSError("broker down")
    res = (await paper("POST", PAPER, "prof")).json()
    assert res["status"] == "failed" and "queued" in res["error"]
    await paper.db.query("UPDATE unit SET status = 'draft'")
    assert (await paper("POST", PAPER, "prof")).status_code == 422


@pytest.mark.asyncio
async def test_faculty_edit_replace_and_delete_before_publishing(paper):
    items = (await paper.make())["items"]
    mcq, short, long = items[0], items[6], items[8]

    async def change(method, q, path="", who="prof", **body):
        return await paper(method, f"{PAPER}/questions/{q['id']}{path}", who, **({"json": body} if body else {}))
    got = (await change("PUT", mcq, question="New?", answer="Why", options=["a", "b", "c", "d"], correct_index=3)).json()["items"][0]
    assert (got["question"], got["correct_index"], got["answer"], got["edited"], got["marks"]) == ("New?", 3, "Why", True, 1)
    assert (await change("PUT", mcq, question="New?", options=["a", "a", "c", "d"], correct_index=0)).status_code == 422
    # What a written question is worth follows from its points.
    res = (await change("PUT", short, question="S?", answer="A", points=[{"text": "p", "marks": 2}, {"text": "q", "marks": 3}])).json()
    assert res["items"][6]["marks"] == 5 and res["marks"] == 22
    for bad in ({"answer": "", "points": [{"text": "p", "marks": 1}]}, {"answer": "A", "points": []}, {"answer": "A", "points": [{"text": " ", "marks": 1}]}):
        assert (await change("PUT", short, question="S?", **bad)).status_code == 422
    after = (await change("POST", short, "/remake")).json()["items"][6]
    assert after["id"] != short["id"] and after["unit"] == short["unit"] and after["marks"] == 3
    assert (await change("DELETE", short)).status_code == 404
    # The only long answer, and the last question about a unit, have to stay.
    assert "long-answer" in (await change("DELETE", long)).json()["detail"]
    assert len((await change("DELETE", mcq)).json()["items"]) == 8
    paper.examiner.change = lambda q, kind: {}
    assert (await change("POST", long, "/remake")).status_code == 422
    provider.chat.side_effect = ValueError("no key")
    assert (await change("POST", long, "/remake")).status_code == 502


@pytest.mark.asyncio
async def test_publishing_needs_every_unit_covered(paper):
    assert (await paper("POST", f"{PAPER}/publish", "prof")).status_code == 404
    await paper.make()
    assert (await paper("POST", f"{PAPER}/publish", "prof")).json()["published"]
    assert not (await paper("POST", f"{PAPER}/unpublish", "prof")).json()["published"]
    # A unit the test knows nothing about.
    await paper.db.query("CREATE unit:u3 CONTENT { course_code: 'A101', module_no: 1, position: 3, title: 'New unit', "
                         "topics: ['Zener'], status: 'published', pages: [] }")
    got = (await paper("GET", PAPER, "prof")).json()
    assert got["missing"] == ["New unit"]
    res = await paper("POST", f"{PAPER}/publish", "prof")
    assert res.status_code == 422 and "New unit" in res.json()["detail"]
    # Merged into another unit, its topics are covered again; faculty are told that something changed.
    await paper.db.query("DELETE unit:u3; UPDATE unit:u2 SET topics += 'Zener'")
    got = (await paper("POST", f"{PAPER}/publish", "prof")).json()
    assert got["published"] and got["outdated"] and got["missing"] == []
    # Made again, it has to be looked at again.
    assert (await paper("POST", PAPER, "prof")).json()["published"] is False


@pytest.mark.asyncio
async def test_a_locked_test_only_takes_corrections(paper):
    items = (await paper.make())["items"]
    await paper("POST", f"{PAPER}/publish", "prof")
    q = f"{PAPER}/questions/{items[0]['id']}"
    assert (await paper("POST", f"{q}/cancel", "prof")).status_code == 422    # nobody has started: just edit it
    await paper.db.query("UPDATE module_test SET locked_at = time::now()")
    for method, url, body in (("PUT", q, {"question": "x", "options": ["a", "b", "c", "d"], "correct_index": 0}), ("DELETE", q, None),
                              ("POST", f"{q}/remake", None), ("POST", PAPER, None), ("POST", f"{PAPER}/unpublish", None)):
        res = await paper(method, url, "prof", json=body)
        assert res.status_code == 422 and "cancel a question" in res.json()["detail"], url
    got = (await paper("POST", f"{q}/key", "prof", json={"correct_index": 0})).json()
    assert got["items"][0]["correct_index"] == 0 and got["marks"] == 20
    assert (await paper("POST", f"{PAPER}/questions/{items[7]['id']}/key", "prof", json={"correct_index": 0})).status_code == 422
    got = (await paper("POST", f"{q}/cancel", "prof")).json()
    assert got["items"][0]["cancelled"] and got["marks"] == 19 and got["questions"] == 8
    assert (await paper("POST", f"{q}/cancel", "prof")).status_code == 422
    # A run that was still under way when the first student started changes nothing.
    await paper.db.query("UPDATE module_test SET status = 'making'")
    test = await load_test("A101", 1)
    assert await make_test("A101", 1, test["run"]) == 0


@pytest.mark.asyncio
async def test_the_paper_is_for_the_courses_own_faculty(paper):
    await paper.make()
    q = f"{PAPER}/questions/abc"
    for who in ("stranger", "me@test.com", "outsider@test.com"):
        for method, url in (("GET", PAPER), ("POST", PAPER), ("POST", f"{PAPER}/publish"), ("POST", f"{PAPER}/unpublish"),
                            ("DELETE", q), ("POST", f"{q}/remake"), ("POST", f"{q}/cancel")):
            assert (await paper(method, url, who)).status_code == 403, (who, url)
        assert (await paper("POST", f"{q}/key", who, json={"correct_index": 0})).status_code == 403
        assert (await paper("PUT", q, who, json={"question": "x"})).status_code == 403


@pytest.mark.asyncio
async def test_the_test_goes_with_its_course(paper):
    from app.courses import delete_course
    await paper.make()
    await paper.db.query("CREATE course CONTENT { course_code: 'Z1', course_name: 'z', description: '', icon: '' }")
    await paper.db.query("UPDATE module_test SET course_code = 'Z1'")
    await paper.db.query("DELETE course WHERE course_code = 'Z1'")          # the event
    assert not await paper.db.query("SELECT id FROM module_test")
    await paper.make()
    await delete_course("A101")
    assert not await paper.db.query("SELECT id FROM module_test")


def test_a_failed_run_is_recorded_for_faculty(monkeypatch):
    from app import tasks
    said = []

    class Loop:
        def run_until_complete(self, work):
            said.append(work.cr_frame.f_locals.get("message"))
            work.close()
            if len(said) == 1:
                raise ContentError("Nothing is asked about “u2”.")
    monkeypatch.setattr(tasks, "_worker_loop", Loop())
    with pytest.raises(ContentError):
        tasks.make_module_test_task.run(course_code="A101", module_no=1, run="r", owner_email="p")
    assert said == [None, "Nothing is asked about “u2”."]
