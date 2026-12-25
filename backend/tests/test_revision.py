"""The revision page (#219): what is on it, its lock, and practising it again."""
# ruff: noqa: F811
import asyncio
import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from app import revision_practice
from app.courses import delete_course, set_enrollments
from app.marking import mark_script
from app.pace import answer_times, labels
from app.provider_router import router as provider
from app.revision import course_entries, lock_reason
from app.roadmap import finish_step, units_with_states
from tests.test_marking import marking  # noqa: F401
from tests.test_module_test import KEY, MODEL, PAPER, paper  # noqa: F401
from tests.test_script import ME, OTHER, TEST, finish, taking  # noqa: F401
from tests.test_unit_practice import UNIT, api  # noqa: F401

REVISION = "/courses/A101/modules/1/revision"
PRACTICE = f"{REVISION}/practice"
OUTSIDER = "outsider@test.com"


@pytest_asyncio.fixture
async def revising(marking, monkeypatch):
    """The course of `marking` with cards and a quiz in its units as well."""
    marker = provider.chat
    monkeypatch.setattr(provider, "chat", AsyncMock(side_effect=marking.model.chat))
    await marking.ready()
    monkeypatch.setattr(provider, "chat", marker)

    async def hand_in(right=6, who=ME, **kw):
        script = await marking.hand_in(right=right, who=who, **kw)
        await mark_script(script, "run")
        return script

    async def quiz(*answers, who=ME, unit=UNIT):
        """A saved quiz of the unit; the right option is always 1, a blank is -1. Returns its questions."""
        got = (await marking("POST", f"{unit}/quiz", who)).json()
        body = {"course_code": "A101", "topic": got["topic"], "quiz_id": got["quiz_id"], "questions": [
            {"user_answer_index": answers[i] if i < len(answers) else 1, "latency_ms": 5000} for i in range(len(got["questions"]))]}
        res = await marking("POST", "/quiz/save", who, json=body)
        assert res.status_code == 200, res.text
        return got["questions"]

    async def items(who=ME):
        res = await marking("GET", REVISION, who)
        assert res.status_code == 200, res.text
        return res.json()["items"]

    async def start(*keys, who=ME):
        res = await marking("POST", PRACTICE, who, json={"keys": list(keys)} if keys else {})
        assert res.status_code == 200, res.text
        return res.json()["round"]

    async def answer(round_, position=0, who=ME, **kw):
        item = round_["items"][position]
        return await marking("POST", f"{PRACTICE}/answer", who, json={
            "round": round_["round"], "position": item["position"], "version": item["version"], "latency_ms": 4000, **kw})

    async def say(round_, position=0, who=ME, **kw):
        return await marking("POST", f"{PRACTICE}/rate", who, json={"round": round_["round"], "position": position, **kw})
    marking.finish_test, marking.quiz, marking.revision, marking.start, marking.answer, marking.say = hand_in, quiz, items, start, answer, say
    yield marking


# ── The lock ──

@pytest.mark.asyncio
async def test_every_route_is_locked_until_the_test_is_handed_in(revising):
    routes = [("GET", "", None), ("GET", "/practice", None), ("POST", "/practice", {}),
              ("POST", "/practice/answer", {"round": 1, "position": 0, "version": "x", "choice": 0}),
              ("POST", "/practice/rate", {"round": 1, "position": 0, "known": True}), ("GET", "/notes", None), ("POST", "/notes", None)]

    async def all_say(status, who=ME, why=""):
        for method, path, body in routes:
            res = await revising(method, REVISION + path, who, json=body)
            assert res.status_code == status and why in str(res.json()["detail"]), (method, path, res.text)

    await all_say(403, OTHER, "Finish “u1” and “u2”, then take the module test")
    await all_say(403, ME, "Take the module test")
    await revising("POST", f"{TEST}/start")
    await all_say(403, ME, "Hand in the module test")
    for who in (OUTSIDER, "prof", "stranger"):
        await all_say(403, who)
    script = await revising.finish_test()
    for method, path, body in routes[:3] + routes[5:]:
        assert (await revising(method, REVISION + path, json=body)).status_code in (200, 202, 409), path
    # Units that come later don't lock it again.
    await revising.db.query("CREATE unit:u3 CONTENT $u", {"u": {
        "course_code": "A101", "module_no": 1, "position": 3, "title": "u3", "topics": ["New"], "status": "published", "pages": []}})
    assert (await revising("GET", REVISION)).status_code == 200 and script
    assert (await revising("GET", "/courses/A101/modules/7/revision")).status_code == 404
    # Someone who has left the course has left this too.
    await set_enrollments(ME, [], assigned_by="boss@test.com")
    await all_say(403)


