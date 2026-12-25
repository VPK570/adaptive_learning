"""XP, streaks, badges and leaderboards (#99).

Rewards are a side channel: they never gate content, nothing is ever taken away, and a broken
streak just restarts. Rewards are always on and only students earn them. XP is awarded on the
server only, from server-graded data, and every award goes through `award()`:

- Idempotent: an award is keyed by (user, course, source_type, source_id, kind) under a unique
  index, so a retried or replayed request never pays twice. Callers pick keys that also stop
  farming: a quiz question pays once ever (keyed by its text), a flashcard once per card per UTC
  day, a tutor question once per question text per UTC day, a roadmap step once ever.
- Capped: at most DAILY_CAP XP per user per course per UTC day, with smaller sub-caps for chat
  and flashcards. Streak bonuses are on top of the cap. An award cut to 0 by a cap still writes its
  reward_event (points 0), so the source is used up: a capped quiz question doesn't pay on a later
  day. Anything that counts XP-earning events filters on points > 0. Activity-only awards
  (points=0 asked for) write no reward_event, so they can repeat.

Concurrency: the per-course rollup row (`student_reward`) carries a `rev` counter. An award reads
the row, computes the new totals, then commits the reward_event and the rollup update in one
transaction that only applies if `rev` is unchanged; on a conflict it re-reads and retries. A
duplicate source hits the unique index and aborts the whole transaction.
"""
import asyncio
import hashlib
import logging
import random
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.config import settings
from app.db import get_db
from app.events import log_event
from app.knowledge_state import KnowledgeStateManager, topic_mastery

logger = logging.getLogger(__name__)

DAILY_CAP = 200          # XP per user per course per UTC day (streak bonuses excluded)
QUIZ_XP_PER_BLOOM = 5    # correct quiz answer: 5 x Bloom level, once per question
FLASHCARD_XP = 1         # per card per UTC day
FLASHCARD_DAILY_CAP = 50
CHAT_XP = 2              # per distinct on-subject tutor question per UTC day
CHAT_DAILY_CAP = 10
# Finishing a step of the roadmap (#210), whatever the score. Cards and answers pay by themselves while the
# student works through them, so those steps add little; reading pays nothing else.
STEP_XP = {"read": 10, "flashcards": 5, "quiz": 5, "module_test": 20}
STREAK_BONUSES = {3: 10, 7: 25, 14: 50, 30: 100}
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

