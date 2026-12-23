"""Context of a graded answer: had the tutor just helped with the topic, and how long did it take?

Recorded only, on `question_log` (migration 0005). An answer given minutes after the tutor explained
the topic says less about what the student knows than an unaided one; storing the raw facts, not a
score, lets that be weighed later in different ways. Holds no chat text.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db import get_db
from app.knowledge_state import _as_dt

logger = logging.getLogger(__name__)

HELP_WINDOW = timedelta(hours=24)
# Turns in which the tutor explained nothing.
_NO_HELP_STRATEGIES = {"refuse_exam", "refuse_off_topic", "conversational"}


async def recent_help(student_id: str, course_code: str, since: datetime | None = None) -> list[dict] | None:
    """The student's tutor turns that explained something, from HELP_WINDOW before `since` (default
    now) on. None if they could not be read, which is not the same as no help."""
    try:
        rows = await (await get_db()).query(
            "SELECT topic, strategy, intent, guard.error AS failed, guard.refused AS refused, timestamp "
            "FROM query_log WHERE user_id = $uid AND course_code = $cc "
            "AND timestamp >= $from AND out_of_scope != true",
            {"uid": student_id, "cc": course_code,
             "from": (since or datetime.now(timezone.utc)) - HELP_WINDOW},
        ) or []
    except Exception as e:
        logger.warning("tutor help not read: %s", e)
        return None
    return [r for r in rows if r.get("strategy") not in _NO_HELP_STRATEGIES and r.get("intent") != "meta"
            and not r.get("failed") and not r.get("refused")]


def help_before(turns: list[dict] | None, topic: str, at: datetime) -> dict[str, Any]:
    """Tutor help in the HELP_WINDOW before `at`, on this topic and on anything in the course. Pure."""
    if turns is None:
        return {"help_known": False}
    wanted = topic.strip().lower()
    earlier = [(ts, t) for t in turns if (ts := _as_dt(t.get("timestamp"))) and at - HELP_WINDOW <= ts <= at]
    same = [(ts, t) for ts, t in earlier if str(t.get("topic") or "").strip().lower() == wanted]

    def minutes(found: list) -> float | None:
        return round((at - max(ts for ts, _ in found)).total_seconds() / 60, 1) if found else None

    return {
        "help_known": True,
        "topic_help_count": len(same),
        "topic_help_minutes": minutes(same),
        "topic_help_strategy": max(same, key=lambda x: x[0])[1].get("strategy") if same else None,
        "course_help_count": len(earlier),
        "course_help_minutes": minutes(earlier),
    }


async def quiz_answers(student_id: str, draft_id: str) -> dict[int, dict]:
    """When each question of a draft was answered and how long it took, by index. Questions never
    sent to /quiz/answer are absent."""
    try:
        rows = await (await get_db()).query(
            "SELECT payload.q_index AS i, payload.latency_ms AS latency_ms, timestamp FROM learning_event "
            "WHERE student_id = $sid AND event_type = 'quiz_question_answered' AND payload.quiz_id = $qid",
            {"sid": student_id, "qid": draft_id},
        ) or []
    except Exception as e:
        logger.warning("quiz answer times not read: %s", e)
        return {}
    return {int(r["i"]): r for r in rows if r.get("i") is not None}
