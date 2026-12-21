import asyncio
import logging
import os
import random
import time

import httpx
from celery import Celery, signals
from celery.beat import PersistentScheduler
from celery.exceptions import Retry
from celery.schedules import crontab

from app.config import settings
from app.logging_middleware import configure_logging, request_id_var
from app.observability import BEAT_HEARTBEAT_KEY, CELERY_TASKS_KEY, WORKER_HEARTBEAT_KEY

logger = logging.getLogger(__name__)

celery_app = Celery("adaptive_learner")

HEARTBEAT_INTERVAL_S = 30
_HEARTBEAT_TASK = "app.tasks.heartbeat_task"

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
        # End-to-end liveness: beat schedules it, a worker must consume it (#123).
        "worker-heartbeat": {
            "task": "app.tasks.heartbeat_task",
            "schedule": HEARTBEAT_INTERVAL_S,
            "options": {"expires": HEARTBEAT_INTERVAL_S - 5},
        },
    },
    "beat_scheduler": "app.tasks:HeartbeatScheduler",
    "beat_max_loop_interval": HEARTBEAT_INTERVAL_S,
})


@signals.before_task_publish.connect
def propagate_request_id(headers, **kwargs):
    rid = request_id_var.get()
    if rid:
        headers["request_id"] = rid


@signals.setup_logging.connect
def setup_celery_logging(**kwargs):
    # Same format as the API (LOG_FORMAT text/json) with request_id on every line.
    configure_logging(settings.LOG_FORMAT)


@signals.task_prerun.connect
def restore_request_id(task, **kwargs):
    headers = getattr(task.request, "headers", {}) or {}
    rid = getattr(task.request, "request_id", None) or headers.get("request_id", "")
    request_id_var.set(rid or "")


@signals.task_postrun.connect
def clear_request_id(**kwargs):
    request_id_var.set("")


# --- Observability: task outcomes and heartbeats go to Redis, the API exports them ---
_stats_redis = None


def _stats_client():
    global _stats_redis
    if _stats_redis is None:
        import redis

        _stats_redis = redis.from_url(celery_app.conf.broker_url, socket_timeout=2, socket_connect_timeout=2)
    return _stats_redis


def _record_task_outcome(sender, state: str) -> None:
    name = getattr(sender, "name", "") or ""
    if not name or name == _HEARTBEAT_TASK:
        return
    try:
        _stats_client().hincrby(CELERY_TASKS_KEY, f"{name.rsplit('.', 1)[-1]}|{state}", 1)
    except Exception as exc:  # metrics must never break a task
        logger.debug("Could not record task outcome: %s", exc)


@signals.task_success.connect
def _on_task_success(sender=None, **kwargs):
    _record_task_outcome(sender, "success")


@signals.task_failure.connect
def _on_task_failure(sender=None, **kwargs):
    _record_task_outcome(sender, "failure")


@signals.task_retry.connect
def _on_task_retry(sender=None, **kwargs):
    _record_task_outcome(sender, "retry")


@celery_app.task(bind=True, name=_HEARTBEAT_TASK, ignore_result=True)
def heartbeat_task(self) -> None:
    now = time.time()
    client = _stats_client()
    client.hset(WORKER_HEARTBEAT_KEY, self.request.hostname or "unknown", now)
    # Drop workers that have been gone for a day (container hostnames change on recreate).
    for worker, ts in client.hgetall(WORKER_HEARTBEAT_KEY).items():
        if now - float(ts) > 86400:
            client.hdel(WORKER_HEARTBEAT_KEY, worker)


_last_beat_heartbeat = 0.0


def write_beat_heartbeat(path: str | None = None, min_interval: float = 10.0) -> None:
    """Touch the beat heartbeat file (compose healthcheck) and Redis key (metrics)."""
    global _last_beat_heartbeat
    now = time.time()
    if now - _last_beat_heartbeat < min_interval:
        return
    _last_beat_heartbeat = now
    try:
        with open(path or settings.BEAT_HEARTBEAT_FILE, "w") as fh:
            fh.write(str(now))
    except OSError as exc:
        logger.warning("Could not write beat heartbeat file: %s", exc)
    try:
        _stats_client().set(BEAT_HEARTBEAT_KEY, now)
    except Exception as exc:
        logger.debug("Could not write beat heartbeat to Redis: %s", exc)


class HeartbeatScheduler(PersistentScheduler):
    """Default beat scheduler that also records a heartbeat on every tick."""

    def tick(self, *args, **kwargs):
        write_beat_heartbeat()
        return super().tick(*args, **kwargs)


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