# Which badges can change after an award of a given kind. Streak/level badges are checked on
# every award because any activity can move them.
_BADGES_BY_KIND = {
    "quiz_correct": ("topic_mastered",),
    "quiz_completed": ("first_quiz", "quiz_10", "perfect_quiz", "topic_mastered"),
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


def item_key(text: str) -> str:
    """Stable id for a question/card, derived from its normalized text."""
    norm = " ".join((text or "").lower().split())
    return hashlib.sha1(norm.encode()).hexdigest()[:16]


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
    if row["last_active_date"] in (today.isoformat(), (today - timedelta(days=1)).isoformat()):
        return int(row.get("streak_days") or 0)
    return 0


def quiz_points(bloom_level: Any) -> int:
    try:
        bloom = int(bloom_level)
    except (TypeError, ValueError):
        bloom = 1
    return QUIZ_XP_PER_BLOOM * (bloom if 1 <= bloom <= 6 else 1)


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
    """Errors of every statement of a query_raw() reply; empty only if all of them succeeded.

    db.query() is no use for a transaction: it checks the first statement (BEGIN) only, so a
    rolled-back award would look committed."""
    if isinstance(raw, dict) and raw.get("error"):
        return [str(raw["error"])]
    results = raw.get("result") if isinstance(raw, dict) else None
    if not isinstance(results, list) or not results:
        return [f"unexpected response from database: {raw!r}"]
    return [str(r.get("result") if isinstance(r, dict) else r) for r in results
            if not isinstance(r, dict) or r.get("status") != "OK"]


def plan_award(row: dict, kind: str, points: int, cap_exempt: bool, today: date) -> dict:
    """Pure: how much of `points` can be granted today and what the rollup becomes."""
    day = today.isoformat()
    same_day = row.get("xp_day") == day
    xp_today = int(row.get("xp_today") or 0) if same_day else 0
    chat_today = int(row.get("chat_xp_today") or 0) if same_day else 0
    cards_today = int(row.get("flashcard_xp_today") or 0) if same_day else 0
    wanted = max(0, int(points))
    grant = wanted
    if not cap_exempt:
        grant = min(grant, max(0, DAILY_CAP - xp_today))
        if kind == "chat_question":
            grant = min(grant, max(0, CHAT_DAILY_CAP - chat_today))
        elif kind == "flashcard_review":
            grant = min(grant, max(0, FLASHCARD_DAILY_CAP - cards_today))
    last = row.get("last_active_date")
    if last == day:
        streak = int(row.get("streak_days") or 0) or 1
    elif last == (today - timedelta(days=1)).isoformat():
        streak = int(row.get("streak_days") or 0) + 1
    else:
        streak = 1
    return {
        "grant": grant,
        "capped": grant < wanted,
        "new_day": last != day,
        "streak": streak,
        "xp_today": xp_today + (0 if cap_exempt else grant),
        "chat_xp_today": chat_today + (grant if kind == "chat_question" else 0),
        "flashcard_xp_today": cards_today + (grant if kind == "flashcard_review" else 0),
    }


async def _commit(user_id: str, course_code: str, kind: str, source_type: str, source_id: str,
                  row: dict, plan: dict, today: date) -> tuple[str, dict | None]:
    """Apply one award. Returns ("ok", row_after), ("duplicate", None) or ("conflict", None)."""
    db = await get_db()
    statements = ["BEGIN TRANSACTION;"]
    if plan["grant"] > 0 or plan["capped"]:
        # A capped award (0 granted) is recorded too, so its source can't pay later.
        statements.append("CREATE reward_event CONTENT $ev;")
    statements += [
        "LET $after = (UPDATE type::record('student_reward', $key) SET "
        "xp_total = xp_total + $grant, xp_day = $day, xp_today = $xp_today, chat_xp_today = $chat_today, "
        "flashcard_xp_today = $cards_today, streak_days = $streak, "
        "best_streak = math::max([best_streak, $streak]), last_active_date = $day, "
        "rev = rev + 1, updated_at = time::now() WHERE rev = $rev RETURN AFTER);",
        "IF array::len($after) = 0 { THROW 'reward_conflict' };",
        "RETURN $after[0];",
        "COMMIT TRANSACTION;",
    ]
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
        "cards_today": plan["flashcard_xp_today"],
        "streak": plan["streak"],
        "rev": int(row.get("rev") or 0),
    }
    raw = await db.query_raw(" ".join(statements), params)
    errors = _statement_errors(raw)
    if not errors:
        results = raw["result"]
        after = next((r.get("result") for r in reversed(results) if isinstance(r.get("result"), dict)), None)
        return "ok", after
    joined = " | ".join(errors)
    if "reward_event_source_uniq" in joined or "already contains" in joined:
        return "duplicate", None
    if _is_conflict(joined) or "reward_conflict" in joined:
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
    if not user_id:
        return None
    try:
        today = today_utc()
        for attempt in range(_MAX_RETRIES):
            try:
                row = await _ensure_rollup(user_id, course_code)
                plan = plan_award(row, kind, points, cap_exempt, today)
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
            # Bounded: the caller's request goes on without a reward summary (no XP, no streak
            # update for this action); the student can earn it again on the next action.
            logger.warning(
                "reward award gave up after %d conflicting attempts, nothing recorded "
                "(user=%s, course=%s, kind=%s, points=%s, source=%s:%s)",
                _MAX_RETRIES, user_id, course_code, kind, points, source_type or kind, source_id or "",
            )
            return None

        gained = plan["grant"]
        if gained:
            await log_event(user_id, course_code, "reward_awarded", {
                "kind": kind, "points": gained, "source_type": source_type or kind,
                "source_id": source_id, "capped": plan["capped"],
            })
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


async def award_step(user_email: str, course_code: str, step: str, of: str) -> dict | None:
    """XP for finishing a step (a key of STEP_XP) of `of`: the id of the unit, or of the module test. It pays
    once per student, however often and from wherever this is called, and counts for the streak.

    Call it *before* storing that the step is finished. A request that is cut short in between is then made
    up for by the next one, which pays nothing twice. None when there is nothing to tell the student."""
    summary = await award({"email": user_email, "role": "student"}, course_code, "step_finished", STEP_XP[step],
                          "roadmap_step", f"{of}|{step}")
    return {**summary, "step": step} if summary and not summary["duplicate"] else None


def merge_summaries(a: dict | None, b: dict | None) -> dict | None:
    """Add up the summaries of several awards made for one request."""
    if not a:
        return b
    if not b:
        return a
    return {**b, "xp_awarded": a["xp_awarded"] + b["xp_awarded"],
            "new_badges": a["new_badges"] + b["new_badges"], "capped": a["capped"] or b["capped"],
            "duplicate": a["duplicate"] and b["duplicate"]}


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


