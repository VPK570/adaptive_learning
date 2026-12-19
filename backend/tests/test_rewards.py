"""Issue #99: XP, streaks, badges and leaderboards."""

import asyncio
from datetime import date, timedelta
from unittest.mock import patch

import pytest

from tests.test_learning_data import COURSE, STUDENT, _enroll, _questions, _start, api_client

STUDENT_USER = {"email": STUDENT, "role": "student"}
OTHER = "other99@test.com"


def _on(day: date):
    return patch("app.rewards.today_utc", return_value=day)


async def _reward_events(db):
    return await db.query("SELECT * FROM reward_event WHERE user_id = $u", {"u": STUDENT}) or []


# ── Pure helpers ──


def test_level_info_boundaries():
    from app.rewards import level_info

    assert level_info(0) == {"level": 1, "xp_into_level": 0, "xp_for_next_level": 50, "progress": 0.0}
    assert level_info(49)["level"] == 1
    assert level_info(50)["level"] == 2
    assert level_info(2050)["level"] == 11
    assert level_info(2550)["level"] == 12  # past the table: +500 per level
    assert level_info(-5)["level"] == 1


def test_current_streak_survives_one_day_then_resets():
    from app.rewards import current_streak

    today = date(2026, 12, 19)
    row = {"streak_days": 4, "last_active_date": "2026-12-18"}
    assert current_streak(row, today) == 4
    assert current_streak({**row, "last_active_date": "2026-12-17"}, today) == 0
    assert current_streak(None, today) == 0


def test_quiz_points_scale_with_bloom():
    from app.rewards import quiz_points

    assert quiz_points(3) == 15
    assert quiz_points(None) == 5
    assert quiz_points(9) == 5


# ── award() ──


@pytest.mark.asyncio
async def test_award_is_idempotent_per_source(surreal_db):
    from app.rewards import award

    first = await award(STUDENT_USER, COURSE, "quiz_correct", 10, "quiz_item", "abc")
    second = await award(STUDENT_USER, COURSE, "quiz_correct", 10, "quiz_item", "abc")
    assert first["xp_awarded"] == 10 and first["xp_total"] == 10
    assert second["xp_awarded"] == 0 and second["duplicate"] is True and second["xp_total"] == 10
    assert len(await _reward_events(surreal_db)) == 1

    awarded = await surreal_db.query("SELECT * FROM learning_event WHERE event_type = 'reward_awarded'")
    assert [e["metadata"]["points"] for e in awarded if e["metadata"].get("kind") == "quiz_correct"] == [10]


@pytest.mark.asyncio
async def test_non_students_earn_nothing(surreal_db):
    from app.rewards import award

    for role in ("faculty", "admin"):
        assert await award({"email": "f@test.com", "role": role}, COURSE, "quiz_correct", 10, "quiz_item", "x") is None
    assert await surreal_db.query("SELECT * FROM student_reward") == []
    assert await surreal_db.query("SELECT * FROM reward_event") == []


@pytest.mark.asyncio
async def test_daily_cap_clamps_and_bonuses_are_exempt(surreal_db):
    from app.rewards import DAILY_CAP, award

    with _on(date(2026, 12, 19)):
        a = await award(STUDENT_USER, COURSE, "quiz_correct", DAILY_CAP - 10, "quiz_item", "a")
        b = await award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_item", "b")
        c = await award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_item", "c")
        bonus = await award(STUDENT_USER, COURSE, "streak_bonus", 25, "streak", "manual", cap_exempt=True)
    assert a["xp_awarded"] == DAILY_CAP - 10
    assert b["xp_awarded"] == 10 and b["capped"] is True
    assert c["xp_awarded"] == 0 and c["capped"] is True
    assert bonus["xp_awarded"] == 25 and bonus["xp_total"] == DAILY_CAP + 25
    # A capped-out source isn't burned: it can still earn on a later day.
    assert "c" not in {e["source_id"] for e in await _reward_events(surreal_db)}

    with _on(date(2026, 12, 20)):
        again = await award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_item", "c")
    assert again["xp_awarded"] == 30


@pytest.mark.asyncio
async def test_chat_xp_capped_per_day(surreal_db):
    from app.rewards import CHAT_DAILY_CAP, CHAT_XP, award

    with _on(date(2026, 12, 19)):
        results = [await award(STUDENT_USER, COURSE, "chat_question", CHAT_XP, "chat_event", f"e{i}") for i in range(8)]
    assert sum(r["xp_awarded"] for r in results) == CHAT_DAILY_CAP
    with _on(date(2026, 12, 20)):
        nxt = await award(STUDENT_USER, COURSE, "chat_question", CHAT_XP, "chat_event", "next-day")
    assert nxt["xp_awarded"] == CHAT_XP