def _persist_outcome(
    task_id: str, status: str, *, result=None, error: str | None = None, files_kept: bool = False,
) -> None:
    """Save the terminal state so it outlives Celery's result_expires."""
    from app.task_registry import finish_task

    try:
        _worker_loop.run_until_complete(
            finish_task(task_id, status, result=result, error=error, files_kept=files_kept))
    except Exception:
        logger.exception("Could not persist outcome of task %s", task_id)


# Failed ingestions retry at most this many times, only for transient errors,
# waiting roughly these many seconds (+/-20% jitter) before each retry.
INGEST_MAX_RETRIES = 2
INGEST_RETRY_BACKOFF = (30, 120)


def _transient_types() -> tuple[type[BaseException], ...]:
    from surrealdb.errors import ConnectionUnavailableError
    from websockets.exceptions import ConnectionClosed

    from app.provider_router import ProviderTransientError

    return (
        ProviderTransientError,       # LLM/embedding 429, 5xx, timeouts, keys cooling down
        httpx.TimeoutException,
        httpx.NetworkError,           # connect/read/write errors
        httpx.RemoteProtocolError,    # server dropped the connection mid-response
        asyncio.TimeoutError,         # also covers SurrealDB query timeouts
        ConnectionError,              # SurrealDB reconnect exhausted, sockets reset
        ConnectionUnavailableError,
        ConnectionClosed,             # SurrealDB websocket dropped
    )


def is_transient(exc: BaseException | None) -> bool:
    """True if ``exc`` (or an exception it was raised ``from``) may succeed on retry.

    Bad PDFs, validation errors, missing files and other 4xx-style failures are
    permanent. Only explicit ``raise ... from`` causes are followed, so a permanent
    error raised while handling a transient one stays permanent.
    """
    from app.provider_router import ProviderRetriesExhaustedError

    transient = _transient_types()
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, ProviderRetriesExhaustedError):
            # The provider answered 5xx on every in-layer attempt. Re-running the
            # task would multiply the calls against a failing provider (3 x 3).
            return False
        if isinstance(exc, httpx.HTTPStatusError):
            code = exc.response.status_code
            if code == 429 or code >= 500:
                return True
        elif isinstance(exc, transient):
            return True
        exc = exc.__cause__
    return False


def _mark_retrying(task_id: str, message: str) -> None:
    from app.task_registry import mark_retrying

    try:
        _worker_loop.run_until_complete(mark_retrying(task_id, message))
    except Exception:
        logger.exception("Could not record retry of task %s", task_id)


# _schedule_retry outcomes when it does not raise celery's Retry.
RETRY_FINAL = "final"              # permanent error or retries used up: fail and clean up
RETRY_UNSCHEDULED = "unscheduled"  # retryable, but re-queueing failed (broker blip): fail, keep files


def _schedule_retry(task, exc: Exception, **kwargs) -> str:
    """Re-queue ``task`` after a backoff if ``exc`` is transient and retries remain.

    Raises celery's ``Retry`` when a retry was scheduled (the caller must then keep
    its files). Returns RETRY_FINAL when the failure is final, or RETRY_UNSCHEDULED
    when a retry was due but ``task.retry()`` itself failed (e.g. the broker was
    unreachable): the failure is not the upload's fault, so the caller keeps the
    files instead of turning a retryable error into a cleanup.
    ``kwargs`` are merged into the retried call's keyword arguments.
    """
    retries = task.request.retries or 0
    if retries >= INGEST_MAX_RETRIES or not is_transient(exc):
        return RETRY_FINAL
    base = INGEST_RETRY_BACKOFF[min(retries, len(INGEST_RETRY_BACKOFF) - 1)]
    countdown = max(1, round(base * random.uniform(0.8, 1.2)))
    message = (f"Temporary error ({type(exc).__name__}); retrying in {countdown}s "
               f"(retry {retries + 1} of {INGEST_MAX_RETRIES})")
    logger.warning("Task %s: %s: %s", task.request.id, message, exc)
    _mark_retrying(task.request.id, message)
    try:
        task.retry(exc=exc, countdown=countdown, max_retries=INGEST_MAX_RETRIES,
                   kwargs={**(task.request.kwargs or {}), **kwargs})
    except Retry:
        raise
    except Exception:
        logger.exception("Could not schedule retry of task %s; failing it but keeping its files",
                         task.request.id)
        return RETRY_UNSCHEDULED
    return RETRY_FINAL  # pragma: no cover - retry() always raises


def _unscheduled_error(exc: Exception) -> str:
    return (f"{exc} (temporary error; the automatic retry could not be queued, "
            "so the uploaded file was kept: upload it again to retry)")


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
    """A queued (or retry-waiting) ingestion that was cancelled never runs again,
    so drop its upload, and the permanent copy an earlier attempt made, here."""
    if request is None or request.task not in (ingest_pdf_task.name, ingest_curriculum_task.name):
        return
    task_kwargs = request.kwargs or {}
    _remove_upload(task_kwargs.get("filepath", ""))
    owned = task_kwargs.get("owned_permanent", "")
    if owned:
        try:
            _worker_loop.run_until_complete(_remove_if_unreferenced(owned))
        except Exception:
            logger.exception("Could not clean up %s after revoke", owned)


