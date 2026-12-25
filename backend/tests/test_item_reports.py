"""Reporting a card or question (#209), and what faculty change reaching everyone who hasn't answered it."""
import asyncio
import json

import pytest

from app.item_updates import follow_cards, follow_questions
from app.roadmap import finish_step
from app.unit_content import ROUND_CARDS
from tests.test_unit_practice import ME, OTHER, OUTSIDER, UNIT, api  # noqa: F401  (fixture)

FIRST, NEW = ROUND_CARDS
UNIT2 = "/courses/A101/units/unit:u2"


async def _report(api, item_id, who=ME, reason="wrong_answer", note=""):  # noqa: F811
    return await api("POST", f"/courses/A101/items/{item_id}/report", who, json={"reason": reason, "note": note})


async def _reports(api, who="prof"):  # noqa: F811
    return (await api("GET", "/courses/A101/reports", who)).json()


async def _cards(api, url=UNIT, who=ME):  # noqa: F811
    return (await api("GET", f"{url}/flashcards", who)).json()


async def _next(api, after, redo=False):  # noqa: F811
    return (await api("POST", f"{UNIT}/flashcards/next", json={"after": after, "redo": redo})).json()


async def _edit(api, item_id, **values):  # noqa: F811
    res = await api("PUT", f"{UNIT}/items/{item_id}", "prof", json=values)
    assert res.status_code == 200, res.text


async def _remove(api, item_id, url=UNIT):  # noqa: F811
    res = await api("DELETE", f"{url}/items/{item_id}", "prof")
    assert res.status_code == 200, res.text


async def _quiz(api, who=ME, kind="quiz"):  # noqa: F811
    return (await api("POST", f"{UNIT}/{kind}", who)).json()


async def _answer(api, quiz, q, index=1):  # noqa: F811
    return await api("POST", "/quiz/answer", json={
        "quiz_id": quiz["quiz_id"], "q_index": q["q_index"], "answer_index": index, "rev": q["rev"]})


async def _save(api, quiz):  # noqa: F811
    return await api("POST", "/quiz/save", json={
        "course_code": "A101", "topic": "x", "quiz_id": quiz["quiz_id"], "questions": quiz["questions"]})


# ── Reporting ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_students_report_and_faculty_see_what_but_not_who(api, make_user):  # noqa: F811
    await api.ready()
    await finish_step("A101", OTHER, "unit:u1", "read")
    await api.db.query("UPDATE user SET name = 'Priya Will Raman' WHERE email = $me", {"me": ME})
    card = (await _cards(api))["cards"][0]
    await _cards(api, who=OTHER)
    note = "Priya here, me@test.com or p.r@vit.ac.in: this will be 0.7 V. PRIYA WILL RAMAN"
    assert (await _report(api, card["item_id"], note=note)).json() == {"status": "sent"}
    assert (await _report(api, card["item_id"], OTHER, "typo")).json() == {"status": "sent"}
    assert (await api("GET", "/courses/A101/reports/mine")).json() == [card["item_id"]]

    res = await api("GET", "/courses/A101/reports", "prof")
    [got] = res.json()
    assert got["item"]["question"] == card["question"] and got["item"]["answer"] == card["answer"]
    assert got["reports"] == 2 and got["unit"] == {"id": "unit:u1", "title": "u1"}
    assert got["reasons"] == [{"reason": "typo", "count": 1}, {"reason": "wrong_answer", "count": 1}]
    assert got["notes"] == ["[removed] here, [removed] or [removed]: this will be 0.7 V. [removed]"]
    # Nothing that says who, how or when.
    assert not any(s in res.text.lower() for s in ("priya", "raman", "@", "user", "created", "item_report:"))
    assert set(got) == {"item", "unit", "reports", "reasons", "notes", "wordings"}


