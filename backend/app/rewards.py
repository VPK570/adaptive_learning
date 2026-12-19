"""XP, streaks, badges and leaderboards (issue #99).

Rewards are a side channel: they never gate content, nothing is ever taken away, and a broken
streak just restarts. Only students earn rewards. Every award goes through `award()`, which is
idempotent per (user, source_type, source_id, kind) and enforces the daily caps.

Concurrency: the per-course rollup row (`student_reward`) carries a `rev` counter. An award reads
the row, computes the new totals, then commits the reward_event and the rollup update in one
transaction that only applies if `rev` is unchanged; on a conflict it re-reads and retries. A
duplicate source hits the unique index and aborts the whole transaction, so nothing double-counts.
"""

import asyncio
import logging
import random
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.db import get_db
from app.learning_data import record_event

logger = logging.getLogger(__name__)

DAILY_CAP = 200  # XP per user per course per UTC day (bonuses excluded)
CHAT_XP = 2
CHAT_DAILY_CAP = 10
FLASHCARD_XP = 1
QUIZ_XP_PER_BLOOM = 5
STREAK_BONUSES = {3: 10, 7: 25, 14: 50, 30: 100}
MASTERY_THRESHOLD = 0.7  # same cut-off the analytics "mastered" status uses
LEADERBOARD_SIZE = 20
_MAX_RETRIES = 25

# Cumulative XP needed to reach level n+1 (index 0 = level 1). Past the table, +500 per level.
LEVEL_THRESHOLDS = [0, 50, 120, 220, 350, 520, 740, 1000, 1300, 1650, 2050]
_LEVEL_STEP_AFTER = 500

BADGES: dict[str, dict[str, str]] = {
    "first_quiz": {"name": "First Steps", "description": "Complete your first quiz.", "icon": "flag"},
    "quiz_10": {"name": "Quiz Regular", "description": "Complete 10 quizzes.", "icon": "list-checks"},
    "perfect_quiz": {
        "name": "Flawless", "description": "Answer every question right on a quiz of 3 or more.", "icon": "star",
    },
    "streak_7": {"name": "Week Warrior", "description": "Study 7 days in a row.", "icon": "flame"},
    "streak_30": {"name": "Unstoppable", "description": "Study 30 days in a row.", "icon": "zap"},
    "flashcards_50": {"name": "Card Collector", "description": "Review 50 flashcards.", "icon": "layers"},
    "topic_mastered": {
        "name": "Topic Master", "description": "Reach 70% mastery on any topic.", "icon": "graduation-cap",
    },
    "course_explorer": {
        "name": "Explorer", "description": "Ask the tutor about 5 different topics.", "icon": "compass",
    },
    "curious_mind": {"name": "Curious Mind", "description": "Ask the tutor 25 questions.", "icon": "message-circle"},
    "level_5": {"name": "Rising Star", "description": "Reach level 5.", "icon": "trophy"},
}

# Which badges can change after an award from a given source kind. Streak/level badges are
# checked on every award because any activity can move them.
_BADGES_BY_KIND = {
    "quiz_correct": ("topic_mastered",),
    "quiz_completed": ("first_quiz", "quiz_10", "perfect_quiz"),
    "flashcard_review": ("flashcards_50", "topic_mastered"),
    "chat_question": ("course_explorer", "curious_mind"),
}
_ALWAYS_CHECKED = ("streak_7", "streak_30", "level_5")


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


def week_start_utc(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    monday = now.date() - timedelta(days=now.weekday())
    return datetime(monday.year, monday.month, monday.day, tzinfo=timezone.utc)


def level_info(xp: int) -> dict:
    xp = max(0, int(xp or 0))
    thresholds = list(LEVEL_THRESHOLDS)
    while thresholds[-1] <= xp:
        thresholds.append(thresholds[-1] + _LEVEL_STEP_AFTER)
    level = max(i for i, t in enumerate(thresholds) if t <= xp) + 1
    floor, ceiling = thresholds[level - 1], thresholds[level]
    return {
        "level": level,
        "xp_into_level": xp - floor,
        "xp_for_next_level": ceiling - floor,
        "progress": round((xp - floor) / (ceiling - floor), 3),
    }


def current_streak(row: dict | None, today: date | None = None) -> int:
    """The streak as of today: it stays alive until the end of the day after the last activity."""
    if not row or not row.get("last_active_date"):
        return 0
    today = today or today_utc()
    last = row["last_active_date"]
    if last in (today.isoformat(), (today - timedelta(days=1)).isoformat()):
        return int(row.get("streak_days") or 0)
    return 0


def quiz_points(bloom_level: int | None) -> int:
    bloom = bloom_level if isinstance(bloom_level, int) and 1 <= bloom_level <= 6 else 1
    return QUIZ_XP_PER_BLOOM * bloom


def _rollup_key(user_id: str, course_code: str) -> list[str]:
    return [user_id, course_code]


async def get_rollup(user_id: str, course_code: str) -> dict | None:
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM type::record('student_reward', $key)", {"key": _rollup_key(user_id, course_code)}
    ) or []
    return rows[0] if rows else None