@pytest.mark.asyncio
async def test_a_module_without_a_test_says_so(paper):
    await finish("unit:u1", "unit:u2")
    module = (await paper("GET", "/students/me/revision")).json()["subjects"][0]["modules"][0]
    assert module["test"] == "making" and "hasn’t published" in module["locked"]
    res = await paper("GET", REVISION)
    assert res.status_code == 403 and "hasn’t published" in res.json()["detail"]


def test_what_is_left_to_do_is_named():
    test = {"submitted_at": None, "state": "locked", "units_left": [{"id": "1", "title": "Diodes"}]}
    assert lock_reason(test) == "Finish “Diodes”, then take the module test."
    assert "5 more units" in lock_reason({**test, "units_left": [{"title": str(i)} for i in range(5)]})
    assert lock_reason({**test, "submitted_at": "now"}) is None


# ── What is on it ──

@pytest.mark.asyncio
async def test_the_list_is_what_the_student_got_wrong(revising):
    await revising.rate(False, True, True)
    questions = await revising.quiz(0, 1, -1)
    await revising.finish_test(right=5)
    cards = (await revising.content())["cards"]
    items = await revising.revision()
    wrong_test = next(q for q in revising.items if q["id"] == revising.by["mcq"][5])
    assert {i["question"] for i in items} == {cards[0]["question"], questions[0]["question"], wrong_test["question"]}  # not the blank
    by = {i["question"]: i for i in items}
    assert all(i["why"] == "wrong" and not i["corrected"] and i["answer"] is None and i["source"]["page"] == 1 for i in items)
    assert by[cards[0]["question"]]["missed"] == [{"where": "flashcards", "times": 1}]
    quiz = by[questions[0]["question"]]
    assert (quiz["said"], quiz["kind"], quiz["missed"]) == ("w", "mcq", [{"where": "quiz", "times": 1}])
    # The page doesn't know the answers, so nothing in it gives them away.
    text = (await revising("GET", REVISION)).text
    assert cards[0]["answer"] not in text and KEY not in text and "SECRET" not in text and "correct_index" not in text
    # Another student has a list of their own.
    await finish("unit:u1", "unit:u2", who=OTHER)
    await revising.finish_test(who=OTHER)
    assert await revising.revision(OTHER) == []
    overview = (await revising("GET", "/students/me/revision")).json()["subjects"]
    assert [(s["course_code"], m["to_correct"], m["corrected"], m["locked"]) for s in overview for m in s["modules"]] == [("A101", 3, 0, None)]
    assert "“u" not in str(overview) and cards[0]["question"] not in str(overview)