@pytest.mark.asyncio
async def test_one_report_per_student_and_item(api):  # noqa: F811
    await api.ready()
    card = (await _cards(api))["cards"][0]
    several = await asyncio.gather(*(_report(api, card["item_id"], reason=r) for r in ("typo", "unclear", "typo", "typo")))
    assert {r.status_code for r in several} == {200}
    assert (await _reports(api))[0]["reports"] == 1
    # Also not after faculty looked at it.
    assert (await api("POST", f"/courses/A101/reports/{card['item_id']}/dismiss", "prof")).json() == []
    await _report(api, card["item_id"])
    assert await _reports(api) == []
    # The database says so, not only this code.
    with pytest.raises(Exception, match="item_report_uniq"):
        await api.db.query("CREATE item_report SET user_id = $me, course_code = 'A101', item_id = $i, reason = 'typo'",
                           {"me": ME, "i": card["item_id"]})
    # Somebody else's report shows it again.
    await finish_step("A101", OTHER, "unit:u1", "read")
    await _cards(api, who=OTHER)
    await _report(api, card["item_id"], OTHER, "unclear")
    assert (await _reports(api))[0]["reasons"] == [{"reason": "unclear", "count": 1}]


@pytest.mark.asyncio
async def test_only_items_the_student_was_given_can_be_reported(api):  # noqa: F811
    await api.ready()
    content = await api.content()
    first, second = content["cards"][0]["id"], content["cards"][FIRST]["id"]
    question = content["questions"][0]["id"]
    assert (await _report(api, first)).status_code == 404                  # hasn't opened the cards
    await _cards(api)
    assert (await _report(api, first)).status_code == 200
    for item in (second, question, "unit_item:none", "user:1", "x"):
        assert (await _report(api, item)).status_code == 404, item
    await finish_step("A101", ME, "unit:u1", "flashcards")
    quiz = await _quiz(api)
    assert (await _report(api, question)).status_code == 200
    await _save(api, quiz)
    assert (await _report(api, content["questions"][1]["id"])).status_code == 200   # from the results
    assert (await _report(api, content["questions"][2]["id"], reason="other", note=" ")).status_code == 422
    assert (await _report(api, content["questions"][2]["id"], reason="bad idea")).status_code == 422


@pytest.mark.asyncio
async def test_who_can_see_reports(api, make_user):  # noqa: F811
    await api.ready()
    card = (await _cards(api))["cards"][0]["item_id"]
    await _report(api, card)
    from tests.conftest import auth_headers
    admin = await make_user("boss2@test.com", "admin")
    for who in (ME, OTHER, OUTSIDER, "stranger"):
        assert (await api("GET", "/courses/A101/reports", who)).status_code == 403
        assert (await api("POST", f"/courses/A101/reports/{card}/dismiss", who)).status_code == 403
    assert (await _report(api, card, OUTSIDER)).status_code == 403
    assert (await _report(api, card, "prof")).status_code == 403
    import httpx

    from server import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as ac:
        assert len((await ac.get("/courses/A101/reports", headers=auth_headers(admin))).json()) == 1
    assert len(await _reports(api)) == 1


@pytest.mark.asyncio
async def test_an_old_card_is_reported_as_the_item_of_its_own_unit(api):  # noqa: F811
    await api.ready()
    await api.rate(False, *[True] * (FIRST - 1))
    await _next(api, 0)
    await api.rate(False, *[True] * NEW)
    await finish_step("A101", ME, "unit:u1", "quiz")
    await finish_step("A101", ME, "unit:u2", "read")
    old = next(c for c in (await _cards(api, UNIT2))["cards"] if c["from_unit"])
    assert (await _report(api, old["item_id"])).json() == {"status": "sent"}
    [got] = await _reports(api)
    assert got["unit"]["id"] == "unit:u1" and got["item"]["question"] == old["question"]
    # Taking it out in its own unit takes it out here.
    await _remove(api, old["item_id"])
    assert not any(c["from_unit"] for c in (await _cards(api, UNIT2))["cards"])


@pytest.mark.asyncio
async def test_what_faculty_do_ends_the_reports(api):  # noqa: F811
    await api.ready()
    ids = [c["item_id"] for c in (await _cards(api))["cards"]]
    for i in ids[:3]:
        await _report(api, i)
    await _edit(api, ids[0], question="Better?", answer="Yes")
    await _remove(api, ids[1])
    assert [r["item"]["id"] for r in await _reports(api)] == [ids[2]]
    await api("POST", f"{UNIT}/items/{ids[2]}/remake", "prof")
    assert await _reports(api) == []
    # Another question in its place can be reported; one that was corrected can't be by the same student.
    await _cards(api)
    await _report(api, ids[2])
    await _report(api, ids[0])
    assert [r["item"]["id"] for r in await _reports(api)] == [ids[2]]