async def _ensure_rollup(user_id: str, course_code: str) -> dict:
    row = await get_rollup(user_id, course_code)
    if row:
        return row
    db = await get_db()
    # A concurrent first award may create it first; the losing CREATE just errors and we re-read.
    await db.query_raw(
        "CREATE type::record('student_reward', $key) CONTENT { user_id: $uid, course_code: $cc }",
        {"key": _rollup_key(user_id, course_code), "uid": user_id, "cc": course_code},
    )
    return await get_rollup(user_id, course_code) or {}


def _is_conflict(err: Exception | str) -> bool:
    return "conflict" in str(err).lower()


async def _backoff(attempt: int) -> None:
    await asyncio.sleep(random.uniform(0.002, 0.01) * min(attempt + 1, 8))


def _statement_errors(raw: Any) -> list[str]:
    results = raw.get("result") if isinstance(raw, dict) else None
    if not isinstance(results, list):
        return [str(raw)] if raw else []
    return [str(r.get("result")) for r in results if isinstance(r, dict) and r.get("status") == "ERR"]


def _plan(row: dict, kind: str, points: int, cap_exempt: bool, today: date) -> dict:
    day = today.isoformat()
    same_day = row.get("xp_day") == day
    xp_today = int(row.get("xp_today") or 0) if same_day else 0
    chat_today = int(row.get("chat_xp_today") or 0) if same_day else 0
    grant = max(0, int(points))
    if not cap_exempt:
        grant = min(grant, max(0, DAILY_CAP - xp_today))
        if kind == "chat_question":
            grant = min(grant, max(0, CHAT_DAILY_CAP - chat_today))
    last = row.get("last_active_date")
    if last == day:
        streak = int(row.get("streak_days") or 0) or 1
    elif last == (today - timedelta(days=1)).isoformat():
        streak = int(row.get("streak_days") or 0) + 1
    else:
        streak = 1
    return {
        "grant": grant,
        "capped": grant < max(0, int(points)),
        "new_day": last != day,
        "streak": streak,
        "xp_today": xp_today + (0 if cap_exempt else grant),
        "chat_xp_today": chat_today + (grant if kind == "chat_question" else 0),
    }


async def _commit(user_id: str, course_code: str, kind: str, source_type: str, source_id: str,
                  row: dict, plan: dict, today: date) -> tuple[str, dict | None]:
    """Apply one award. Returns ("ok", row_after), ("duplicate", None) or ("conflict", None)."""
    db = await get_db()
    statements = ["BEGIN TRANSACTION;"]
    if plan["grant"] > 0:
        statements.append("CREATE reward_event CONTENT $ev;")
    statements.append(
        "LET $after = (UPDATE type::record('student_reward', $key) SET "
        "xp_total = xp_total + $grant, xp_day = $day, xp_today = $xp_today, chat_xp_today = $chat_today, "
        "streak_days = $streak, best_streak = math::max([best_streak, $streak]), last_active_date = $day, "
        "rev = rev + 1, updated_at = time::now() WHERE rev = $rev RETURN AFTER);"
    )
    statements.append("IF array::len($after) = 0 { THROW 'reward_conflict' };")
    statements.append("RETURN $after[0];")
    statements.append("COMMIT TRANSACTION;")
    params = {
        "key": _rollup_key(user_id, course_code),
        "ev": {
            "user_id": user_id, "course_code": course_code, "kind": kind,
            "points": plan["grant"], "source_type": source_type, "source_id": source_id,
        },
        "grant": plan["grant"],
        "day": today.isoformat(),
        "xp_today": plan["xp_today"],
        "chat_today": plan["chat_xp_today"],
        "streak": plan["streak"],
        "rev": int(row.get("rev") or 0),
    }
    raw = await db.query_raw(" ".join(statements), params)
    errors = _statement_errors(raw)
    if not errors:
        results = raw["result"]
        after = next(
            (r.get("result") for r in reversed(results) if isinstance(r.get("result"), dict)), None
        )
        return "ok", after
    joined = " | ".join(errors)
    if "re_source_uniq" in joined or "already contains" in joined:
        return "duplicate", None
    if _is_conflict(joined):
        return "conflict", None
    raise RuntimeError(joined)


