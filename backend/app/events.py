"""Append-only learning event log for the pilot study.

One row per meaningful learner action (quiz graded, flashcards studied, review done,
assessment submitted, answer rated, consent changed). Chat turns live in query_log with
their full trace. Logging must never break the user's request, so failures are swallowed.
"""
import logging
from typing import Any

from app.db import get_db

logger = logging.getLogger(__name__)


async def log_event(student_id: str, course_code: str | None, event_type: str, payload: dict[str, Any] | None = None) -> None:
    if not student_id:
        return
    try:
        db = await get_db()
        await db.query(
            "CREATE learning_event CONTENT { student_id: $sid, course_code: $cc, event_type: $t, payload: $p, timestamp: time::now() }",
            {"sid": student_id, "cc": course_code or "", "t": event_type, "p": payload or {}},
        )
    except Exception as e:
        logger.warning("learning_event %s not logged: %s", event_type, e)
