"""#99: XP, streaks, badges and leaderboards on main's quiz flow."""
import asyncio
import json
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from tests.test_learning_data import (
    COURSE,
    STUDENT,
    api_client,
    enroll,
    flashcard_set,
    new_draft,
    questions,
    save_body,
)

STUDENT_USER = {"email": STUDENT, "role": "student"}


def on(day: date):
    return patch("app.rewards.today_utc", return_value=day)


async def reward_events(db, email=STUDENT):
    return await db.query("SELECT * FROM reward_event WHERE user_id = $u", {"u": email}) or []


async def xp_total(email=STUDENT, course=COURSE) -> int:
    from app.rewards import get_rollup

    return int((await get_rollup(email, course) or {}).get("xp_total") or 0)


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


def test_plan_award_rolls_the_day_over():
    from app.rewards import DAILY_CAP, plan_award

    row = {"xp_day": "2026-12-19", "xp_today": DAILY_CAP, "chat_xp_today": 10, "flashcard_xp_today": 50,
           "last_active_date": "2026-12-19", "streak_days": 4}
    same = plan_award(row, "quiz_correct", 10, False, date(2026, 12, 19))
    assert same["grant"] == 0 and same["capped"] and same["streak"] == 4 and not same["new_day"]
    nxt = plan_award(row, "chat_question", 2, False, date(2026, 12, 20))
    assert nxt["grant"] == 2 and nxt["xp_today"] == 2 and nxt["chat_xp_today"] == 2
    assert nxt["flashcard_xp_today"] == 0 and nxt["streak"] == 5 and nxt["new_day"]


# ── award() ──


@pytest.mark.asyncio
async def test_award_is_idempotent_per_source(surreal_db):
    from app.rewards import award

    first = await award(STUDENT_USER, COURSE, "quiz_correct", 10, "quiz_question", "abc")
    second = await award(STUDENT_USER, COURSE, "quiz_correct", 10, "quiz_question", "abc")
    assert first["xp_awarded"] == 10 and first["xp_total"] == 10
    assert second["xp_awarded"] == 0 and second["duplicate"] is True and second["xp_total"] == 10
    assert len(await reward_events(surreal_db)) == 1

    awarded = await surreal_db.query("SELECT * FROM learning_event WHERE event_type = 'reward_awarded'")
    assert [e["payload"]["points"] for e in awarded if e["payload"].get("kind") == "quiz_correct"] == [10]


@pytest.mark.asyncio
async def test_non_students_earn_nothing(surreal_db):
    from app.rewards import award

    for role in ("faculty", "admin"):
        assert await award({"email": "f@test.com", "role": role}, COURSE, "quiz_correct", 10, "q", "x") is None
    assert await surreal_db.query("SELECT * FROM student_reward") == []
    assert await surreal_db.query("SELECT * FROM reward_event") == []


@pytest.mark.asyncio
async def test_daily_cap_clamps_and_bonuses_are_exempt(surreal_db):
    from app.rewards import DAILY_CAP, award

    with on(date(2026, 12, 19)):
        a = await award(STUDENT_USER, COURSE, "quiz_correct", DAILY_CAP - 10, "quiz_question", "a")
        b = await award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_question", "b")
        c = await award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_question", "c")
        bonus = await award(STUDENT_USER, COURSE, "streak_bonus", 25, "streak", "manual", cap_exempt=True)
    assert a["xp_awarded"] == DAILY_CAP - 10
    assert b["xp_awarded"] == 10 and b["capped"] is True
    assert c["xp_awarded"] == 0 and c["capped"] is True
    assert bonus["xp_awarded"] == 25 and bonus["xp_total"] == DAILY_CAP + 25
    # A capped-out source is recorded at 0 XP, like a partly capped one, so it never pays later.
    by_source = {e["source_id"]: e["points"] for e in await reward_events(surreal_db)}
    assert by_source["b"] == 10 and by_source["c"] == 0
    with on(date(2026, 12, 20)):
        again = await award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_question", "c")
        fresh = await award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_question", "d")
    assert again["xp_awarded"] == 0 and again["duplicate"] is True
    assert fresh["xp_awarded"] == 30