# Ingestion tasks retry up to INGEST_MAX_RETRIES times, with backoff, but only
# when is_transient() says the error may clear up (provider 429/5xx, timeouts,
# dropped network or SurrealDB connections). Re-running is safe: material
# ingestion is atomic and versioned, curriculum writes are one transaction.
# While a retry is pending the upload (and any permanent copy) is kept and the
# registry shows RETRYING; only the final failure cleans up and records FAILURE.
# With acks_late a task interrupted by a worker crash is also redelivered and
# finds its upload still in place.
@celery_app.task(bind=True, max_retries=INGEST_MAX_RETRIES)
def ingest_pdf_task(
    self, course_code: str, document_title: str, filepath: str, topic: str = "",
    metadata: dict | None = None, owned_permanent: str = "", owner_email: str = "", topic_id: str = "",
) -> dict:
    import shutil
    from pathlib import Path

    from app.llm_calls import llm_context
    from app.rag import RAGPipeline, calculate_file_hash

    pdfs_dir = Path(settings.PDFS_DIR) / course_code
    pdfs_dir.mkdir(parents=True, exist_ok=True)

    content_hash = calculate_file_hash(filepath)
    doc_id = content_hash[:16]
    permanent_path = pdfs_dir / f"{doc_id}.pdf"
    file_url = f"/pdfs/{course_code}/{doc_id}.pdf"
    file_size = os.path.getsize(filepath)

    # Copy rather than move: the upload stays put until the task reaches a final outcome.
    # owned_permanent: an earlier attempt of this task created the permanent copy.
    created_permanent = not permanent_path.exists() or owned_permanent == str(permanent_path)
    if not permanent_path.exists():
        shutil.copyfile(filepath, str(permanent_path))

    _progress = _progress_reporter(self)
    keep_files = False

    try:
        _progress("extracting", 0, 1, message="Extracting pages…", percent=0)
        rag = RAGPipeline()
        # LLM calls (topic classification) are logged against the course and the uploader.
        with llm_context(owner_email, course_code):
            result = _worker_loop.run_until_complete(rag.ingest_pdf(
                course_code=course_code,
                document_title=document_title,
                filepath=str(permanent_path),
                topic=topic,
                topic_id=topic_id,
                metadata=metadata,
                file_size=file_size,
                file_url=file_url,
                progress_cb=_progress,
            ))
        result["doc_id"] = doc_id
    except Exception as exc:
        try:
            outcome = _schedule_retry(self, exc, owned_permanent=str(permanent_path) if created_permanent else "")
        except Retry:
            keep_files = True
            raise
        if outcome == RETRY_UNSCHEDULED:
            keep_files = True
            _persist_outcome(self.request.id, "FAILURE", error=_unscheduled_error(exc), files_kept=True)
            raise
        if created_permanent:
            try:
                _worker_loop.run_until_complete(_remove_if_unreferenced(str(permanent_path)))
            except Exception:
                logger.exception("Could not clean up %s after failed ingestion", permanent_path)
        _persist_outcome(self.request.id, "FAILURE", error=str(exc))
        raise
    finally:
        if not keep_files:
            _remove_upload(filepath)
    _persist_outcome(self.request.id, "SUCCESS", result=result)
    return result


@celery_app.task(bind=True, max_retries=INGEST_MAX_RETRIES)
def ingest_curriculum_task(
    self, course_code: str, document_title: str, filepath: str, topic: str = "", replace: bool = False,
    owner_email: str = "",
) -> dict:
    from app.curriculum import CurriculumManager
    from app.llm_calls import llm_context
    cm = CurriculumManager()
    keep_files = False
    try:
        # LLM calls (syllabus extraction) are logged against the course and the uploader.
        with llm_context(owner_email, course_code):
            result = _worker_loop.run_until_complete(cm.ingest_curriculum(
                course_code=course_code,
                document_title=document_title,
                filepath=filepath,
                topic=topic,
                progress_cb=_progress_reporter(self),
                replace=replace,
            ))
    except Exception as exc:
        try:
            outcome = _schedule_retry(self, exc)
        except Retry:
            keep_files = True
            raise
        if outcome == RETRY_UNSCHEDULED:
            keep_files = True
            _persist_outcome(self.request.id, "FAILURE", error=_unscheduled_error(exc), files_kept=True)
            raise
        _persist_outcome(self.request.id, "FAILURE", error=str(exc))
        raise
    finally:
        if not keep_files:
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