@pytest.mark.asyncio
async def test_the_same_question_is_there_once(revising):
    """Missed in the cards of its unit, again as an old mistake in the next one, and twice in the quiz."""
    await revising.rate(False)
    run = (await revising.db.query("SELECT * FROM unit_cards"))[0]
    old = {**run["cards"][0], "unit_id": "unit:u1", "unit_title": "u1", "original": run["cards"][0]["question"], "question": "In other words?"}
    await revising.db.query("CREATE unit_cards CONTENT $r", {"r": {
        "user_id": ME, "course_code": "A101", "unit_id": "unit:u2", "cards": [old], "laps": [
            {"round": 1, "redo": False, "cards": [0], "ratings": [{"known": False, "latency_ms": 900, "at": run["laps"][0]["ratings"][0]["at"]}]}], "rev": 1}})
    questions = await revising.quiz(0)
    # A quiz question in the very words of the card.
    await revising.db.query("UPDATE quiz SET questions[0].question = $q, questions[0].item_id = 'unit_item:elsewhere'", {"q": run["cards"][0]["question"]})
    await revising.quiz(0)
    await revising.finish_test()
    items = await revising.revision()
    card = next(i for i in items if i["question"] == run["cards"][0]["question"])
    assert card["missed"] == [{"where": "flashcards", "times": 2}, {"where": "quiz", "times": 1}] and card["kind"] == "mcq"
    assert next(i for i in items if i["question"] == questions[0]["question"])["missed"] == [{"where": "quiz", "times": 1}]
    assert len(items) == 2 == len({i["key"] for i in items})


@pytest.mark.asyncio
async def test_what_faculty_change_shows_at_once(revising):
    await revising.rate(False, False)
    questions = await revising.quiz(0, 0, 0)
    await revising.finish_test(right=4)
    assert len(await revising.revision()) == 2 + 3 + 2
    content = await revising.content()
    await revising("DELETE", f"{UNIT}/items/{content['cards'][0]['id']}", "prof")
    by_question = {q["question"]: q["id"] for q in content["questions"]}
    # The student said "w" and it is right after all; the second one gets better words.
    await revising("PUT", f"{UNIT}/items/{by_question[questions[0]['question']]}", "prof", json={
        "question": questions[0]["question"], "options": ["w", "x", "y", "z"], "correct_index": 0})
    await revising("PUT", f"{UNIT}/items/{by_question[questions[1]['question']]}", "prof", json={
        "question": "Better words?", "options": ["w", "x", "y", "z"], "correct_index": 1})
    # In the test: another key that makes the answer right, and a cancelled question.
    a, b = (next(q for q in revising.items if q["id"] == revising.by["mcq"][i]) for i in (4, 5))
    await revising("POST", f"{PAPER}/questions/{a['id']}/key", "prof", json={"correct_index": (a["correct_index"] + 1) % 4})
    await revising("POST", f"{PAPER}/questions/{b['id']}/cancel", "prof")
    shown = {i["question"] for i in await revising.revision()}
    assert shown == {content["cards"][1]["question"], "Better words?", questions[2]["question"]}


@pytest.mark.asyncio
async def test_marks_decide_about_written_answers(revising):
    short, long = revising.by["short_answer"][0], revising.by["long_answer"][0]
    script = await revising.hand_in({short: "I don't know", long: "SECRET POINT half of it"})
    # Not marked yet is not wrong. The other short one was left blank.
    assert [i["kind"] for i in await revising.revision()] == ["written"]
    assert (await revising("GET", REVISION)).json()["unmarked"] == 2
    revising.marker.reply = lambda answer, n: json.dumps({"points": [
        {"n": i + 1, "verdict": "yes" if "half" in answer and i < 2 else "no", "evidence": "SECRET POINT half of it"} for i in range(n)]})
    await mark_script(script, "run")
    items = {i["question"]: i for i in await revising.revision()}
    words = {q["id"]: q["question"] for q in revising.items}
    assert items[words[long]]["why"] == "partly" and items[words[long]]["marks"] == {"got": 4, "of": 8}
    assert items[words[short]]["why"] == "wrong" and items[words[short]]["said"] == "I don't know"
    # A recheck gives full marks: no mistake any more.
    await revising.db.query("UPDATE test_mark SET marks = 8 WHERE question_id = $q", {"q": long})
    assert words[long] not in {i["question"] for i in await revising.revision()}


