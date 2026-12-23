import time

from fastapi import APIRouter, Depends, HTTPException

from app import task_registry
from app.auth import get_current_user_from_request, require_role
from app.scheduler import run_nightly_scheduler
from app.tasks import celery_app

router = APIRouter()

# Celery forgets a task's state after this long and reports it as PENDING again.
RESULT_EXPIRES_SECONDS = int(celery_app.conf.result_expires or 3600)


async def _owned_task(task_id: str, user: dict) -> dict:
    record = await task_registry.get_task(task_id)
    # Same 404 for "missing" and "not yours", so task ids cannot be probed.
    if not task_registry.can_access(user, record):
        raise HTTPException(404, "Task not found")
    return record


@router.get("/tasks/{task_id}")
async def get_task_status(task_id: str, user=Depends(get_current_user_from_request)):
    record = await _owned_task(task_id, user)
    if record.get("status") in task_registry.TERMINAL_STATES:
        # The outcome the worker persisted is final. Celery may have expired the result, or
        # still show the last state it saw (RETRY for a task cancelled during its backoff).
        return {
            "task_id": task_id,
            "status": record["status"],
            "result": record.get("result") if record["status"] == "SUCCESS" else None,
            "error": record.get("error"),
            "progress": None,
        }

    result = celery_app.AsyncResult(task_id)
    state = result.state
    if state == "PENDING" and time.time() - float(record.get("created_at") or 0) > RESULT_EXPIRES_SECONDS:
        return {
            "task_id": task_id,
            "status": "EXPIRED",
            "result": None,
            "error": "Task status is no longer available",
            "progress": None,
        }
    if state == "RETRY":
        # Transient failure; the worker re-runs the task after a backoff.
        return {
            "task_id": task_id,
            "status": state,
            "result": None,
            "error": None,
            "progress": {
                "stage": "retrying", "done": 0, "total": 0, "percent": 0,
                "message": record.get("retry_message") or "Temporary error; retrying shortly…",
            },
        }
    return {
        "task_id": task_id,
        "status": state,
        "result": result.result if result.successful() else None,
        "error": str(result.result) if result.failed() else None,
        "progress": result.info if state == "PROGRESS" and isinstance(result.info, dict) else None,
    }


@router.delete("/tasks/{task_id}")
async def revoke_task(task_id: str, user=Depends(require_role("faculty", "admin"))):
    record = await _owned_task(task_id, user)
    if record.get("status") in task_registry.TERMINAL_STATES:
        return {"task_id": task_id, "status": record["status"]}
    state = celery_app.AsyncResult(task_id).state
    if state in ("STARTED", "PROGRESS"):
        # Killing a worker mid-write would leave partial chunks and files behind.
        raise HTTPException(409, "Task is already running and cannot be cancelled")
    if state in ("SUCCESS", "FAILURE"):
        return {"task_id": task_id, "status": state}
    # Cooperative revoke: the worker discards the queued task before it starts,
    # and its task_revoked handler removes the uploaded file.
    celery_app.control.revoke(task_id)
    # Conditional write: if the worker finished in the meantime, its outcome stands.
    status = await task_registry.revoke_if_pending(task_id, error="Cancelled")
    return {"task_id": task_id, "status": status or "REVOKED"}


@router.post("/scheduler/run")
async def trigger_scheduler(_=Depends(require_role("admin"))):
    await run_nightly_scheduler()
    return {"status": "scheduler ran"}
