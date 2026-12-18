import asyncio
import logging
import os

from celery import Celery, signals
from celery.schedules import crontab

from app.config import settings
from app.logging_middleware import request_id_var

logger = logging.getLogger(__name__)

celery_app = Celery("adaptive_learner")

_worker_loop = asyncio.new_event_loop()
asyncio.set_event_loop(_worker_loop)
celery_app.config_from_object({
    "broker_url": os.environ.get("CELERY_BROKER_URL", "redis://redis:6379/0"),
    "result_backend": os.environ.get("CELERY_RESULT_BACKEND", "redis://redis:6379/0"),
    "task_serializer": "json",
    "result_serializer": "json",
    "accept_content": ["json"],
    "result_expires": 3600,
    "task_track_started": True,
    "task_acks_late": True,
    "worker_prefetch_multiplier": 1,
    "beat_schedule": {
        "nightly-spaced-repetition": {
            "task": "app.tasks.nightly_scheduler_task",
            "schedule": crontab(hour=2, minute=0),
        },
        "reap-stale-staging": {
            "task": "app.tasks.reap_staging_task",
            "schedule": crontab(minute=17),
        },
    },
})


@signals.before_task_publish.connect
def propagate_request_id(headers, **kwargs):
    rid = request_id_var.get()
    if rid:
        headers["request_id"] = rid


@signals.task_prerun.connect
def restore_request_id(task, **kwargs):
    headers = getattr(task.request, "headers", {}) or {}
    rid = headers.get("request_id", "")
    if rid:
        request_id_var.set(rid)


def _remove_upload(filepath: str) -> None:
    """Delete a file, but only one that lives in STORAGE_DIR."""
    from pathlib import Path

    if not filepath:
        return
    path = Path(filepath).resolve()
    if path.is_relative_to(Path(settings.STORAGE_DIR).resolve()) and path.is_file():
        path.unlink(missing_ok=True)


async def _remove_if_unreferenced(file_path: str) -> None:
    from app.db import get_db

    db = await get_db()
    rows = await db.query("SELECT id FROM document WHERE file_path = $fp LIMIT 1", {"fp": file_path}) or []
    if not rows:
        _remove_upload(file_path)


def _persist_outcome(task_id: str, status: str, *, result=None, error: str | None = None) -> None:
    """Save the terminal state so it outlives Celery's result_expires."""
    from app.task_registry import finish_task

    try:
        _worker_loop.run_until_complete(finish_task(task_id, status, result=result, error=error))
    except Exception:
        logger.exception("Could not persist outcome of task %s", task_id)


def _progress_reporter(task):
    """Build the progress callback passed into ingestion.

    Each update becomes a Celery PROGRESS state ``{stage, done, total, percent,
    message, ...}``. ``percent`` may be passed explicitly (weighted stages) or is
    derived from done/total; it never goes backwards, so the UI bar is monotonic.
    """
    last = {"percent": 0}

    def report(stage: str, done: int, total: int, *, message: str = "", percent: int | None = None, **extra) -> None:
        if percent is None:
            percent = int(done * 100 / total) if total else last["percent"]
        percent = max(last["percent"], min(100, int(percent)))
        last["percent"] = percent
        task.update_state(state="PROGRESS", meta={
            "stage": stage, "done": done, "total": total,
            "percent": percent, "message": message, **extra,
        })

    return report


@signals.task_revoked.connect
def cleanup_revoked_upload(request=None, **kwargs):
    """A queued ingestion that was cancelled never runs, so drop its upload here."""
    if request is None or request.task not in (ingest_pdf_task.name, ingest_curriculum_task.name):
        return
    _remove_upload((request.kwargs or {}).get("filepath", ""))


# Ingestion tasks do not retry automatically: a failure is terminal, and the
# upload is kept until then. With acks_late a task interrupted by a worker crash
# is redelivered and finds its upload still in place.
@celery_app.task(bind=True)
def ingest_pdf_task(self, course_code: str, document_title: str, filepath: str, topic: str = "", metadata: dict | None = None) -> dict:
    import shutil
    from pathlib import Path

    from app.rag import RAGPipeline, calculate_file_hash

    pdfs_dir = Path(settings.STORAGE_DIR) / "pdfs" / course_code
    pdfs_dir.mkdir(parents=True, exist_ok=True)

    content_hash = calculate_file_hash(filepath)
    doc_id = content_hash[:16]
    permanent_path = pdfs_dir / f"{doc_id}.pdf"
    file_url = f"/pdfs/{course_code}/{doc_id}.pdf"
    file_size = os.path.getsize(filepath)

    # Copy rather than move: the upload stays put until the task reaches a final outcome.
    created_permanent = not permanent_path.exists()
    if created_permanent:
        shutil.copyfile(filepath, str(permanent_path))

    _progress = _progress_reporter(self)

    try:
        _progress("extracting", 0, 1, message="Extracting pages…", percent=0)
        rag = RAGPipeline()
        result = _worker_loop.run_until_complete(rag.ingest_pdf(
            course_code=course_code,
            document_title=document_title,
            filepath=str(permanent_path),
            topic=topic,
            metadata=metadata,
            file_size=file_size,
            file_url=file_url,
            progress_cb=_progress,
        ))
        result["doc_id"] = doc_id
    except Exception as exc:
        if created_permanent:
            try:
                _worker_loop.run_until_complete(_remove_if_unreferenced(str(permanent_path)))
            except Exception:
                logger.exception("Could not clean up %s after failed ingestion", permanent_path)
        _persist_outcome(self.request.id, "FAILURE", error=str(exc))
        raise
    finally:
        _remove_upload(filepath)
    _persist_outcome(self.request.id, "SUCCESS", result=result)
    return result


@celery_app.task(bind=True)
def ingest_curriculum_task(self, course_code: str, document_title: str, filepath: str, topic: str = "") -> dict:
    from app.curriculum import CurriculumManager
    cm = CurriculumManager()
    try:
        result = _worker_loop.run_until_complete(cm.ingest_curriculum(
            course_code=course_code,
            document_title=document_title,
            filepath=filepath,
            topic=topic,
            progress_cb=_progress_reporter(self),
        ))
    except Exception as exc:
        _persist_outcome(self.request.id, "FAILURE", error=str(exc))
        raise
    finally:
        _remove_upload(filepath)
    _persist_outcome(self.request.id, "SUCCESS", result=result)
    return result


@celery_app.task(name="app.tasks.nightly_scheduler_task")
def nightly_scheduler_task() -> dict:
    from app.scheduler import run_nightly_scheduler
    _worker_loop.run_until_complete(run_nightly_scheduler())
    return {"status": "ok"}




@celery_app.task(name="app.tasks.reap_staging_task")
def reap_staging_task() -> dict:
    """Remove ``~staging~`` chunks left by an ingest whose worker was killed."""
    from app.rag import reap_stale_staging
    reaped = _worker_loop.run_until_complete(reap_stale_staging())
    return {"reaped": reaped}


@signals.worker_ready.connect
def reap_staging_on_startup(sender=None, **kwargs):
    # Enqueue rather than run inline: worker_ready fires in the parent process,
    # and a DB connection opened there would be shared with forked children.
    try:
        reap_staging_task.delay()
    except Exception:
        logger.exception("Could not enqueue the staging reaper at worker startup")
