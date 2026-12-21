"""Append-only learning event log for the pilot study (#98).

One row per meaningful learner action: quiz question answered and quiz graded, flashcard card
reviewed and set studied, tutor question asked, answer rated, reward awarded, assessment
submitted, consent changed. Chat turns also live in query_log with their full trace, and each
LLM request in llm_call (app.llm_calls). Rows carry the server's timestamp, never the client's.
Logging must never break the user's request, so failures are swallowed.
"""
import logging
from typing import Any

from app.db import get_db

logger = logging.getLogger(__name__)


async def log_event(student_id: str, course_code: str | None, event_type: str,
                    payload: dict[str, Any] | None = None) -> str | None:
    """Write one learning_event row. Returns its record id, or None when nothing was written."""
    if not student_id:
        return None
    try:
        db = await get_db()
        rows = await db.query(
            "CREATE learning_event CONTENT { student_id: $sid, course_code: $cc, event_type: $t, payload: $p, "
            "timestamp: time::now() } RETURN id",
            {"sid": student_id, "cc": course_code or "", "t": event_type, "p": payload or {}},
        )
        if isinstance(rows, list):
            rows = rows[0] if rows else None
        return str(rows["id"]) if isinstance(rows, dict) and rows.get("id") is not None else None
    except Exception as e:
        logger.warning("learning_event %s not logged: %s", event_type, e)
        return None