@pytest.mark.asyncio
async def test_daily_cap_is_per_course(surreal_db):
    from app.rewards import DAILY_CAP, award

    with on(date(2026, 12, 19)):
        a = await award(STUDENT_USER, COURSE, "quiz_correct", DAILY_CAP, "quiz_question", "a")
        b = await award(STUDENT_USER, "OTHER101", "quiz_correct", 30, "quiz_question", "a")
    assert a["xp_awarded"] == DAILY_CAP and b["xp_awarded"] == 30


@pytest.mark.asyncio
async def test_chat_xp_capped_per_day(surreal_db):
    from app.rewards import CHAT_DAILY_CAP, CHAT_XP, award

    with on(date(2026, 12, 19)):
        results = [await award(STUDENT_USER, COURSE, "chat_question", CHAT_XP, "chat_question", f"e{i}")
                   for i in range(8)]
    assert sum(r["xp_awarded"] for r in results) == CHAT_DAILY_CAP
    with on(date(2026, 12, 20)):
        nxt = await award(STUDENT_USER, COURSE, "chat_question", CHAT_XP, "chat_question", "next-day")
    assert nxt["xp_awarded"] == CHAT_XP


@pytest.mark.asyncio
async def test_concurrent_awards_never_exceed_cap(surreal_db):
    from app.rewards import DAILY_CAP, award

    with on(date(2026, 12, 19)):
        results = await asyncio.gather(*[
            award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_question", f"q{i}") for i in range(12)
        ])
    assert all(r is not None for r in results)
    assert sum(r["xp_awarded"] for r in results) == DAILY_CAP
    assert await xp_total() == DAILY_CAP
    assert sum(e["points"] for e in await reward_events(surreal_db)) == DAILY_CAP


@pytest.mark.asyncio
async def test_concurrent_duplicates_award_once(surreal_db):
    from app.rewards import award

    results = await asyncio.gather(*[
        award(STUDENT_USER, COURSE, "quiz_correct", 10, "quiz_question", "same") for _ in range(6)
    ])
    assert sum(r["xp_awarded"] for r in results) == 10
    assert len(await reward_events(surreal_db)) == 1
    assert await xp_total() == 10


@pytest.mark.asyncio
async def test_streak_counts_consecutive_days_and_restarts(surreal_db):
    from app.rewards import STREAK_BONUSES, award, get_rollup

    start = date(2026, 12, 1)
    for i in range(3):
        with on(start + timedelta(days=i)):
            r = await award(STUDENT_USER, COURSE, "flashcard_review", 1, "flashcard_card", f"c{i}")
            same_day = await award(STUDENT_USER, COURSE, "flashcard_review", 1, "flashcard_card", f"d{i}")
        assert same_day["streak_days"] == i + 1  # a second action the same day doesn't add a day
    assert r["xp_awarded"] == 1 + STREAK_BONUSES[3]  # day 3 hits the first bonus, once
    assert len([e for e in await reward_events(surreal_db) if e["kind"] == "streak_bonus"]) == 1

    with on(start + timedelta(days=5)):  # missed two days: restart at 1, no penalty
        r = await award(STUDENT_USER, COURSE, "flashcard_review", 1, "flashcard_card", "late")
    assert r["streak_days"] == 1
    row = await get_rollup(STUDENT, COURSE)
    assert row["best_streak"] == 3 and row["xp_total"] == 7 + STREAK_BONUSES[3]


@pytest.mark.asyncio
async def test_streak_survives_midnight_rollover(surreal_db):
    """Activity just before and just after a UTC midnight counts as two consecutive days."""
    from app.rewards import award, current_streak, get_rollup

    with on(date(2026, 12, 31)):
        await award(STUDENT_USER, COURSE, "quiz_correct", 5, "quiz_question", "late-night")
    with on(date(2027, 1, 1)):
        r = await award(STUDENT_USER, COURSE, "quiz_correct", 5, "quiz_question", "early-morning")
    assert r["streak_days"] == 2
    row = await get_rollup(STUDENT, COURSE)
    assert row["xp_today"] == 5 and row["xp_day"] == "2027-01-01"  # the cap counter restarted
    assert current_streak(row, date(2027, 1, 2)) == 2   # still alive the next day
    assert current_streak(row, date(2027, 1, 3)) == 0   # broken after a missed day