@pytest.mark.asyncio
async def test_slow_is_what_the_shared_rule_says(revising):
    """The report card and this page call the same answers slow."""
    await revising.rate(*[True] * 8)
    # Of one difficulty, so that there are enough to compare with.
    await revising.db.query("UPDATE question_log SET bloom_level = 1 WHERE source = 'flashcard'")
    await revising.finish_test()
    row = (await revising.db.query("SELECT id, laps FROM unit_cards"))[0]
    assert await revising.revision() == []
    slow = revising.by["mcq"][2]
    key = await revising.db.query("SELECT record::id(id) AS key, evidence, source, item_id FROM question_log WHERE student_id = $u", {"u": ME})
    test_row = next(r for r in key if r["item_id"].endswith(f":{slow}"))
    card_row = next(r for r in key if r["source"] == "flashcard" and r["evidence"]["card_index"] == row["laps"][0]["cards"][1])
    for r in (test_row, card_row):
        field = "latency_ms" if r is test_row else "client_latency_ms"
        await revising.db.query(f"UPDATE type::record('question_log', $k) SET evidence.{field} = 90000", {"k": r["key"]})
    items = await revising.revision()
    assert len(items) == 2 and all(i["why"] == "slow" and i["missed"] == [] and not i["corrected"] for i in items)
    assert set(labels(await answer_times(ME, "A101")).items()) >= {(test_row["key"], "slow"), (card_row["key"], "slow")}
    report = (await revising("GET", f"{TEST}/report")).json()["items"]
    slow_there = {i["question"] for i in report if i["pace"] == "slow"}
    assert slow_there == {i["question"] for i in items if i["kind"] == "mcq"} and len(slow_there) == 1


@pytest.mark.asyncio
async def test_right_but_slow_again_is_not_corrected(revising):
    questions = await revising.quiz(0)
    await revising.finish_test()
    round_ = await revising.start()
    # Five usual answers to questions seen before, for the rule to compare with.
    for i in range(6):
        await revising.db.query("CREATE question_log CONTENT $r", {"r": {
            "student_id": ME, "course_code": "A101", "topic_id": "Rectifiers", "bloom_level": 1, "is_correct": True, "source": "quiz_retake",
            "item_id": f"x{i}", "evidence": {"latency_ms": 1000}}})
    item = (await revising.answer(round_, choice=1)).json()["round"]["items"][0]
    assert (item["result"], item["corrected"]) == ("right", False) and item["question"] == questions[0]["question"]
    assert not (await revising.revision())[0]["corrected"]


# ── Practising again ──

@pytest.mark.asyncio
async def test_answers_stay_on_the_server_until_they_are_given(revising):
    await revising.rate(False)
    long = revising.by["long_answer"][0]
    await revising.finish_test(right=5, written={long: "nothing"})
    revising.marker.reply = lambda answer, n: json.dumps({"points": [{"n": i + 1, "verdict": "no"} for i in range(n)]})
    card = (await revising.content())["cards"][0]
    round_ = await revising.start()
    secrets = (card["answer"] + '"', "SECRET", "correct_index", "Because.", '"source"', '"topic"')
    for text in (json.dumps(round_), (await revising("GET", PRACTICE)).text):
        assert not [s for s in secrets if s in text]
    kinds = [i["kind"] for i in round_["items"]]
    mcq = kinds.index("mcq")
    got = (await revising.answer(round_, mcq, choice=0)).json()["round"]
    assert got["items"][mcq]["correct_index"] in range(4) and "SECRET WHY" in got["items"][mcq]["answer"]
    assert not [s for i in got["items"] if i["position"] != mcq for s in secrets if s in json.dumps(i)]
    # A second try doesn't change the first.
    right = got["items"][mcq]["correct_index"]
    again = (await revising.answer(round_, mcq, choice=right)).json()["round"]
    assert again["items"][mcq]["choice"] == 0
    # What is asked for in the list keeps quiet as well.
    assert "SECRET" not in (await revising("GET", REVISION)).text