async def award(
    user: dict,
    course_code: str,
    kind: str,
    points: int,
    source_type: str | None = None,
    source_id: str | None = None,
    *,
    cap_exempt: bool = False,
    badge_context: dict | None = None,
) -> dict | None:
    """Give `points` XP for one action and count the day toward the streak.

    `points` may be 0 to record activity (streak, badges) without XP. Returns a summary for the
    client, or None for non-students / on failure. Never raises.
    """
    if not user or user.get("role") != "student" or not course_code:
        return None
    user_id = user.get("email") or ""
    try:
        today = today_utc()
        for attempt in range(_MAX_RETRIES):
            try:
                row = await _ensure_rollup(user_id, course_code)
                plan = _plan(row, kind, points, cap_exempt, today)
                status, after = await _commit(
                    user_id, course_code, kind, source_type or kind, source_id or "", row, plan, today
                )
            except Exception as e:
                if not _is_conflict(e):
                    raise
                status = "conflict"
            if status == "conflict":
                await _backoff(attempt)
                continue
            if status == "duplicate":
                return _summary(row, 0, [], duplicate=True)
            break
        else:
            logger.warning("reward award gave up after retries (user=%s, kind=%s)", user_id, kind)
            return None

        gained = plan["grant"]
        if gained:
            await record_event(
                user_id, course_code, "reward_awarded", source="rewards",
                metadata={
                    "kind": kind, "points": gained, "source_type": source_type or kind,
                    "source_id": source_id, "capped": plan["capped"],
                },
            )
        new_badges: list[dict] = []
        if plan["new_day"] and plan["streak"] in STREAK_BONUSES:
            bonus = await award(
                user, course_code, "streak_bonus", STREAK_BONUSES[plan["streak"]],
                "streak", f"{today.isoformat()}:{plan['streak']}", cap_exempt=True,
            )
            if bonus:
                gained += bonus["xp_awarded"]
                new_badges.extend(bonus["new_badges"])
                after = await get_rollup(user_id, course_code) or after
        new_badges.extend(await check_badges(user_id, course_code, after or row, kind, badge_context))
        summary = _summary(after or row, gained, new_badges)
        summary["capped"] = plan["capped"]
        return summary
    except Exception as e:
        logger.error("reward award failed (user=%s, kind=%s): %s", user_id, kind, e)
        return None


def _summary(row: dict, gained: int, new_badges: list[dict], duplicate: bool = False) -> dict:
    xp_total = int(row.get("xp_total") or 0)
    return {
        "xp_awarded": gained,
        "xp_total": xp_total,
        "level": level_info(xp_total)["level"],
        "streak_days": current_streak(row),
        "new_badges": new_badges,
        "duplicate": duplicate,
        "capped": False,
    }


async def _count(sql: str, params: dict) -> int:
    db = await get_db()
    rows = await db.query(sql, params) or []
    return int(rows[0].get("n") or 0) if rows else 0


async def _badge_met(code: str, user_id: str, course_code: str, row: dict, ctx: dict) -> bool:
    p = {"uid": user_id, "cc": course_code}
    if code == "streak_7":
        return int(row.get("streak_days") or 0) >= 7
    if code == "streak_30":
        return int(row.get("streak_days") or 0) >= 30
    if code == "level_5":
        return level_info(int(row.get("xp_total") or 0))["level"] >= 5
    if code == "perfect_quiz":
        return bool(ctx.get("perfect_quiz"))
    if code in ("first_quiz", "quiz_10"):
        n = await _count(
            "SELECT count() AS n FROM learning_event WHERE user_id = $uid AND course_code = $cc "
            "AND event_type = 'quiz_completed' GROUP ALL", p,
        )
        return n >= (1 if code == "first_quiz" else 10)
    if code == "flashcards_50":
        n = await _count(
            "SELECT count() AS n FROM learning_event WHERE user_id = $uid AND course_code = $cc "
            "AND event_type = 'flashcard_reviewed' GROUP ALL", p,
        )
        return n >= 50
    if code == "topic_mastered":
        n = await _count(
            "SELECT count() AS n FROM knowledge_state WHERE student_id = $uid AND course_code = $cc "
            "AND mastery_score >= $t GROUP ALL", {**p, "t": MASTERY_THRESHOLD},
        )
        return n >= 1
    if code in ("course_explorer", "curious_mind"):
        db = await get_db()
        rows = await db.query(
            "SELECT topic_id FROM learning_event WHERE user_id = $uid AND course_code = $cc "
            "AND event_type = 'chat_question' AND metadata.out_of_scope != true AND metadata.refused != true "
            "AND metadata.generation_error != true", p,
        ) or []
        if code == "curious_mind":
            return len(rows) >= 25
        topics = {str(r.get("topic_id")).lower() for r in rows if r.get("topic_id") not in (None, "", "general")}
        return len(topics) >= 5
    return False