@pytest.mark.asyncio
async def test_streak_badge_awarded_once(surreal_db):
    from app.rewards import award

    start = date(2026, 11, 1)
    for i in range(8):
        with on(start + timedelta(days=i)):
            r = await award(STUDENT_USER, COURSE, "flashcard_review", 0)
            if i == 6:
                assert "streak_7" in [b["code"] for b in r["new_badges"]]
    assert len(await surreal_db.query("SELECT * FROM user_badge WHERE badge_code = 'streak_7'")) == 1


# ── Quiz (main's flow: XP at /quiz/save, after the draft is claimed) ──


@pytest.mark.asyncio
async def test_quiz_save_awards_xp_and_badges_once(surreal_db):
    await enroll()
    qid = await new_draft(questions(3, bloom=2))
    async with api_client() as ac:
        saved = await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))
        replay = await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))
    assert saved.status_code == 200, saved.text
    rewards = saved.json()["rewards"]
    assert rewards["xp_awarded"] == 30 and rewards["xp_total"] == 30  # 3 x (5 x bloom 2)
    assert {"first_quiz", "perfect_quiz"} <= {b["code"] for b in rewards["new_badges"]}
    assert replay.status_code == 200 and replay.json()["rewards"] is None
    assert len(await reward_events(surreal_db)) == 3
    assert await xp_total() == 30


@pytest.mark.asyncio
async def test_replayed_quiz_save_does_not_double_award(surreal_db):
    """Even if a save is processed again (e.g. a retry after a dropped response reaching the award
    step twice), the per-question keys stop a second payout."""
    from app.routers.quiz import _award_quiz

    graded = [{**q, "user_answer_index": q["correct_index"], "is_correct": True} for q in questions(2, bloom=3)]
    first = await _award_quiz(STUDENT_USER, COURSE, graded, "quiz:one", retake=False)
    second = await _award_quiz(STUDENT_USER, COURSE, graded, "quiz:one", retake=False)
    assert first["xp_awarded"] == 30 and second["xp_awarded"] == 0
    assert await xp_total() == 30


@pytest.mark.asyncio
async def test_retake_and_new_quiz_with_same_questions_earn_nothing_new(surreal_db):
    await enroll()
    qs = questions(2, bloom=1)
    first = await new_draft(qs)
    async with api_client() as ac:
        saved = (await ac.post("/quiz/save", json=save_body(first, [0, 1]))).json()
        async def retake_once():
            draft = (await ac.post(f"/quiz/saved/{saved['id']}/retake")).json()["quiz_id"]
            return await ac.post("/quiz/save", json=save_body(draft, [0, 1]))
        retake = await retake_once()
        retake_again = await retake_once()
        regenerated = await ac.post("/quiz/save", json=save_body(await new_draft(qs), [0, 1]))
    assert saved["rewards"]["xp_awarded"] == 10
    for resp in (retake, retake_again, regenerated):
        assert resp.status_code == 200, resp.text
        assert resp.json()["rewards"]["xp_awarded"] == 0
    assert await xp_total() == 10


@pytest.mark.asyncio
async def test_wrong_answers_count_for_streak_without_xp(surreal_db):
    await enroll()
    qid = await new_draft(questions(2))
    async with api_client() as ac:
        saved = (await ac.post("/quiz/save", json=save_body(qid, [3, 3]))).json()
    assert saved["score"] == 0
    assert saved["rewards"]["xp_awarded"] == 0 and saved["rewards"]["streak_days"] == 1


@pytest.mark.asyncio
async def test_quiz_answer_endpoint_never_awards(surreal_db):
    """/quiz/answer reveals the key; XP only comes from the graded save."""
    await enroll()
    qid = await new_draft()
    async with api_client() as ac:
        for _ in range(3):
            await ac.post("/quiz/answer", json={"quiz_id": qid, "q_index": 0, "answer_index": 0})
    assert await surreal_db.query("SELECT * FROM reward_event") == []


# ── Flashcards (farming) ──