@pytest.mark.asyncio
async def test_a_report_about_a_version_that_was_corrected_meanwhile(api):  # noqa: F811
    await api.ready()
    ids = [c["item_id"] for c in (await _cards(api))["cards"]]
    await _edit(api, ids[0], question="Better?", answer="Yes")
    await _remove(api, ids[1])
    for i in ids[:2]:
        assert (await _report(api, i)).json() == {"status": "fixed"}
    assert await _reports(api) == []
    await _cards(api)                                                       # sees the correction
    assert (await _report(api, ids[0])).json() == {"status": "sent"}


@pytest.mark.asyncio
async def test_reports_go_with_their_items_and_accounts(api, make_user):  # noqa: F811
    await api.ready()
    ids = [c["item_id"] for c in (await _cards(api))["cards"]]
    await _report(api, ids[0])
    await api("POST", f"{UNIT}/content", "prof")
    await api.work()
    assert await api.db.query("SELECT * FROM item_report") == []
    from app.routers.admin import USER_SCOPED_TABLES
    assert "item_report" in dict(USER_SCOPED_TABLES)["user_id"]
    await api.db.query("DELETE unit_cards")
    await _report(api, (await _cards(api))["cards"][0]["item_id"])
    assert (await api("DELETE", "/courses/A101", "prof")).status_code == 200
    assert await api.db.query("SELECT * FROM item_report") == []


# ── Rounds that are under way ────────────────────────────────────────────────

def _run(n, ratings, **card):
    cards = [{"item_id": f"unit_item:{i}", "rev": 0, "made": 0, "question": f"q{i}", **card} for i in range(n)]
    return cards, [{"round": 1, "redo": False, "cards": list(range(n)), "ratings": ratings}]


def _item(i, **changes):
    return {"id": f"unit_item:{i}", "kind": "card", "rev": 1, "question": f"new{i}", "answer": "a", "topic": "t",
            "bloom_level": 1, "source": {}, **changes}


def test_following_changes_nothing_without_a_reason():
    cards, laps = _run(3, [{"known": True}])
    assert follow_cards(cards, laps, {}) is None                            # content was made again
    assert follow_cards(cards, laps, {"unit_item:0": _item(0, rev=0, question="q0")}) is None


def test_removed_cards_keep_their_place():
    cards, laps = _run(4, [{"known": True}])
    items = {f"unit_item:{i}": _item(i, removed_at="now") for i in (0, 2)}
    after, new = follow_cards(cards, laps, items)
    assert [c.get("gone") for c in after] == [True, None, True, None] and new[0]["cards"] == [0, 1, 3]
    assert follow_cards(after, new, items) is None
    # Nothing left: a round that had begun ends, one that hadn't goes.
    items = {f"unit_item:{i}": _item(i, removed_at="now") for i in range(4)}
    assert follow_cards(cards, laps, items)[1] == [{**laps[0], "cards": [0]}]
    assert follow_cards(cards, [{**laps[0], "ratings": []}], items)[1] == []
    done = {**laps[0], "ratings": [{"known": False}] * 4}
    assert follow_cards(cards, [done, {"round": 1, "redo": True, "cards": [0, 1], "ratings": []}], items)[1] == [done]


def test_a_replaced_card_is_new_only_to_those_who_had_not_rated_the_old_one():
    cards, laps = _run(2, [{"known": False}])
    items = {f"unit_item:{i}": _item(i, made=1) for i in range(2)}
    after, new = follow_cards(cards, laps, items)
    assert after[0]["question"] == "q0" and after[0]["gone"] and after[1]["question"] == "new1"
    assert new == laps


def test_questions_follow_until_they_are_answered():
    questions = [{"item_id": f"unit_item:{i}", "rev": 0, "question": f"q{i}"} for i in range(4)] + [{"question": "free"}]
    q = {"kind": "question", "options": ["a", "b"], "correct_index": 0}
    items = {"unit_item:0": _item(0, **q), "unit_item:1": _item(1, **q), "unit_item:2": _item(2, removed_at="now", **q)}
    after = follow_questions(questions, [1, -1, -1, -1, -1], items)
    assert [x["question"] for x in after] == ["q0", "new1", "q2", "q3", "free"]
    assert [bool(x.get("removed")) for x in after] == [False, False, True, False, False]
    assert follow_questions(after, [1, -1, -1, -1, -1], items) is None
    assert follow_questions(questions, [1, 1, 1, 1, 1], items) is None