async def _badge_progress(code: str, user_id: str, course_code: str, row: dict) -> tuple[int, int] | None:
    """(how far, how far to go) for a badge, or None for one that is won in a single go."""
    p = {"uid": user_id, "cc": course_code}
    if code in ("streak_7", "streak_30"):
        return int(row.get("streak_days") or 0), 7 if code == "streak_7" else 30
    if code == "level_5":
        return int(row.get("xp_total") or 0), LEVEL_THRESHOLDS[4]
    if code in ("first_quiz", "quiz_10"):
        # First attempts only: retakes don't count toward quiz badges. A retake has retake_of
        # set; older retakes (before retakes used drafts) carry a `quiz:` draft_id instead.
        # A quiz saved with every question blank wasn't taken.
        n = await _count(
            "SELECT count() AS n FROM quiz WHERE user_id = $uid AND course_code = $cc AND retake_of = NONE "
            "AND string::starts_with(draft_id ?? '', 'quiz_draft:') "
            "AND array::len((questions ?? [])[WHERE user_answer_index >= 0]) > 0 GROUP ALL", p,
        )
        return n, 1 if code == "first_quiz" else 10
    if code == "flashcards_50":
        # Card-days that earned XP, so re-reviewing one card can't fill the badge.
        n = await _count(
            "SELECT count() AS n FROM reward_event WHERE user_id = $uid AND course_code = $cc "
            "AND kind = 'flashcard_review' AND points > 0 GROUP ALL", p,
        )
        return n, 50
    if code in ("course_explorer", "curious_mind"):
        db = await get_db()
        rows = await db.query(
            "SELECT payload.topic AS topic, payload.question_key AS qk FROM learning_event "
            "WHERE student_id = $uid AND course_code = $cc AND event_type = 'chat_question' "
            "AND payload.eligible = true", p,
        ) or []
        if code == "curious_mind":
            return len({r.get("qk") for r in rows if r.get("qk")}), 25
        return len({str(r.get("topic")).lower() for r in rows if r.get("topic") not in (None, "", "general")}), 5
    return None


async def _badge_met(code: str, user_id: str, course_code: str, row: dict, ctx: dict) -> bool:
    if code == "perfect_quiz":
        return bool(ctx.get("perfect_quiz"))
    if code == "topic_mastered":
        ks = KnowledgeStateManager()
        topics = topic_mastery(await ks.get_student_course_states(user_id, course_code),
                               forget_scale=await ks.get_forget_scale(user_id))
        return any(t["mastery"] >= settings.MASTERY_THRESHOLD and t["attempts"] >= 3 for t in topics.values())
    progress = await _badge_progress(code, user_id, course_code, row)
    return progress is not None and progress[0] >= progress[1]


async def badge_progress(user_id: str, course_code: str, earned: dict[str, Any]) -> dict[str, dict[str, int]]:
    """Badge -> {current, target} for the ones not earned yet that are reached step by step."""
    row = await get_rollup(user_id, course_code) or {}
    row = {**row, "streak_days": current_streak(row)}  # a broken streak starts again from 0
    out = {}
    for code in BADGES:
        progress = None if code in earned else await _badge_progress(code, user_id, course_code, row)
        if progress and progress[1] > 1:
            out[code] = {"current": min(progress), "target": progress[1]}
    return out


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
            await log_event(user_id, course_code, "reward_awarded", {"kind": "badge", "badge_code": code})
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


def anonymous_name(stable_id: str) -> str:
    """'Student 1234' from a hash of the account's opaque id (never from the email)."""
    digest = hashlib.sha256(f"leaderboard:{stable_id}".encode()).hexdigest()
    return f"Student {int(digest[:8], 16) % 10000:04d}"


def display_name(user_row: dict) -> str:
    """The name the student goes by on the leaderboard.

    Accounts created without a name store the email's local part as their name
    (auth._create_user), so a name that is, contains or equals part of the email is not
    shown: the student gets a non-identifying 'Student NNNN' instead."""
    row = user_row
    name = " ".join(str(row.get("name") or "").split())
    email = str(row.get("email") or "").strip().lower()
    local = email.split("@", 1)[0]
    lowered = name.lower()
    if name and "@" not in name and lowered != local and lowered != email:
        return name[:60]
    # user_id is the account's random UUID (auth._create_user); the record id is the fallback.
    return anonymous_name(str(row.get("user_id") or row.get("id") or ""))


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
    """Top LEADERBOARD_SIZE students by XP. Entries carry only rank, display name, XP and an
    is_me flag: no email, user id or anything derived from them."""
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
    users = (await db.query(
        "SELECT id, email, name, user_id FROM user WHERE email IN $ids", {"ids": ids}
    ) or []) if ids else []
    by_email = {u.get("email"): u for u in users}

    def _public(e: dict) -> dict:
        user_row = by_email.get(e["user_id"])
        return {
            "rank": e["rank"], "display_name": display_name(user_row) if user_row else "Former student",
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
        "WHERE user_id = $uid AND course_code = $cc AND points > 0 ORDER BY created_at DESC LIMIT $n",
        {"uid": user_id, "cc": course_code, "n": limit},
    ) or []
    return [
        {"kind": r.get("kind"), "points": r.get("points"), "source_type": r.get("source_type"),
         "created_at": r.get("created_at")}
        for r in rows
    ]
