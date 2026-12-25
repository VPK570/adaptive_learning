"""The report card of a module test (#216)."""
# ruff: noqa: F811
import json

import pytest

from app.marking import mark_script
from app.report_card import totals
from tests.test_marking import marking  # noqa: F401
from tests.test_module_test import MODEL, PAPER, paper  # noqa: F401
from tests.test_script import ME, OTHER, TEST, finish, taking  # noqa: F401
from tests.test_unit_practice import api  # noqa: F401

REPORT = f"{TEST}/report"


def test_topics_and_totals():
    def item(topic, result, marks, of):
        return {"topic": topic, "result": result, "marks": marks, "of": of}
    got = totals([item("A", "right", 3, 3), item("A", "partly", 4, 8), item("B", "wrong", 0, 1), item("B", "partly", 1, 1),
                  item("C", "unmarked", None, 3), item("C", "cancelled", None, 5), item("D", "right", 7, 10), item("E", "wrong", 0, 1)])
    assert (got["marks"], got["total"], got["unmarked"], got["unmarked_marks"]) == (15, 27, 1, 3)
    assert got["counts"] == {"right": 2, "partly": 2, "wrong": 2}
    assert [(t["topic"], t["level"]) for t in got["topics"]] == [("D", "strong"), ("A", "fair"), ("B", "fair"), ("E", "weak")]


@pytest.mark.asyncio
async def test_the_report_waits_for_the_marks_and_adds_up(marking):
    assert (await marking("GET", REPORT)).status_code == 403
    await marking("POST", f"{TEST}/start")
    res = await marking("GET", REPORT)
    assert res.status_code == 403 and MODEL not in res.text
    script = await marking.hand_in(right=4)
    got = (await marking("GET", REPORT)).json()
    assert got["state"] == "marking" and (got["marked"], got["written"]) == (0, 3) and "items" not in got
    await mark_script(script, "run")
    got = (await marking("GET", REPORT)).json()
    assert got["state"] == "ready" and got["title"] == "Diodes"
    assert got["marks"] == sum(i["marks"] for i in got["items"]) == 4 + 14 and got["total"] == sum(i["of"] for i in got["items"]) == 20
    assert got["counts"] == {"right": 7, "partly": 0, "wrong": 2}
    assert sum(t["marks"] for t in got["topics"]) == 18 and sum(t["of"] for t in got["topics"]) == 20
    long = got["items"][-1]
    assert long["answer"].startswith(MODEL) and long["source"]["page"] == 1 and long["text"].startswith("SECRET POINT")
    assert sum(p["given"] for p in long["points"]) == long["marks"] == 8 and long["points"][0]["evidence"] in long["text"]
    assert got["items"][0]["ms"] == 9000 and got["items"][0]["pace"] is None
    # Opened again it is the same.
    assert (await marking("GET", REPORT)).json() == got


@pytest.mark.asyncio
async def test_an_answer_that_could_not_be_marked_is_not_a_zero(marking):
    script = await marking.hand_in()
    marking.marker.reply = lambda answer, n: "?" if n == 4 else marking.marker.yes(answer, n)
    await mark_script(script, "run")
    got = (await marking("GET", REPORT)).json()
    long = got["items"][-1]
    assert got["state"] == "ready" and (long["result"], long["marks"]) == ("unmarked", None)
    assert all(p["given"] is None for p in long["points"])
    assert (got["marks"], got["total"], got["unmarked"], got["unmarked_marks"]) == (12, 20, 1, 8)


@pytest.mark.asyncio
async def test_corrections_reach_the_report(marking):
    script = await marking.hand_in(right=6)
    await mark_script(script, "run")
    first, second = marking.items[0], marking.items[1]
    await marking("POST", f"{PAPER}/questions/{first['id']}/key", "prof", json={"correct_index": (first["correct_index"] + 1) % 4})
    await marking("POST", f"{PAPER}/questions/{second['id']}/cancel", "prof")
    got = (await marking("GET", REPORT)).json()
    assert (got["marks"], got["total"]) == (18, 19)
    assert [i["result"] for i in got["items"][:3]] == ["wrong", "cancelled", "right"]


@pytest.mark.asyncio
async def test_slow_answers_are_the_ones_the_shared_rule_names(marking):
    """The report shows what `pace.labels` says, which is what the revision page will use."""
    from app.pace import answer_times, labels
    from app.test_learning import log_key
    script = await marking.hand_in()
    await marking.db.query("UPDATE $id SET answers = $a", {"id": (await marking.db.query("SELECT id FROM test_script"))[0]["id"], "a": {
        **(await marking.db.query("SELECT answers FROM test_script"))[0]["answers"],
        marking.by["mcq"][2]: {"choice": 1, "text": "", "flagged": False, "rev": 1, "writer": "t", "seq": 1, "spent": {"t": 90_000}}}})
    await mark_script(script, "run")
    items = {i["id"]: i for i in (await marking("GET", REPORT)).json()["items"]}
    assert {q: i["pace"] for q, i in items.items() if i["pace"]} == {marking.by["mcq"][2]: "slow"}
    assert labels(await answer_times(ME, "A101")) == {log_key(script, marking.by["mcq"][2]): "slow"}


@pytest.mark.asyncio
async def test_students_only_see_their_own(marking):
    script = await marking.hand_in(right=6)
    await mark_script(script, "run")
    assert (await marking("GET", REPORT, OTHER)).status_code == 403
    await finish("unit:u1", "unit:u2", who=OTHER)
    other = await marking.hand_in({}, right=0, who=OTHER)
    await mark_script(other, "run")
    mine, theirs = (await marking("GET", REPORT)).json(), (await marking("GET", REPORT, OTHER)).json()
    assert (mine["marks"], theirs["marks"]) == (20, 0) and mine["script_id"] != theirs["script_id"]
    assert ME not in json.dumps(theirs)
    for who in ("outsider@test.com", "prof", "stranger"):
        assert (await marking("GET", REPORT, who)).status_code == 403
