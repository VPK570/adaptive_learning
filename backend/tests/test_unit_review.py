"""Old mistakes in new rounds (#208), the scoreboard (#204), coming back to results (#205), skipping a unit (#207)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.knowledge_state import KnowledgeStateManager
from app.old_mistakes import MAX_OLD_CARDS, pick
from app.roadmap import finish_step, skip_needs
from app.unit_cards import _mix
from app.unit_content import ROUND_CARDS
from tests.test_unit_practice import ME, OTHER, UNIT, api  # noqa: F401  (fixture)

UNIT2 = "/courses/A101/units/unit:u2"
FIRST, NEW = ROUND_CARDS
NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)


async def _cards(api, url=UNIT):  # noqa: F811
    return (await api("GET", f"{url}/flashcards")).json()


async def _rate(api, *known, url=UNIT):  # noqa: F811
    state = await _cards(api, url)
    for k in known:
        res = await api("POST", f"{url}/flashcards/rate", json={
            "lap": state["lap"], "position": len(state["results"]), "known": k, "latency_ms": 1000})
        state = res.json()
    return state


async def _next(api, after, redo=False, url=UNIT):  # noqa: F811
    return (await api("POST", f"{url}/flashcards/next", json={"after": after, "redo": redo})).json()


async def _finish_u1(api, wrong=0):  # noqa: F811
    """Both rounds of the first unit with its first `wrong` cards wrong in both, and the quiz as done."""
    await _rate(api, *[False] * wrong, *[True] * (FIRST - wrong))
    await _next(api, 0)
    state = await _rate(api, *[False] * wrong, *[True] * NEW)
    await finish_step("A101", ME, "unit:u1", "quiz")
    await finish_step("A101", ME, "unit:u2", "read")
    return state


async def _due(api, days):  # noqa: F811
    await api.db.query("UPDATE knowledge_state SET next_review_at = $at", {
        "at": datetime.now(timezone.utc) + timedelta(days=days)})


# ── Old mistakes ─────────────────────────────────────────────────────────────

def _pick(histories, due=None):
    cards = [{"item_id": i, "topic": i, "bloom_level": 1} for i in histories]
    due_at = {(i, 1): NOW + timedelta(days=d) for i, d in (due or {}).items()}
    return [c["item_id"] for c in pick(cards, histories, due_at, NOW)]


def test_due_cards_come_first_and_corrected_ones_less_often():
    assert _pick({}) == [] and _pick({"a": [True, True]}) == []
    wrong = [False]
    assert _pick(dict.fromkeys("abcde", wrong)) == ["a", "b", "c"] and MAX_OLD_CARDS == 3
    assert _pick(dict.fromkeys("abcd", wrong), {"a": 5, "b": 2, "c": -1, "d": -3}) == ["d", "c", "b"]
    # Corrected: after the wrong ones when due, not at all before that.
    mixed = {"a": [False, True, True], "b": [False, True], "c": [True, False], "d": [False, True, False]}
    assert _pick(mixed, dict.fromkeys("abcd", -1)) == ["c", "d", "b"]
    assert _pick(mixed, dict.fromkeys("abcd", 3)) == ["c", "d"]


def test_old_cards_are_spread_over_the_round():
    assert _mix(8, 3) == [0, 1, 8, 2, 3, 9, 4, 5, 10, 6, 7]
    assert _mix(8, 0) == list(range(8)) and sorted(_mix(1, 3)) == [0, 1, 2, 3]


@pytest.mark.asyncio
async def test_old_mistakes_are_mixed_into_the_next_unit(api):  # noqa: F811
    await api.ready()
    first = await _cards(api)
    assert not any(c["from_unit"] for c in first["cards"])            # nothing to bring back yet
    await _finish_u1(api, wrong=5)
    before = await api.db.query("SELECT VALUE topic_id FROM knowledge_state")
    state = await _cards(api, UNIT2)
    old = [i for i, c in enumerate(state["cards"]) if c["from_unit"]]
    assert len(old) == MAX_OLD_CARDS and len(state["cards"]) == FIRST + MAX_OLD_CARDS
    wrong = [c["question"] for c in first["cards"][:5]]
    assert all(state["cards"][i]["from_unit"] == "u1" and state["cards"][i]["question"] in wrong for i in old)
    assert old[0] > 0 and old[-1] < len(state["cards"]) - 1

    # They count for their own topic and unit, and go on into round 2 like any wrong card.
    state = await _rate(api, *[i not in old for i in range(len(state["cards"]))], url=UNIT2)
    assert before == ["Rectifiers"] and state["round_2"] == {"wrong": len(old), "new": NEW}
    rows = await api.db.query("SELECT topic_id AS topic, is_correct AS ok, timestamp FROM question_log WHERE student_id = $me "
                              "ORDER BY timestamp DESC LIMIT $n", {"me": ME, "n": len(state["cards"])})
    assert [r["topic"] for r in rows if not r["ok"]] == ["Rectifiers"] * 3
    assert {r["topic"] for r in rows if r["ok"]} == {"BJT"}
    events = await api.db.query("SELECT VALUE payload.unit_id FROM learning_event WHERE event_type = 'flashcard_reviewed' "
                                "AND payload.known = false AND payload.set_id = (SELECT VALUE <string> id FROM unit_cards "
                                "WHERE unit_id = 'unit:u2')[0]")
    assert events == ["unit:u1"] * 3
    stored = (await api.db.query("SELECT cards FROM unit_cards WHERE unit_id = 'unit:u2'"))[0]["cards"]
    ids = {i["id"] for i in (await api.content())["cards"]}
    assert {c["item_id"] for c in stored if c.get("unit_id")} <= ids

    state = await _next(api, 0, url=UNIT2)
    assert [c["from_unit"] for c in state["cards"]] == ["u1"] * 3 + [None] * NEW
    board = (await _rate(api, True, *[False] * 2, *[True] * NEW, url=UNIT2))["scoreboard"]
    assert [c["result"] for c in board["cards"] if c["from_unit"]] == ["corrected", "wrong", "wrong"]


@pytest.mark.asyncio
async def test_corrected_old_cards_wait_until_they_are_due(api):  # noqa: F811
    await api.ready()
    await _finish_u1(api, wrong=2)
    await _next(api, 1, redo=True)
    await _rate(api, True, True)
    await _due(api, 3)
    assert not any(c["from_unit"] for c in (await _cards(api, UNIT2))["cards"])
    await api.db.query("DELETE unit_cards WHERE unit_id = 'unit:u2'")
    await _due(api, -1)
    assert sum(bool(c["from_unit"]) for c in (await _cards(api, UNIT2))["cards"]) == 2


@pytest.mark.asyncio
async def test_old_cards_follow_what_faculty_did_with_them(api):  # noqa: F811
    await api.ready()
    await _finish_u1(api, wrong=3)
    edited, deleted, remade = (await api.content())["cards"][:3]
    await api("PUT", f"{UNIT}/items/{edited['id']}", "prof", json={"question": "Better?", "answer": "Yes"})
    await api("DELETE", f"{UNIT}/items/{deleted['id']}", "prof")
    await api("POST", f"{UNIT}/items/{remade['id']}/remake", "prof")
    old = [c for c in (await _cards(api, UNIT2))["cards"] if c["from_unit"]]
    assert [(c["question"], c["answer"]) for c in old] == [("Better?", "Yes")]


@pytest.mark.asyncio
async def test_runs_from_before_old_cards_go_on(api):  # noqa: F811
    await api.ready()
    await _finish_u1(api, wrong=2)
    await _cards(api, UNIT2)
    # As they were stored then.
    await api.db.query("UPDATE unit_cards SET cards = cards[WHERE !unit_id], laps = [{ round: 1, redo: false, "
                       "cards: [0, 1, 2, 3, 4, 5, 6, 7], ratings: [] }] WHERE unit_id = 'unit:u2'")
    state = await _rate(api, *[True] * FIRST, url=UNIT2)
    assert state["round_2"] == {"wrong": 0, "new": NEW} and len(state["cards"]) == FIRST


# ── Scoreboard ───────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_scoreboard_matches_the_saved_ratings(api):  # noqa: F811
    await api.ready()
    state = await _rate(api, False)
    # Where it is in the notes gives the answer away: only for rated cards.
    assert state["cards"][0]["source"]["page"] == 1 and state["cards"][1]["source"] is None
    state = await _rate(api, False, False, *[True] * (FIRST - 3))
    assert state["scoreboard"] is None
    await _next(api, 0)
    state = await _rate(api, True, False, False, False, *[True] * (NEW - 1))
    assert state["finished"]
    board = state["scoreboard"]
    laps = (await api.db.query("SELECT laps FROM unit_cards"))[0]["laps"]
    assert sum(c["rounds"][0] is True for c in board["cards"]) == sum(r["known"] for r in laps[0]["ratings"]) == FIRST - 3
    assert sum(c["rounds"][1] is True for c in board["cards"]) == sum(r["known"] for r in laps[1]["ratings"]) == NEW
    results = [c["result"] for c in board["cards"]]
    assert results[:3] == ["corrected", "wrong", "wrong"] and results[FIRST] == "wrong"
    assert {r: results.count(r) for r in results} == {"corrected": 1, "wrong": 3, "right": FIRST + NEW - 4}
    assert board["cards"][FIRST]["rounds"] == [None, False] and board["cards"][-1]["source"]["quote"]
    assert board["ms"] == 1000 * (FIRST + 3 + NEW)

    # Reopened it is the same, also halfway through going over the wrong ones, which changes no result.
    assert (await _cards(api))["scoreboard"] == board
    await _next(api, 1, redo=True)
    again = (await _rate(api, True))["scoreboard"]
    assert [c["result"] for c in again["cards"]] == results
    assert [c["redone"] for c in again["cards"]] == [False, True] + [False] * (FIRST + NEW - 2)


# ── Coming back to quiz results ──────────────────────────────────────────────

async def _take(api, quiz, right, who=ME):  # noqa: F811
    """Hand in the quiz with the first `right` answers right."""
    body = {"course_code": "A101", "topic": "x", "quiz_id": quiz["quiz_id"],
            "questions": [{"user_answer_index": 1 if i < right else 0} for i in range(len(quiz["questions"]))]}
    res = await api("POST", "/quiz/save", who, json=body)
    assert res.status_code == 200, res.text
    return res.json()


@pytest.mark.asyncio
async def test_results_can_be_opened_again_by_their_owner(api):  # noqa: F811
    await api.ready()
    await finish_step("A101", ME, "unit:u1", "flashcards")
    quiz = (await api("POST", f"{UNIT}/quiz")).json()
    assert (await api("GET", f"/quiz/saved/{quiz['quiz_id']}/result")).status_code == 404    # not handed in
    saved = await _take(api, quiz, 2)
    again = (await api("GET", f"/quiz/saved/{saved['id']}/result")).json()
    assert {k: again[k] for k in ("score", "total", "questions", "skip")} == {
        "score": 2, "total": 9, "questions": saved["questions"], "skip": None}
    assert again["questions"][5]["source"]["page"] == 1 and again["topic"] == "u1"
    assert (await api("GET", f"/quiz/saved/{saved['id']}/result", OTHER)).status_code == 404


# ── Skipping ─────────────────────────────────────────────────────────────────

def test_sixty_percent_is_counted_not_rounded():
    for right, total, skips in ((59, 100, False), (60, 100, True), (3, 5, True), (2, 5, False), (5, 9, False),
                                (6, 9, True), (25, 42, False), (26, 42, True), (1, 1, True), (0, 1, False)):
        assert (right >= skip_needs(total)) is skips, (right, total)
    assert all((right >= skip_needs(total)) == (right * 100 >= 60 * total)
               for total in range(1, 200) for right in range(total + 1))


async def _unit(api, i=0):  # noqa: F811
    return (await api("GET", "/courses/A101/roadmap")).json()["modules"][0]["units"][i]


async def _publish(api):  # noqa: F811
    await api("POST", "/courses/A101/modules/1/publish", "prof")
    await api.work()


@pytest.mark.asyncio
async def test_passing_skips_the_unit(api):  # noqa: F811
    await _publish(api)
    assert (await _unit(api))["skip"] == "open" and (await _unit(api, 1))["skip"] is None
    assert (await api("POST", f"{UNIT2}/skip")).status_code == 403         # the unit before it isn't done
    quiz = (await api("POST", f"{UNIT}/skip")).json()
    assert quiz["skip"] and len(quiz["questions"]) == 5
    assert {q["bloom_level"] for q in quiz["questions"]} == {1, 3, 5}
    assert not any("correct_index" in q or "source" in q for q in quiz["questions"])
    assert (await _unit(api))["skip"] == "started"
    assert (await api("POST", f"{UNIT}/skip")).json()["quiz_id"] == quiz["quiz_id"]
    units = (await api("GET", "/courses/A101/units", "prof")).json()["modules"][0]["units"]
    assert units[0]["started"] == 0

    saved = await _take(api, quiz, 3)
    assert saved["skip"] == {"passed": True, "needed": 3}
    unit = await _unit(api)
    assert unit["skipped"] and unit["steps"] == {"read": "skipped", "flashcards": "skipped", "quiz": "done"}
    assert unit["skip"] is None and (await _unit(api, 1))["steps"]["read"] == "open"
    data = (await api("GET", "/courses/A101/roadmap")).json()
    assert data["modules"][0]["percent"] == 50
    assert (await api("GET", UNIT)).json()["read"] is False                 # it wasn't read
    assert (await api("POST", f"{UNIT}/skip")).status_code == 403

    # It can still be studied, and is then no longer only skipped.
    await api("POST", f"{UNIT}/read")
    assert (await _unit(api))["steps"] == {"read": "done", "flashcards": "skipped", "quiz": "done"}
    await finish_step("A101", ME, "unit:u1", "flashcards")
    assert not (await _unit(api))["skipped"]


@pytest.mark.asyncio
async def test_failing_changes_nothing_and_the_next_quiz_has_new_questions(api):  # noqa: F811
    await _publish(api)
    await api("POST", f"{UNIT}/read")
    before = await api.steps()
    skip = (await api("POST", f"{UNIT}/skip")).json()
    saved = await _take(api, skip, 2)
    assert saved["skip"] == {"passed": False, "needed": 3}
    unit = await _unit(api)
    assert unit["steps"] == before == {"read": "done", "flashcards": "open", "quiz": "locked"}
    assert not unit["skipped"] and unit["skip"] is None
    assert (await api("POST", f"{UNIT}/skip")).status_code == 403           # one try
    assert (await api("POST", f"{UNIT}/quiz")).status_code == 403
    # What went wrong is kept.
    kept = (await api.db.query("SELECT questions, unit_id, skip FROM quiz"))[0]
    assert (kept["unit_id"], kept["skip"]) == ("unit:u1", True)
    assert sum(not q["is_correct"] for q in kept["questions"]) == 3 and all(q["item_id"] for q in kept["questions"])

    # Doing the skip quiz once more is free practice: it neither skips nor finishes anything.
    retake = (await api("POST", f"/quiz/saved/{saved['id']}/retake")).json()
    assert (await _take(api, retake, 5))["skip"] is None
    assert await api.steps() == before

    await finish_step("A101", ME, "unit:u1", "flashcards")
    quiz = (await api("POST", f"{UNIT}/quiz")).json()
    asked = {q["question"] for q in skip["questions"]}
    assert len(quiz["questions"]) == 4 and not asked & {q["question"] for q in quiz["questions"]}
    assert not quiz["retake"] and {q["bloom_level"] for q in quiz["questions"]} == {1, 3, 5}
    await _take(api, quiz, 0)
    assert (await api.steps())["quiz"] == "done"
    # Nothing is new any more: all of them, as a retake.
    again = (await api("POST", f"{UNIT}/quiz")).json()
    assert len(again["questions"]) == 9 and again["retake"]


@pytest.mark.asyncio
async def test_units_with_few_questions_still_have_two_quizzes(api):  # noqa: F811
    await _publish(api)
    questions = (await api.content())["questions"]
    for q in questions[5:]:
        await api("DELETE", f"{UNIT}/items/{q['id']}", "prof")
    skip = (await api("POST", f"{UNIT}/skip")).json()
    assert len(skip["questions"]) == 5
    await _take(api, skip, 0)
    for step in ("read", "flashcards"):
        await finish_step("A101", ME, "unit:u1", step)
    quiz = (await api("POST", f"{UNIT}/quiz")).json()
    assert len(quiz["questions"]) == 5 and quiz["retake"]


@pytest.mark.asyncio
async def test_there_is_one_try_however_it_ends(api):  # noqa: F811
    await _publish(api)
    both = await asyncio.gather(*(api("POST", f"{UNIT}/skip") for _ in range(4)))
    assert len({r.json()["quiz_id"] for r in both}) == 1
    quiz = both[0].json()
    assert len(await api.db.query("SELECT id FROM quiz_draft")) == 1
    # Seeing some answers and throwing the quiz away doesn't give another one.
    await api("POST", "/quiz/answer", json={"quiz_id": quiz["quiz_id"], "q_index": 0, "answer_index": 0})
    assert (await api("DELETE", f"/quiz/open/{quiz['quiz_id']}")).status_code == 200
    assert (await _unit(api))["skip"] is None
    assert (await api("POST", f"{UNIT}/skip")).status_code == 403
    for step in ("read", "flashcards"):
        await finish_step("A101", ME, "unit:u1", step)
    own = (await api("POST", f"{UNIT}/quiz")).json()
    assert not {q["question"] for q in quiz["questions"]} & {q["question"] for q in own["questions"]}
    # Someone else's try is their own.
    assert (await api("POST", f"{UNIT}/skip", OTHER)).json()["skip"] is True


@pytest.mark.asyncio
async def test_a_skip_quiz_left_open_is_not_the_units_own(api):  # noqa: F811
    await _publish(api)
    skip = (await api("POST", f"{UNIT}/skip")).json()
    for step in ("read", "flashcards"):
        await finish_step("A101", ME, "unit:u1", step)
    own = (await api("POST", f"{UNIT}/quiz")).json()
    assert own["quiz_id"] != skip["quiz_id"] and not own["skip"]
    await _take(api, own, 0)
    await _take(api, skip, 5)
    assert not (await _unit(api))["skipped"]                                # it was studied
    assert await KnowledgeStateManager().get_topic_summary(ME, "A101", "Rectifiers")


@pytest.mark.asyncio
async def test_a_skipped_unit_that_is_merged_stays_skipped(api):  # noqa: F811
    await _publish(api)
    await _take(api, (await api("POST", f"{UNIT}/skip")).json(), 5)
    page = {"document": "Notes.pdf", "first": 1, "last": 5}
    res = await api("PUT", "/courses/A101/modules/1/units", "prof", json={"units": [
        {"id": "unit:u2", "title": "Both", "topics": ["Junctions", "Rectifiers", "BJT"], "pages": [page]}]})
    assert res.status_code == 200, res.text
    unit = await _unit(api)
    assert unit["skipped"] and unit["steps"] == {"read": "skipped", "flashcards": "skipped", "quiz": "done"}