async def check_badges(user_id: str, course_code: str, row: dict, kind: str,
                       ctx: dict | None = None) -> list[dict]:
    candidates = list(_ALWAYS_CHECKED) + list(_BADGES_BY_KIND.get(kind, ()))
    db = await get_db()
    earned_rows = await db.query(
        "SELECT badge_code FROM user_badge WHERE user_id = $uid AND course_code = $cc",
        {"uid": user_id, "cc": course_code},
    ) or []
    earned = {r.get("badge_code") for r in earned_rows}
    new: list[dict] = []
    for code in candidates:
        if code in earned or code in {b["code"] for b in new}:
            continue
        try:
            if not await _badge_met(code, user_id, course_code, row, ctx or {}):
                continue
            raw = await db.query_raw(
                "CREATE user_badge CONTENT $b",
                {"b": {"user_id": user_id, "course_code": course_code, "badge_code": code}},
            )
            if _statement_errors(raw):
                continue  # already earned by a concurrent request
            new.append({"code": code, **BADGES[code]})
            await record_event(
                user_id, course_code, "reward_awarded", source="rewards",
                metadata={"kind": "badge", "badge_code": code},
            )
        except Exception as e:
            logger.error("badge check failed (%s, user=%s): %s", code, user_id, e)
    return new


async def earned_badges(user_id: str, course_code: str) -> dict[str, Any]:
    db = await get_db()
    rows = await db.query(
        "SELECT badge_code, earned_at FROM user_badge WHERE user_id = $uid AND course_code = $cc",
        {"uid": user_id, "cc": course_code},
    ) or []
    return {r["badge_code"]: r.get("earned_at") for r in rows}


def badge_catalog(earned: dict[str, Any]) -> list[dict]:
    return [
        {"code": code, **meta, "earned": code in earned, "earned_at": earned.get(code)}
        for code, meta in BADGES.items()
    ]


def display_name(user_row: dict | None, user_id: str) -> str:
    name = (user_row or {}).get("name") or ""
    return name.strip() or user_id.split("@", 1)[0]


def _rank(entries: list[dict]) -> list[dict]:
    """Competition ranking (1, 2, 2, 4) by xp descending."""
    entries.sort(key=lambda e: (-e["xp"], e["user_id"]))
    prev_xp, prev_rank = None, 0
    for i, e in enumerate(entries, start=1):
        if e["xp"] != prev_xp:
            prev_rank, prev_xp = i, e["xp"]
        e["rank"] = prev_rank
    return entries


async def leaderboard(course_code: str, period: str, viewer_id: str) -> dict:
    db = await get_db()
    if period == "week":
        rows = await db.query(
            "SELECT user_id, math::sum(points) AS xp FROM reward_event "
            "WHERE course_code = $cc AND created_at >= $start GROUP BY user_id",
            {"cc": course_code, "start": week_start_utc()},
        ) or []
    else:
        rows = await db.query(
            "SELECT user_id, xp_total AS xp FROM student_reward WHERE course_code = $cc",
            {"cc": course_code},
        ) or []
    entries = _rank([{"user_id": r["user_id"], "xp": int(r.get("xp") or 0)} for r in rows if (r.get("xp") or 0) > 0])
    top = entries[:LEADERBOARD_SIZE]
    me = next((e for e in entries if e["user_id"] == viewer_id), None)
    ids = list({e["user_id"] for e in top} | ({me["user_id"]} if me else set()))
    users = (await db.query("SELECT email, name FROM user WHERE email IN $ids", {"ids": ids}) or []) if ids else []
    by_email = {u.get("email"): u for u in users}

    def _public(e: dict) -> dict:
        return {
            "rank": e["rank"], "display_name": display_name(by_email.get(e["user_id"]), e["user_id"]),
            "xp": e["xp"], "is_me": e["user_id"] == viewer_id,
        }

    return {
        "course_code": course_code,
        "period": period,
        "week_start": week_start_utc().isoformat() if period == "week" else None,
        "entries": [_public(e) for e in top],
        "me": _public(me) if me else None,
        "participants": len(entries),
    }


async def recent_events(user_id: str, course_code: str, limit: int = 10) -> list[dict]:
    db = await get_db()
    rows = await db.query(
        "SELECT kind, points, source_type, created_at FROM reward_event "
        "WHERE user_id = $uid AND course_code = $cc ORDER BY created_at DESC LIMIT $n",
        {"uid": user_id, "cc": course_code, "n": limit},
    ) or []
    return [
        {"kind": r.get("kind"), "points": r.get("points"), "source_type": r.get("source_type"),
         "created_at": r.get("created_at")}
        for r in rows
    ]
