"""Append-only learning event log for the pilot study (#98).

One row per meaningful learner action: quiz question answered and quiz graded, flashcard card
reviewed and set studied, tutor question asked, answer rated, reward awarded, assessment
submitted, consent changed. Chat turns also live in query_log with their full trace, and each
LLM request in llm_call (app.llm_calls). Rows carry the server's timestamp, never the client's.
Logging must never break the user's request, so failures are swallowed.
"""
import asyncio
import hashlib
import logging
import random
from typing import Any

from surrealdb.errors import AlreadyExistsError

from app.db import get_db

logger = logging.getLogger(__name__)

_ONCE_ATTEMPTS = 10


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


async def log_event_once(student_id: str, course_code: str | None, event_type: str, key: str,
                         payload: dict[str, Any] | None = None) -> bool:
    """Write one learning_event row at most once per `key`, race-free.

    The row's record id is derived from (event_type, student, key), so of two concurrent writers
    exactly one CREATE succeeds. Returns False if the row already exists. A write conflict (two
    CREATEs of the same id at once) is retried until one of those two answers. Any other failure
    is logged and returns True: like log_event, logging must not block the action it describes."""
    if not student_id:
        return True
    rid = "k" + hashlib.sha256(f"{event_type}|{student_id}|{key}".encode()).hexdigest()[:40]
    params = {"rid": rid, "sid": student_id, "cc": course_code or "", "t": event_type, "p": payload or {}}
    for attempt in range(_ONCE_ATTEMPTS):
        try:
            db = await get_db()
            await db.query(
                "CREATE type::record('learning_event', $rid) CONTENT { student_id: $sid, course_code: $cc, "
                "event_type: $t, payload: $p, timestamp: time::now() } RETURN NONE",
                params,
            )
            return True
        except AlreadyExistsError:
            return False
        except Exception as e:
            if "conflict" in str(e).lower() and attempt + 1 < _ONCE_ATTEMPTS:
                await asyncio.sleep(random.uniform(0.002, 0.01) * (attempt + 1))
                continue
            logger.warning("learning_event %s not logged: %s", event_type, e)
            return True
    return True