@pytest.mark.asyncio
async def test_flashcard_xp_once_per_card_per_day(surreal_db):
    await enroll()
    set_id = await flashcard_set(surreal_db)
    same_cards_id = await flashcard_set(surreal_db)  # the same cards saved again as another set
    with on(date(2026, 12, 19)):
        async with api_client() as ac:
            results = []
            for i in range(10):  # review card 0 over and over, in fresh sessions, in both sets
                sid = set_id if i % 2 else same_cards_id
                r = await ac.post(f"/flashcards/saved/{sid}/review",
                                  json={"card_index": 0, "rating": "good", "session_id": f"s{i}"})
                results.append(r.json())
            rec = await ac.post(f"/flashcards/saved/{set_id}/record",
                                json={"known_count": 2, "total": 2, "results": [True, True], "session_id": "r1"})
    assert all(r["recorded"] for r in results)  # every review is still logged as data
    assert sum(r["rewards"]["xp_awarded"] for r in results) == 1
    assert rec.json()["rewards"]["xp_awarded"] == 1  # only card 1 is new today
    assert await xp_total() == 2

    with on(date(2026, 12, 20)):
        async with api_client() as ac:
            nxt = await ac.post(f"/flashcards/saved/{set_id}/review",
                                json={"card_index": 0, "rating": "good", "session_id": "next"})
    assert nxt.json()["rewards"]["xp_awarded"] == 1


@pytest.mark.asyncio
async def test_flashcard_xp_has_a_daily_sub_cap(surreal_db):
    from app.rewards import FLASHCARD_DAILY_CAP

    await enroll()
    n = FLASHCARD_DAILY_CAP + 15
    cards = [{"question": f"Card {i}", "answer": "x"} for i in range(n)]
    set_id = await flashcard_set(surreal_db, cards=cards)
    with on(date(2026, 12, 19)):
        async with api_client() as ac:
            resp = await ac.post(f"/flashcards/saved/{set_id}/record",
                                 json={"known_count": n, "total": n, "results": [True] * n})
    assert resp.status_code == 200, resp.text
    assert resp.json()["rewards"]["xp_awarded"] == FLASHCARD_DAILY_CAP
    assert await xp_total() == FLASHCARD_DAILY_CAP
    # Flashcards hitting their sub-cap leaves the rest of the daily cap for quizzes.
    from app.rewards import award
    with on(date(2026, 12, 19)):
        q = await award(STUDENT_USER, COURSE, "quiz_correct", 30, "quiz_question", "after-cards")
    assert q["xp_awarded"] == 30


@pytest.mark.asyncio
async def test_flashcard_badge_needs_distinct_cards(surreal_db):
    await enroll()
    set_id = await flashcard_set(surreal_db)
    async with api_client() as ac:
        for i in range(60):
            await ac.post(f"/flashcards/saved/{set_id}/review",
                          json={"card_index": 0, "rating": "good", "session_id": f"s{i}"})
    assert not await surreal_db.query("SELECT * FROM user_badge WHERE badge_code = 'flashcards_50'")


# ── Chat ──


async def _turn(question, meta=None, user=STUDENT_USER):
    from app.db import get_db
    from app.routers.query import _persist_turn

    out: dict = {}
    meta = meta or {"scope": "on_subject", "out_of_scope": False, "topic": "Ohm", "strategy": "direct"}
    await _persist_turn({"course_code": COURSE, "session_id": "s", "question": question}, user["email"],
                        "answer", meta, [], AsyncMock(return_value="m1"), get_db, user=user, out=out)
    return out.get("rewards")


@pytest.mark.asyncio
async def test_chat_xp_once_per_question_per_day_and_not_for_refusals(surreal_db):
    from app.rewards import CHAT_XP

    await enroll()
    with on(date(2026, 12, 19)):
        first = await _turn("What is Ohm's law?")
        again = await _turn("what is  OHM's law?")  # same question, regenerated / re-asked
        off = await _turn("best biryani?", {"scope": "off_subject", "out_of_scope": True,
                                            "strategy": "refuse_off_topic"})
        failed = await _turn("What is a diode?", {"scope": "on_subject", "guard": {"error": "generation_failed"}})
        exam = await _turn("Give me exam answers", {"scope": "on_subject", "strategy": "refuse_exam",
                                                    "guard": {"refused": "exam"}})
    assert first["xp_awarded"] == CHAT_XP
    assert again["xp_awarded"] == 0 and again["duplicate"] is True
    assert off is None and failed is None and exam is None
    assert await xp_total() == CHAT_XP