@pytest.mark.asyncio
async def test_a_right_answer_corrects_it_and_counts_once(revising):
    await revising.quiz(0)
    await revising.finish_test()
    [item] = await revising.revision()
    log = "SELECT source, is_correct, item_id, evidence FROM question_log WHERE student_id = $u AND evidence.revision = true"
    xp = "SELECT * FROM reward_event WHERE user_id = $u AND kind = 'quiz_correct'"
    before = len(await revising.db.query(xp, {"u": ME}))
    round_ = await revising.start(item["key"])
    # Twice at once: a double click, or two tabs.
    replies = await asyncio.gather(*(revising.answer(round_, choice=1) for _ in range(2)))
    assert all(r.status_code == 200 and r.json()["round"]["items"][0]["result"] == "right" for r in replies)
    assert (await revising("GET", PRACTICE)).json()["round"]["items"][0]["corrected"]
    rows = await revising.db.query(log, {"u": ME})
    assert [(r["source"], r["is_correct"], r["evidence"]["latency_ms"]) for r in rows] == [("quiz_retake", True, 4000)]
    assert len(await revising.db.query("SELECT * FROM revision_answer")) == 1
    [now] = await revising.revision()
    assert now["corrected"] and now["answer"] == "x" and now["missed"] == item["missed"]
    assert (await revising("GET", "/students/me/revision")).json()["subjects"][0]["modules"][0]["corrected"] == 1
    # XP once ever, however often it is practised.
    for _ in range(2):
        again = await revising.start(item["key"])
        assert again["round"] > round_["round"]
        await revising.answer(again, choice=1)
        round_ = again
    assert len(await revising.db.query(xp, {"u": ME})) == before + 1
    # Wrong again: it is open again.
    await revising.answer(await revising.start(item["key"]), choice=0)
    [now] = await revising.revision()
    assert not now["corrected"] and now["answer"] is None and {"where": "revision", "times": 1} in now["missed"]


@pytest.mark.asyncio
async def test_an_answer_cut_off_halfway_is_counted_when_it_is_sent_again(revising, monkeypatch):
    await revising.quiz(0)
    await revising.finish_test()
    round_ = await revising.start()

    async def counted():
        logs = await revising.db.query("SELECT * FROM question_log WHERE student_id = $u AND evidence.revision = true", {"u": ME})
        events = await revising.db.query("SELECT * FROM learning_event WHERE student_id = $u AND event_type = 'revision_answered'", {"u": ME})
        return len(logs), len(events)
    real = revision_practice.award
    monkeypatch.setattr(revision_practice, "award", AsyncMock(side_effect=RuntimeError("cut off")))
    assert (await revising.answer(round_, choice=1)).status_code == 500
    assert await counted() == (1, 0)
    monkeypatch.setattr(revision_practice, "award", real)
    assert (await revising.answer(round_, choice=1)).json()["rewards"]["xp_awarded"] > 0
    assert (await revising.answer(round_, choice=1)).json()["rewards"] is None
    assert await counted() == (1, 1)


@pytest.mark.asyncio
async def test_cards_and_written_questions_are_judged_by_the_student(revising):
    await revising.rate(False)
    script = await revising.hand_in({revising.by["long_answer"][0]: "nothing", **{q: "SECRET POINT" for q in revising.by["short_answer"]}})
    revising.marker.reply = lambda answer, n: json.dumps({"points": [
        {"n": i + 1, "verdict": "no" if answer == "nothing" else "yes", "evidence": answer} for i in range(n)]})
    await mark_script(script, "run")
    round_ = await revising.start()
    kinds = [i["kind"] for i in round_["items"]]
    assert sorted(kinds) == ["card", "written"]
    card, written = kinds.index("card"), kinds.index("written")
    assert (await revising.say(round_, card, known=True)).status_code == 409             # not before it was answered
    got = (await revising.answer(round_, card, text="my try")).json()["round"]["items"][card]
    assert got["answer"].startswith("Answer") and got["state"] == "answered" and got["result"] is None
    assert (await revising.say(round_, card, known=True)).json()["rewards"]["xp_awarded"] >= 0
    got = (await revising.answer(round_, written, text="carriers <b>move</b>")).json()["round"]["items"][written]
    assert got["answer"].startswith(MODEL) and len(got["points"]) == 4 and got["text"] == "carriers <b>move</b>"
    assert (await revising.say(round_, written, points=[True])).status_code == 409
    done = (await revising.say(round_, written, points=[True, True, True, False])).json()
    assert done["round"]["items"][written]["result"] == "partly" and done["round"]["left"] == 0
    rows = await revising.db.query("SELECT source, is_correct FROM question_log WHERE student_id = $u AND evidence.revision = true", {"u": ME})
    # Self-rated evidence, never a graded answer. Six of eight marks is right, as in the test.
    assert {(r["source"], r["is_correct"]) for r in rows} == {("flashcard", True), ("self_check", True)}
    items = {i["kind"]: i for i in await revising.revision()}
    assert items["card"]["corrected"] and not items["written"]["corrected"]              # partly isn't corrected yet