@pytest.mark.asyncio
async def test_a_fix_reaches_a_round_that_was_started(api):  # noqa: F811
    await api.ready()
    state = await api.rate(False, True)
    ids = [c["item_id"] for c in state["cards"]]
    await _edit(api, ids[0], question="Wrong before?", answer="Right now")
    await _edit(api, ids[3], question="Fixed?", answer="Fixed")
    await _remove(api, ids[4])
    state = await _cards(api)
    assert len(state["cards"]) == FIRST - 1 and ids[4] not in [c["item_id"] for c in state["cards"]]
    assert state["cards"][3]["answer"] == "Fixed" and state["results"] == [False, True]
    state = await api.rate(*[True] * (FIRST - 3))
    assert state["round_2"] == {"wrong": 1, "new": NEW}
    state = await _next(api, 0)
    assert (state["cards"][0]["question"], state["cards"][0]["answer"]) == ("Wrong before?", "Right now")
    board = (await api.rate(*[True] * (1 + NEW)))["scoreboard"]
    assert len(board["cards"]) == FIRST - 1 + NEW
    results = [c["result"] for c in board["cards"]]
    assert results.count("corrected") == 1 and results.count("right") == FIRST - 2 + NEW


@pytest.mark.asyncio
async def test_a_card_that_was_wrong_and_then_taken_out(api):  # noqa: F811
    await api.ready()
    state = await api.rate(False, False, *[True] * (FIRST - 2))
    await _remove(api, state["cards"][0]["item_id"])
    state = await _cards(api)
    assert state["results"][0] is False and state["wrong"] == 1 and state["round_2"]["wrong"] == 1
    assert len((await _next(api, 0, redo=True))["cards"]) == 1
    await api.rate(True)
    assert len((await _next(api, 1))["cards"]) == 1 + NEW
    board = (await api.rate(*[True] * (1 + NEW)))["scoreboard"]
    assert [(c["result"], c["gone"]) for c in board["cards"][:3]] == [("wrong", True), ("corrected", False), ("right", False)]
    assert len(board["cards"]) == FIRST + NEW                                # the ratings all still count


@pytest.mark.asyncio
async def test_the_card_in_front_of_the_student_changes(api):  # noqa: F811
    await api.ready()
    first, second = (await _cards(api))["cards"][:2]

    async def rate(card, position):
        return (await api("POST", f"{UNIT}/flashcards/rate", json={
            "lap": 0, "position": position, "known": True, "item_id": card["item_id"], "rev": card["rev"]})).json()
    await _edit(api, first["item_id"], question="Fixed?", answer="Fixed")
    state = await rate(first, 0)
    assert state["results"] == [] and state["cards"][0]["question"] == "Fixed?"
    assert (await rate(state["cards"][0], 0))["results"] == [True]
    await _remove(api, second["item_id"])
    state = await rate(second, 1)
    assert state["results"] == [True] and state["cards"][1]["item_id"] not in (first["item_id"], second["item_id"])
    assert len(await api.db.query("SELECT id FROM question_log")) == 1


@pytest.mark.asyncio
async def test_removing_the_last_cards_ends_or_restarts_the_round(api):  # noqa: F811
    await api.ready()
    ids = [c["item_id"] for c in (await _cards(api))["cards"]]
    for i in ids:
        await _remove(api, i)
    state = await _cards(api)                                                # what the unit has left
    assert len(state["cards"]) == NEW and state["round"] == 1 and state["results"] == []
    state = await api.rate(*[True] * (NEW - 1))
    await _remove(api, state["cards"][-1]["item_id"])
    state = await _cards(api)
    assert state["finished"] and len(state["scoreboard"]["cards"]) == NEW - 1
    assert (await api.steps())["flashcards"] == "done"