@pytest.mark.asyncio
async def test_concurrent_awards_never_exceed_cap(surreal_db):
    from app.rewards import DAILY_CAP, award

    with _on(date(2026, 12, 19)):
        results = await asyncio.gather(*[
            award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_item", f"q{i}") for i in range(12)
        ])
    assert all(r is not None for r in results)
    assert sum(r["xp_awarded"] for r in results) == DAILY_CAP
    rows = await surreal_db.query("SELECT * FROM student_reward")
    assert rows[0]["xp_total"] == DAILY_CAP
    assert sum(e["points"] for e in await _reward_events(surreal_db)) == DAILY_CAP


@pytest.mark.asyncio
async def test_concurrent_duplicates_award_once(surreal_db):
    from app.rewards import award

    results = await asyncio.gather(*[
        award(STUDENT_USER, COURSE, "quiz_correct", 10, "quiz_item", "same") for _ in range(6)
    ])
    assert sum(r["xp_awarded"] for r in results) == 10
    assert len(await _reward_events(surreal_db)) == 1


@pytest.mark.asyncio
async def test_streak_counts_consecutive_days_and_restarts(surreal_db):
    from app.rewards import STREAK_BONUSES, award, get_rollup

    start = date(2026, 12, 1)
    for i in range(3):
        with _on(start + timedelta(days=i)):
            r = await award(STUDENT_USER, COURSE, "flashcard_review", 1, "flashcard_card_day", f"c{i}")
            same_day = await award(STUDENT_USER, COURSE, "flashcard_review", 1, "flashcard_card_day", f"d{i}")
        assert same_day["streak_days"] == i + 1
    # Day 3 hits the first streak bonus, once.
    assert r["xp_awarded"] == 1 + STREAK_BONUSES[3]
    bonuses = [e for e in await _reward_events(surreal_db) if e["kind"] == "streak_bonus"]
    assert len(bonuses) == 1

    with _on(start + timedelta(days=5)):  # missed two days: restart at 1, no penalty
        r = await award(STUDENT_USER, COURSE, "flashcard_review", 1, "flashcard_card_day", "late")
        assert r["streak_days"] == 1
    row = await get_rollup(STUDENT, COURSE)
    assert row["best_streak"] == 3 and row["xp_total"] == 7 + STREAK_BONUSES[3]


@pytest.mark.asyncio
async def test_streak_badge_awarded_once(surreal_db):
    from app.rewards import award

    start = date(2026, 11, 1)
    for i in range(8):
        with _on(start + timedelta(days=i)):
            r = await award(STUDENT_USER, COURSE, "flashcard_review", 0)
            if i == 6:
                assert "streak_7" in [b["code"] for b in r["new_badges"]]
    badges = await surreal_db.query("SELECT * FROM user_badge WHERE badge_code = 'streak_7'")
    assert len(badges) == 1


# ── Integration with quiz / flashcards ──


@pytest.mark.asyncio
async def test_quiz_answers_earn_xp_once_per_item_and_badges_on_save(surreal_db):
    await _enroll()
    quiz = await _start(_questions(3))
    qid = quiz["quiz_id"]
    async with api_client() as ac:
        answers = [
            (await ac.post(f"/quiz/{qid}/answer", json={"question_index": i, "selected_index": i % 4})).json()
            for i in range(3)
        ]
        saved = (await ac.post("/quiz/save", json={"quiz_id": qid})).json()
        retake = (await ac.post(f"/quiz/{qid}/retake")).json()
        again = (await ac.post(f"/quiz/{retake['quiz_id']}/answer", json={"question_index": 0, "selected_index": 0})).json()

    assert [a["rewards"]["xp_awarded"] for a in answers] == [10, 10, 10]  # 5 x bloom 2
    codes = {b["code"] for b in saved["rewards"]["new_badges"]}
    assert {"first_quiz", "perfect_quiz"} <= codes
    assert saved["rewards"]["xp_total"] == 30
    assert again["is_correct"] is True and again["rewards"]["xp_awarded"] == 0


@pytest.mark.asyncio
async def test_wrong_answer_counts_for_streak_without_xp(surreal_db):
    await _enroll()
    qid = (await _start(_questions(2)))["quiz_id"]
    async with api_client() as ac:
        wrong = (await ac.post(f"/quiz/{qid}/answer", json={"question_index": 1, "selected_index": 0})).json()
    assert wrong["is_correct"] is False
    assert wrong["rewards"]["xp_awarded"] == 0 and wrong["rewards"]["streak_days"] == 1


