"""XP and streaks for the steps of the roadmap (#210)."""
import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app import rewards
from app.courses import run_transaction
from app.rewards import DAILY_CAP, STEP_XP, award, award_step, today_utc
from app.roadmap import finish_step
from app.unit_content import ROUND_CARDS
from tests.test_unit_practice import ME, UNIT, api  # noqa: F401  (fixture)

FIRST, NEW = ROUND_CARDS
STUDENT = {"email": ME, "role": "student"}


async def _steps_paid(api):  # noqa: F811
    rows = await api.db.query("SELECT source_id, points FROM reward_event WHERE kind = 'step_finished'")
    return {r["source_id"].split("|")[1]: r["points"] for r in rows}


async def _shown(api):  # noqa: F811
    return (await api("GET", "/courses/A101/roadmap")).json()["rewards"]


async def _publish(api):  # noqa: F811
    await api("POST", "/courses/A101/modules/1/publish", "prof")
    await api.work()


async def _take(api, quiz, right):  # noqa: F811
    return (await api("POST", "/quiz/save", json={
        "course_code": "A101", "topic": "x", "quiz_id": quiz["quiz_id"],
        "questions": [{"user_answer_index": 1 if i < right else 0} for i in range(len(quiz["questions"]))]})).json()


@pytest.mark.asyncio
async def test_each_step_pays_once_on_top_of_its_cards_and_answers(api):  # noqa: F811
    await _publish(api)
    assert await _shown(api) == {"xp_total": 0, "streak_days": 0, "active_today": False}
    read = (await api("POST", f"{UNIT}/read")).json()
    assert read["step_reward"]["xp_awarded"] == STEP_XP["read"] and read["step_reward"]["step"] == "read"
    assert read["rewards"] == {"xp_total": 10, "streak_days": 1, "active_today": True}
    assert (await api("POST", f"{UNIT}/read")).json()["step_reward"] is None

    await api.rate(*[True] * FIRST)
    await api("POST", f"{UNIT}/flashcards/next", json={"after": 0, "redo": False})
    state = await api.rate(*[True] * (NEW - 1))
    assert state["step_reward"] is None and state["rewards"]["xp_awarded"] == 1
    state = await api.rate(True)
    assert state["step_reward"]["xp_awarded"] == STEP_XP["flashcards"]
    assert state["rewards"]["xp_awarded"] == STEP_XP["flashcards"] + 1       # with the card itself
    assert (await _shown(api))["xp_total"] == 10 + 5 + FIRST + NEW
    # Opening it again, or going over cards again, pays nothing for the step.
    assert (await api("GET", f"{UNIT}/flashcards")).json()["step_reward"] is None

    quiz = (await api("POST", f"{UNIT}/quiz")).json()
    before = (await _shown(api))["xp_total"]
    saved = await _take(api, quiz, 2)
    answers = 5 * sum(q["bloom_level"] for q in quiz["questions"][:2])
    assert saved["step_reward"]["xp_awarded"] == STEP_XP["quiz"]
    assert saved["rewards"]["xp_awarded"] == STEP_XP["quiz"] + answers
    assert (await _shown(api))["xp_total"] == before + STEP_XP["quiz"] + answers
    # The same request again, and the quiz again.
    again = await _take(api, quiz, 2)
    assert again["rewards"] is None and again["step_reward"] is None
    retake = await _take(api, (await api("POST", f"{UNIT}/quiz")).json(), 2)
    assert retake["step_reward"] is None and retake["rewards"]["xp_awarded"] == 0
    assert await _steps_paid(api) == {"read": 10, "flashcards": 5, "quiz": 5}


@pytest.mark.asyncio
async def test_requests_at_the_same_time_pay_once(api):  # noqa: F811
    await _publish(api)
    got = await asyncio.gather(*(api("POST", f"{UNIT}/read") for _ in range(6)))
    assert {r.status_code for r in got} == {200}
    assert sum(1 for r in got if r.json()["step_reward"]) == 1
    assert (await _shown(api))["xp_total"] == STEP_XP["read"]


@pytest.mark.asyncio
async def test_a_conflict_found_when_committing_is_tried_again():
    failed = "The query was not executed due to a failed transaction"
    conflict = "Cannot COMMIT: Transaction conflict: Write conflict, retry the transaction. This transaction can be retried"
    replies = [{"result": [{"status": "ERR", "result": failed}, {"status": "ERR", "result": conflict}]},
               {"result": [{"status": "OK", "result": None}]}]
    db = AsyncMock()
    db.query_raw.side_effect = replies
    assert await run_transaction(db, "BEGIN; COMMIT;", {}) == [{"status": "OK", "result": None}]


@pytest.mark.asyncio
async def test_a_request_that_was_cut_short_is_made_up_for(api, monkeypatch):  # noqa: F811
    await _publish(api)
    await award_step(ME, "A101", "read", "unit:u1")                          # paid, but not stored as done
    assert (await api("POST", f"{UNIT}/read")).json()["step_reward"] is None
    assert (await api.steps())["read"] == "done" and (await _shown(api))["xp_total"] == 10


@pytest.mark.asyncio
async def test_a_skipped_unit_earns_the_quiz_and_nothing_for_work_not_done(api):  # noqa: F811
    await _publish(api)
    saved = await _take(api, (await api("POST", f"{UNIT}/skip")).json(), 5)
    assert saved["skip"]["passed"] and saved["step_reward"]["step"] == "quiz"
    assert await _steps_paid(api) == {"quiz": 5}
    # Reading it after all is work, and pays. Its own quiz was paid for.
    assert (await api("POST", f"{UNIT}/read")).json()["step_reward"]["xp_awarded"] == 10
    await _take(api, (await api("POST", f"{UNIT}/quiz")).json(), 1)
    assert await _steps_paid(api) == {"quiz": 5, "read": 10}


@pytest.mark.asyncio
async def test_failing_to_skip_earns_no_step(api):  # noqa: F811
    await _publish(api)
    saved = await _take(api, (await api("POST", f"{UNIT}/skip")).json(), 1)
    assert saved["step_reward"] is None and await _steps_paid(api) == {}
    assert (await _shown(api))["active_today"]                               # it was studying all the same


@pytest.mark.asyncio
async def test_steps_stay_inside_the_daily_limit(api):  # noqa: F811
    await _publish(api)
    await award(STUDENT, "A101", "quiz_correct", DAILY_CAP - 4, "quiz_question", "q")
    got = (await api("POST", f"{UNIT}/read")).json()["step_reward"]
    assert got["xp_awarded"] == 4 and got["capped"]
    got = await finish_step("A101", ME, "unit:u1", "flashcards")
    assert got["xp_awarded"] == 0 and got["capped"] and (await _shown(api))["xp_total"] == DAILY_CAP
    assert (await api.steps())["quiz"] == "open"                             # a limit never holds up the path


@pytest.mark.asyncio
async def test_reading_keeps_the_streak(api, monkeypatch):  # noqa: F811
    await _publish(api)
    day = today_utc()
    monkeypatch.setattr(rewards, "today_utc", lambda: day - timedelta(days=1))
    await award_step(ME, "A101", "module_test", "module_test:m1")            # what the next batch will call
    monkeypatch.setattr(rewards, "today_utc", lambda: day)
    assert (await _shown(api))["streak_days"] == 1 and not (await _shown(api))["active_today"]
    assert (await api("POST", f"{UNIT}/read")).json()["step_reward"]["streak_days"] == 2
    assert await _shown(api) == {"xp_total": 30, "streak_days": 2, "active_today": True}
