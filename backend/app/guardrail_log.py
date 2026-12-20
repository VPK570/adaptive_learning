"""Guardrail monitoring (layer L7).

Every scope decision is stored on ``query_log`` (``scope``, ``scope_layer``, ``out_of_scope``
and the full decision in ``trace.scope``) by the chat router. This module counts repeated
off-subject attempts and serves the faculty read-only guardrail log. Nothing here blocks a
student; the counts are for faculty and the operator logs.
"""
import logging
from typing import Any

from app.db import get_db

logger = logging.getLogger(__name__)

REPEAT_WARN_AT = 3


async def count_off_subject(student_id: str, course_code: str) -> int:
    """Off-subject refusals already logged for this student in this course."""
    if not student_id:
        return 0
    try:
        db = await get_db()
        rows = await db.query(
            "SELECT count() AS c FROM query_log WHERE user_id = $u AND course_code = $c "
            "AND scope = 'off_subject' GROUP ALL",
            {"u": student_id, "c": course_code},
        ) or []
        return int(rows[0].get("c", 0)) if rows else 0
    except Exception as e:
        logger.warning("[guardrail_log] count failed: %s", e)
        return 0


def log_decision(course_code: str, student_id: str | None, scope: str, layer: str, reason: str,
                 attempts: int | None = None) -> None:
    level = logging.WARNING if scope == "off_subject" else logging.INFO
    logger.log(level, "SCOPE course=%s student=%s scope=%s layer=%s attempts=%s reason=%s",
               course_code, student_id or "-", scope, layer, attempts if attempts is not None else "-", reason)
    if attempts is not None and attempts >= REPEAT_WARN_AT and scope == "off_subject":
        logger.warning("SCOPE_REPEAT course=%s student=%s off_subject_attempts=%d", course_code, student_id, attempts)


async def guardrail_log(course_code: str, limit: int = 200) -> dict[str, Any]:
    """Refused and out-of-scope (incl. labeled general-knowledge) questions for one course."""
    db = await get_db()
    rows = await db.query(
        "SELECT user_id, question, response_preview, scope, scope_layer, out_of_scope, topic, "
        "trace.scope.reason AS reason, timestamp FROM query_log "
        "WHERE course_code = $c AND (out_of_scope = true OR scope IN ['off_subject', 'on_subject_unsupported']) "
        "ORDER BY timestamp DESC LIMIT $n",
        {"c": course_code, "n": max(1, min(int(limit), 1000))},
    ) or []
    counts = await db.query(
        "SELECT user_id, count() AS off_subject FROM query_log "
        "WHERE course_code = $c AND scope = 'off_subject' GROUP BY user_id",
        {"c": course_code},
    ) or []
    entries = [{
        "student": r.get("user_id"),
        "question": r.get("question"),
        "response_preview": r.get("response_preview"),
        "scope": r.get("scope") or ("off_subject" if r.get("out_of_scope") else None),
        "layer": r.get("scope_layer"),
        "reason": r.get("reason"),
        "timestamp": str(r.get("timestamp")) if r.get("timestamp") is not None else None,
    } for r in rows]
    per_student = sorted(
        ({"student": c.get("user_id"), "off_subject": int(c.get("off_subject", 0))} for c in counts),
        key=lambda x: -x["off_subject"],
    )
    return {"course_code": course_code, "entries": entries, "per_student": per_student}
