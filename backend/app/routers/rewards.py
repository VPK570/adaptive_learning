"""Rewards API (#99): the student's own XP/streak/badges, the badge catalog, and course leaderboards.

Rewards are always on; the leaderboard has no opt-out and shows display names only (never emails).
"""

from typing import Literal

from fastapi import APIRouter, Depends, Query

from app import rewards
from app.auth import get_current_user_from_request, require_role
from app.courses import ensure_course_access
from app.validation import validate_course_code

router = APIRouter()


@router.get("/rewards/me")
async def my_rewards(course_code: str = Query(...), user: dict = Depends(require_role("student"))):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    uid = user["email"]
    row = await rewards.get_rollup(uid, course_code) or {}
    xp_total = int(row.get("xp_total") or 0)
    today = rewards.today_utc().isoformat()
    earned = await rewards.earned_badges(uid, course_code)
    return {
        "course_code": course_code,
        "xp_total": xp_total,
        **rewards.level_info(xp_total),
        "streak_days": rewards.current_streak(row),
        "best_streak": int(row.get("best_streak") or 0),
        "active_today": row.get("last_active_date") == today,
        "xp_today": int(row.get("xp_today") or 0) if row.get("xp_day") == today else 0,
        "daily_cap": rewards.DAILY_CAP,
        "badges": [b for b in rewards.badge_catalog(earned) if b["earned"]],
        "badges_total": len(rewards.BADGES),
        "recent_events": await rewards.recent_events(uid, course_code),
    }


@router.get("/rewards/badges")
async def badge_catalog(course_code: str = Query(...), user: dict = Depends(require_role("student"))):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    earned = await rewards.earned_badges(user["email"], course_code)
    progress = await rewards.badge_progress(user["email"], course_code, earned)
    return {"course_code": course_code,
            "badges": [{**b, "progress": progress.get(b["code"])} for b in rewards.badge_catalog(earned)]}


@router.get("/rewards/leaderboard")
async def leaderboard(
    course_code: str = Query(...),
    period: Literal["week", "all"] = Query("week"),
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await rewards.leaderboard(course_code, period, user["email"])
