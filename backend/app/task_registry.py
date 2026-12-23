"""Durable record of background ingestion tasks.

Celery's result backend only says what a task id is doing; it does not say who
started it, and it forgets results after ``result_expires``. Each enqueued task
gets an ``ingest_task`` row recording its owner and course, and the worker writes
the terminal outcome there, so status checks can enforce ownership and still
answer after Celery has expired the result.
"""
from __future__ import annotations

import time
from typing import Any

from app.db import get_db

TERMINAL_STATES = {"SUCCESS", "FAILURE", "REVOKED"}


async def record_task(task_id: str, *, owner_email: str, course_code: str, kind: str) -> None:
    db = await get_db()
    await db.query(
        "CREATE ingest_task CONTENT {"
        " task_id: $tid, owner_email: $owner, course_code: $code, kind: $kind,"
        " status: 'PENDING', created_at: $now }",
        {"tid": task_id, "owner": owner_email, "code": course_code, "kind": kind, "now": time.time()},
    )


async def get_task(task_id: str) -> dict[str, Any] | None:
    db = await get_db()
    rows = await db.query("SELECT * FROM ingest_task WHERE task_id = $tid LIMIT 1", {"tid": task_id}) or []
    return rows[0] if rows else None


async def finish_task(
    task_id: str, status: str, *, result: Any = None, error: str | None = None, files_kept: bool = False,
) -> None:
    """Record the outcome, unless the task already has one: a worker that finishes just after a
    cancel must not turn REVOKED into SUCCESS or FAILURE (#157).

    ``files_kept``: the task failed without cleaning up its upload (its retry could not be queued).
    """
    db = await get_db()
    await db.query(
        "UPDATE ingest_task MERGE {"
        " status: $status, result: $result, error: $error, files_kept: $kept, finished_at: $now }"
        " WHERE task_id = $tid AND status NOT IN $terminal",
        {"tid": task_id, "status": status, "result": result, "error": error, "kept": files_kept,
         "now": time.time(), "terminal": sorted(TERMINAL_STATES)},
    )


async def mark_retrying(task_id: str, message: str) -> None:
    """Record that a transient failure is being retried (not a terminal state)."""
    db = await get_db()
    await db.query(
        "UPDATE ingest_task MERGE { status: 'RETRYING', retry_message: $msg, retried_at: $now }"
        " WHERE task_id = $tid AND status NOT IN $terminal",
        {"tid": task_id, "msg": message, "now": time.time(), "terminal": sorted(TERMINAL_STATES)},
    )


async def revoke_if_pending(task_id: str, *, error: str = "Cancelled") -> str | None:
    """Mark a task REVOKED unless it already reached a terminal state.

    One conditional UPDATE, so a worker that persisted SUCCESS/FAILURE between the
    caller's status check and this write is never overwritten. Returns the status
    the record holds afterwards (None if there is no record).
    """
    db = await get_db()
    await db.query(
        "UPDATE ingest_task MERGE { status: 'REVOKED', error: $error, finished_at: $now }"
        " WHERE task_id = $tid AND status NOT IN $terminal",
        {"tid": task_id, "error": error, "now": time.time(), "terminal": sorted(TERMINAL_STATES)},
    )
    record = await get_task(task_id)
    return record.get("status") if record else None


def can_access(user: dict[str, Any], record: dict[str, Any] | None) -> bool:
    if record is None:
        return False
    if user.get("role") == "admin":
        return True
    return bool(user.get("email")) and record.get("owner_email") == user.get("email")