# ── API ──


@pytest.mark.asyncio
async def test_rewards_me_and_badges(surreal_db):
    from app.rewards import BADGES, award

    await enroll()
    await award(STUDENT_USER, COURSE, "quiz_correct", 60, "quiz_question", "x")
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
    progress = {b["code"]: b["progress"] for b in badges.json()["badges"]}
    assert progress["streak_7"] == {"current": 1, "target": 7}
    assert progress["level_5"] == {"current": 60, "target": 350}
    assert progress["quiz_10"] == {"current": 0, "target": 10}
    assert progress["perfect_quiz"] is None and progress["first_quiz"] is None  # won in one go


@pytest.mark.asyncio
async def test_rewards_me_is_students_only(surreal_db):
    await enroll()
    async with api_client(email="faculty@test.com", role="faculty") as ac:
        resp = await ac.get("/rewards/me", params={"course_code": COURSE})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_leaderboard_requires_enrollment(surreal_db):
    await enroll()
    async with api_client(email="stranger@test.com") as ac:
        resp = await ac.get("/rewards/leaderboard", params={"course_code": COURSE})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_leaderboard_ranks_and_never_exposes_emails(surreal_db):
    from app.auth import _create_user, hash_password
    from app.rewards import award

    people = {
        STUDENT: "Ada Lovelace",                 # real name: shown
        "grace.hopper@uni.edu": None,            # no name: stored as the email prefix by _create_user
        "alan@uni.edu": "alan@uni.edu",          # name is the email itself
        "kgodel99@uni.edu": "KGodel99",          # name equals the email prefix (any case)
    }
    for i, (email, name) in enumerate(people.items()):
        await enroll(email=email)
        await _create_user(email, hash_password("x"), "student", name)
        await award({"email": email, "role": "student"}, COURSE, "quiz_correct", 10 * (i + 1), "quiz_question", "a")
    # A 0-point row must not put anyone on the board.
    await surreal_db.query("CREATE reward_event CONTENT { user_id: 'ghost@uni.edu', course_code: $c, "
                           "kind: 'quiz_correct', points: 0, source_type: 'noise', source_id: 'z' }", {"c": COURSE})

    async with api_client() as ac:
        week = await ac.get("/rewards/leaderboard", params={"course_code": COURSE, "period": "week"})
        alltime = await ac.get("/rewards/leaderboard", params={"course_code": COURSE, "period": "all"})
    for resp in (week, alltime):
        assert resp.status_code == 200, resp.text
        board = resp.json()
        assert [(e["rank"], e["xp"]) for e in board["entries"]] == [(1, 40), (2, 30), (3, 20), (4, 10)]
        names = [e["display_name"] for e in board["entries"]]
        assert names[3] == "Ada Lovelace" and board["entries"][3]["is_me"] and board["me"]["rank"] == 4
        for anon in names[:3]:
            assert anon.startswith("Student ") and anon[8:].isdigit() and len(anon) == 12
        assert board["participants"] == 4
        text = json.dumps(board).lower()
        assert "@" not in text
        for email in people:
            local = email.split("@")[0].lower()
            assert local not in text, local
            for part in local.replace(".", " ").split():
                assert part not in text, part

    async with api_client(email="faculty@test.com", role="faculty") as ac:
        fac = await ac.get("/rewards/leaderboard", params={"course_code": COURSE})
    assert fac.status_code == 200 and fac.json()["me"] is None


def test_anonymous_name_is_stable_and_not_from_email():
    from app.rewards import anonymous_name, display_name

    row = {"email": "jane.doe@uni.edu", "name": "jane.doe", "user_id": "6f1c0c1e-0000-4000-8000-000000000001"}
    assert display_name(row) == anonymous_name(row["user_id"]) == display_name(dict(row))
    other = {**row, "user_id": "6f1c0c1e-0000-4000-8000-000000000002"}
    # Same email, different account id: a different name, so it isn't a function of the email.
    assert display_name(other) == anonymous_name(other["user_id"]) != display_name(row)
    assert display_name({**row, "name": "  Jane   Doe "}) == "Jane Doe"
    assert display_name({**row, "name": "JANE.DOE@UNI.EDU"}).startswith("Student ")