@pytest.mark.asyncio
async def test_a_round_survives_and_follows_changes(revising):
    questions = await revising.quiz(0, 0, 0)
    await revising.finish_test()
    first, second = await asyncio.gather(revising.start(), revising.start())
    assert first == second and first["round"] == 1 and first["left"] == 3
    await revising.answer(first, choice=1)
    assert (await revising("GET", PRACTICE)).json()["round"]["left"] == 2
    assert (await revising("GET", REVISION)).json()["round"] == {"left": 2, "total": 3}
    content = {q["question"]: q["id"] for q in (await revising.content())["questions"]}
    changed, gone = first["items"][1], first["items"][2]
    await revising("PUT", f"{UNIT}/items/{content[changed['question']]}", "prof", json={
        "question": changed["question"], "options": ["p", "q"], "correct_index": 0})
    await revising("DELETE", f"{UNIT}/items/{content[gone['question']]}", "prof")
    res = await revising.answer(first, 1, choice=1)
    assert res.status_code == 409 and "corrected this question" in res.json()["detail"]
    now = (await revising("GET", PRACTICE)).json()["round"]
    assert [i["position"] for i in now["items"]] == [0, 1] and now["items"][1]["options"] == ["p", "q"]
    assert (await revising.answer(first, 2, choice=1)).status_code == 200                 # nothing happens
    assert (await revising.answer(now, 1, choice=0)).json()["round"]["left"] == 0
    assert (await revising.answer({**now, "round": 9}, 0, choice=0)).status_code == 409
    assert (await revising("POST", PRACTICE, json={"keys": ["nope"]})).status_code == 409
    assert len(questions) == 9


@pytest.mark.asyncio
async def test_it_goes_with_the_course_and_the_student(revising):
    await revising.quiz(0)
    await revising.finish_test()
    await revising.answer(await revising.start(), choice=1)
    await revising("POST", f"{REVISION}/notes")
    tables = ("revision_run", "revision_answer", "revision_notes")

    async def left():
        return [len(await revising.db.query(f"SELECT * FROM {t}") or []) for t in tables]
    assert await left() == [1, 1, 1]
    me = next(u for u in (await revising("GET", "/admin/users", "admin")).json() if u["email"] == ME)
    assert (await revising("DELETE", f"/admin/users/{me['id']}", "admin")).status_code == 200
    assert await left() == [0, 0, 0]
    await revising.db.query("CREATE revision_notes SET user_id = 'x', course_code = 'A101', module_no = 1, status = 'failed', run = 'r', queued_at = time::now()")
    assert await left() == [0, 0, 1]
    await delete_course("A101")
    assert await left() == [0, 0, 0]


@pytest.mark.asyncio
async def test_removing_a_unit_does_not_hide_its_mistakes(revising):
    """Its topics are in another unit now."""
    await revising.quiz(0)
    await revising.finish_test()
    await revising.db.query("DELETE unit:u1; UPDATE unit:u2 SET topics = ['BJT', 'Junctions', 'Rectifiers']")
    assert len(await revising.revision()) == 1
    units = await units_with_states("A101", ME)
    assert (await course_entries(ME, "A101", units, {})) == {}
    await finish_step("A101", ME, "unit:u2", "read")