# ── Quizzes that are under way ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_quiz_that_is_half_done_goes_on(api):  # noqa: F811
    await api.ready()
    await finish_step("A101", ME, "unit:u1", "flashcards")
    quiz = await _quiz(api)
    q = quiz["questions"]
    await _answer(api, quiz, q[0])
    await _remove(api, q[0]["item_id"])                                      # answered: stays
    await _remove(api, q[1]["item_id"])
    await _edit(api, q[2]["item_id"], question="Fixed?", options=["a", "b", "c", "d"], correct_index=3)
    # The page still has the old ones.
    for old in q[1:3]:
        res = await _answer(api, quiz, old)
        assert res.status_code == 409 and "faculty" in res.json()["detail"]
    quiz = await _quiz(api)
    assert (quiz["total"], quiz["answered"], len(quiz["questions"])) == (8, 1, 8)
    assert [x["q_index"] for x in quiz["questions"]] == [0, *range(2, 9)]
    assert quiz["questions"][1]["question"] == "Fixed?" and "correct_index" not in quiz["questions"][1]
    assert (await _answer(api, quiz, quiz["questions"][1], 3)).json()["is_correct"]
    for x in quiz["questions"][2:]:
        assert (await _answer(api, quiz, x)).json()["is_correct"]
    saved = (await _save(api, quiz)).json()
    assert (saved["score"], saved["total"], len(saved["questions"])) == (8, 8, 8)
    assert (await api.steps())["quiz"] == "done"
    # Times are matched with the right question, although one is missing in between.
    logged = await api.db.query("SELECT VALUE payload.q_index FROM learning_event WHERE event_type = 'quiz_question_answered'")
    assert sorted(logged) == [0, *range(2, 9)]


@pytest.mark.asyncio
async def test_removing_the_only_open_question_lets_the_quiz_end(api):  # noqa: F811
    await api.ready()
    await finish_step("A101", ME, "unit:u1", "flashcards")
    quiz = await _quiz(api)
    for x in quiz["questions"][:-1]:
        await _answer(api, quiz, x)
    await _remove(api, quiz["questions"][-1]["item_id"])
    quiz = await _quiz(api)
    assert quiz["answered"] == quiz["total"] == 8
    assert (await _save(api, quiz)).json()["total"] == 8
    assert (await api.steps())["quiz"] == "done"


@pytest.mark.asyncio
async def test_a_quiz_without_any_questions_left_is_started_again(api):  # noqa: F811
    await api("POST", "/courses/A101/modules/1/publish", "prof")
    await api.work()
    skip = await _quiz(api, kind="skip")
    for x in skip["questions"]:
        await _remove(api, x["item_id"])
    assert (await api("GET", f"/quiz/open/{skip['quiz_id']}")).status_code == 404
    assert (await _save(api, skip)).status_code == 409
    again = await _quiz(api, kind="skip")                                    # the try wasn't used
    assert again["quiz_id"] != skip["quiz_id"] and len(again["questions"]) == 4
    assert not {x["item_id"] for x in again["questions"]} & {x["item_id"] for x in skip["questions"]}


@pytest.mark.asyncio
async def test_a_retake_has_the_questions_as_they_are_now(api):  # noqa: F811
    await api.ready()
    await finish_step("A101", ME, "unit:u1", "flashcards")
    quiz = await _quiz(api)
    saved = (await _save(api, quiz)).json()
    await _remove(api, quiz["questions"][0]["item_id"])
    await _edit(api, quiz["questions"][1]["item_id"], question="Fixed?", options=["a", "b"], correct_index=0)
    retake = (await api("POST", f"/quiz/saved/{saved['id']}/retake")).json()
    assert len(retake["questions"]) == 8 and retake["questions"][0]["question"] == "Fixed?"
    assert (await api("GET", f"/quiz/saved/{saved['id']}/result")).json()["questions"] == saved["questions"]


@pytest.mark.asyncio
async def test_removed_items_are_not_made_again(api):  # noqa: F811
    await api.ready()
    content = await api.content()
    card, question = content["cards"][0], content["questions"][0]
    await _remove(api, card["id"])
    await _remove(api, question["id"])
    api.model.prompts.clear()
    api.model.change = lambda i: {**i, "question": card["question"]} if "answer" in i and api.model.n % 3 == 0 else i
    await api("POST", f"{UNIT}/content", "prof")
    await api.work()
    assert card["question"] not in [c["question"] for c in (await api.content())["cards"]]
    for_cards = [p for p in api.model.prompts if "flashcards on" in p]
    assert all(card["question"] in p and question["question"] not in p for p in for_cards)
    assert json.dumps(await api.content()).count("removed") == 0