@pytest.mark.asyncio
async def test_capped_zero_point_events_do_not_count_as_earning(surreal_db):
    """Cards reviewed after the daily cap are recorded at 0 XP: they don't fill the flashcard
    badge, don't show as recent XP and don't move the weekly leaderboard."""
    from app.rewards import DAILY_CAP, award

    await enroll()
    await award(STUDENT_USER, COURSE, "quiz_correct", DAILY_CAP, "quiz_question", "fills-the-cap")
    n = 50
    set_id = await flashcard_set(surreal_db, cards=[{"question": f"Card {i}", "answer": "x"} for i in range(n)])
    async with api_client() as ac:
        rec = await ac.post(f"/flashcards/saved/{set_id}/record",
                            json={"known_count": n, "total": n, "results": [True] * n})
        me = await ac.get("/rewards/me", params={"course_code": COURSE})
        week = await ac.get("/rewards/leaderboard", params={"course_code": COURSE, "period": "week"})
    assert rec.status_code == 200, rec.text
    assert rec.json()["rewards"]["xp_awarded"] == 0 and rec.json()["rewards"]["capped"] is True
    cards = [e for e in await reward_events(surreal_db) if e["kind"] == "flashcard_review"]
    assert len(cards) == n and all(e["points"] == 0 for e in cards)
    assert not await surreal_db.query("SELECT * FROM user_badge WHERE badge_code = 'flashcards_50'")
    assert all(e["points"] > 0 for e in me.json()["recent_events"])
    assert week.json()["me"]["xp"] == DAILY_CAP


@pytest.mark.asyncio
async def test_award_gives_up_under_contention_without_breaking_the_request(surreal_db, caplog):
    import logging

    from app import rewards

    await enroll()
    qid = await new_draft(questions(3, bloom=2))
    with patch.object(rewards, "_commit", new=AsyncMock(return_value=("conflict", None))), \
         patch.object(rewards, "_backoff", new=AsyncMock()), caplog.at_level(logging.WARNING, "app.rewards"):
        direct = await rewards.award(STUDENT_USER, COURSE, "quiz_correct", 10, "quiz_question", "busy")
        async with api_client() as ac:
            saved = await ac.post("/quiz/save", json=save_body(qid, [0, 1, 2]))
    assert direct is None
    assert saved.status_code == 200 and saved.json()["score"] == 3 and saved.json()["rewards"] is None
    msg = next(r.getMessage() for r in caplog.records if "gave up" in r.getMessage())
    assert f"course={COURSE}" in msg and "source=quiz_question:busy" in msg and "attempts" in msg


@pytest.mark.asyncio
async def test_rolled_back_award_is_not_reported_as_paid(surreal_db):
    """The rollup update fails after reward_event was created: both must go, and the caller must know."""
    from app import rewards

    await rewards.award(STUDENT_USER, COURSE, "quiz_correct", 5, "quiz_question", "first")
    row = await rewards.get_rollup(STUDENT, COURSE)
    plan = {**rewards.plan_award(row, "quiz_correct", 5, False, rewards.today_utc()), "streak": "not a number"}
    with pytest.raises(RuntimeError):
        await rewards._commit(STUDENT, COURSE, "quiz_correct", "quiz_question", "second", row, plan,
                              rewards.today_utc())
    with patch("app.rewards.plan_award", return_value=plan):
        assert await rewards.award(STUDENT_USER, COURSE, "quiz_correct", 5, "quiz_question", "second") is None
    assert [e["source_id"] for e in await reward_events(surreal_db)] == ["first"]
    assert await xp_total() == 5


@pytest.mark.parametrize("raw", [None, {}, {"result": None}, {"result": []}, {"error": "x"},
                                 {"result": [{"status": "OK"}, {"status": "ERR", "result": "x"}]}])
def test_only_a_fully_successful_reply_counts_as_committed(raw):
    from app.rewards import _statement_errors

    assert _statement_errors(raw)
    assert _statement_errors({"result": [{"status": "OK", "result": None}]}) == []