@pytest.mark.asyncio
async def test_flashcard_review_xp_once_per_card_per_day(surreal_db):
    await _enroll()
    created = await surreal_db.query(
        "CREATE flashcard_set CONTENT $s",
        {"s": {"user_id": STUDENT, "course_code": COURSE, "topic": "Topic A",
               "cards": [{"question": "Q1", "answer": "A1"}, {"question": "Q2", "answer": "A2"}]}},
    )
    set_id = str(created[0]["id"])
    async with api_client() as ac:
        r1 = (await ac.post(f"/flashcards/saved/{set_id}/review",
                            json={"card_index": 0, "rating": "good", "session_id": "s1"})).json()
        r2 = (await ac.post(f"/flashcards/saved/{set_id}/review",
                            json={"card_index": 0, "rating": "again", "session_id": "s2"})).json()
        r3 = (await ac.post(f"/flashcards/saved/{set_id}/review",
                            json={"card_index": 1, "rating": "again", "session_id": "s2"})).json()
    assert r1["rewards"]["xp_awarded"] == 1
    assert r2["recorded"] is True and r2["rewards"]["xp_awarded"] == 0
    assert r3["rewards"]["xp_awarded"] == 1 and r3["rewards"]["xp_total"] == 2


# ── API ──


@pytest.mark.asyncio
async def test_rewards_me_and_badges(surreal_db):
    from app.rewards import BADGES, award

    await _enroll()
    await award(STUDENT_USER, COURSE, "quiz_correct", 60, "quiz_item", "x")
    async with api_client() as ac:
        me = await ac.get("/rewards/me", params={"course_code": COURSE})
        badges = await ac.get("/rewards/badges", params={"course_code": COURSE})
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["xp_total"] == 60 and body["level"] == 2 and body["xp_into_level"] == 10
    assert body["streak_days"] == 1 and body["active_today"] is True
    assert body["recent_events"][0]["points"] == 60
    assert len(badges.json()["badges"]) == len(BADGES)
    assert all(b["earned"] is False for b in badges.json()["badges"])


@pytest.mark.asyncio
async def test_rewards_me_is_students_only(surreal_db):
    await _enroll()
    async with api_client(email="faculty@test.com", role="faculty") as ac:
        resp = await ac.get("/rewards/me", params={"course_code": COURSE})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_leaderboard_ranks_names_and_hides_emails(surreal_db):
    from app.auth import _create_user, hash_password
    from app.courses import set_enrollments
    from app.rewards import award

    await _enroll()
    await set_enrollments(OTHER, [COURSE], assigned_by="admin@test.com")
    await _create_user(STUDENT, hash_password("x"), "student", "Ada Lovelace")
    await award(STUDENT_USER, COURSE, "quiz_correct", 20, "quiz_item", "a")
    await award({"email": OTHER, "role": "student"}, COURSE, "quiz_correct", 40, "quiz_item", "b")
    await surreal_db.query(
        "CREATE reward_event CONTENT $e",
        {"e": {"user_id": OTHER, "course_code": COURSE, "kind": "quiz_correct", "points": 0,
               "source_type": "noise", "source_id": "z"}},
    )

    async with api_client() as ac:
        week = (await ac.get("/rewards/leaderboard", params={"course_code": COURSE, "period": "week"})).json()
        alltime = (await ac.get("/rewards/leaderboard", params={"course_code": COURSE, "period": "all"})).json()
    for board in (week, alltime):
        assert [(e["rank"], e["xp"]) for e in board["entries"]] == [(1, 40), (2, 20)]
        assert board["entries"][0]["display_name"] == "other99"  # email-prefix fallback
        assert board["entries"][1]["display_name"] == "Ada Lovelace" and board["entries"][1]["is_me"]
        assert board["me"]["rank"] == 2
        assert "@" not in str(board["entries"])

    async with api_client(email="faculty@test.com", role="faculty") as ac:
        fac = await ac.get("/rewards/leaderboard", params={"course_code": COURSE})
    assert fac.status_code == 200 and fac.json()["me"] is None


@pytest.mark.asyncio
async def test_leaderboard_requires_enrollment(surreal_db):
    await _enroll()
    async with api_client(email="stranger@test.com") as ac:
        resp = await ac.get("/rewards/leaderboard", params={"course_code": COURSE})
    assert resp.status_code == 403
