import asyncio
import logging
import os
import random
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
from celery import Celery, signals
from celery.beat import PersistentScheduler
from celery.exceptions import Ignore, Retry
from celery.schedules import crontab

from app.config import settings
from app.logging_middleware import configure_logging, request_id_var
from app.observability import BEAT_HEARTBEAT_KEY, CELERY_TASKS_KEY, WORKER_HEARTBEAT_KEY

logger = logging.getLogger(__name__)

celery_app = Celery("adaptive_learner")

HEARTBEAT_INTERVAL_S = 30
_HEARTBEAT_TASK = "app.tasks.heartbeat_task"

# Redis hands an unacknowledged task to another worker after this long. An ingestion must
# end well before that, or a second copy of it starts while the first still runs.
VISIBILITY_TIMEOUT_S = 3600
INGEST_TIME_LIMIT_S = 50 * 60

# Upload files whose task is over (or unknown) are removed after the first age; those whose
# task never reached a final state, after the second.
UPLOAD_REAP_AGE_S = 48 * 3600
UPLOAD_ABANDONED_AGE_S = 7 * 86400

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
    "broker_transport_options": {"visibility_timeout": VISIBILITY_TIMEOUT_S},
    "beat_schedule": {
        "nightly-spaced-repetition": {
            "task": "app.tasks.nightly_scheduler_task",
            "schedule": crontab(hour=2, minute=0),
        },
        "reap-stale-staging": {
            "task": "app.tasks.reap_staging_task",
            "schedule": crontab(minute=17),
        },
        "resume-marking": {
            "task": "app.tasks.resume_marking_task",
            "schedule": crontab(minute="*/10"),
            "options": {"expires": 540},  # one waiting sweep is enough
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


def _store_permanent(source: str, target: Path) -> None:
    """Copy into place atomically: a copy cut short (disk full, killed worker) must not leave
    a truncated file under the final name, where the next attempt would trust it."""
    partial = target.with_name(f"{target.name}.{uuid.uuid4().hex}.part")
    try:
        shutil.copyfile(source, partial)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


class IngestAbortedError(RuntimeError):
    """The ingestion cannot finish and must not be retried."""


def _task_record(task_id: str) -> dict | None:
    from app.task_registry import get_task

    try:
        return _worker_loop.run_until_complete(get_task(task_id))
    except Exception:
        logger.exception("Could not read the record of task %s", task_id)
        return None


def _discard_cancelled(filepath: str, owned_permanent: str) -> None:
    """Remove a cancelled task's upload and the permanent copy an earlier attempt made."""
    _remove_upload(filepath)
    if owned_permanent:
        try:
            _worker_loop.run_until_complete(_remove_if_unreferenced(owned_permanent))
        except Exception:
            logger.exception("Could not clean up %s after revoke", owned_permanent)


def _finished_earlier(task, filepath: str, owned_permanent: str = "") -> dict | None:
    """Outcome of a task that is delivered again although it is already over.

    Returns the stored result if an earlier delivery succeeded (its worker died before
    acknowledging). Raises Ignore if it was cancelled: revokes live only in the memory of the
    workers running at that time, so after a restart the task would run regardless.
    """
    record = _task_record(task.request.id) or {}
    if record.get("status") == "SUCCESS":
        _remove_upload(filepath)
        return record.get("result") or {}
    if record.get("status") == "REVOKED":
        _discard_cancelled(filepath, owned_permanent)
        task.update_state(state="REVOKED")
        raise Ignore()
    return None


async def _ingest_into_course(course_code: str, work: Callable[[], Awaitable[dict]]) -> dict:
    """Run ``work`` under the time limit, for a course that exists before and after it."""
    from app.courses import course_exists, delete_course

    if not await course_exists(course_code):
        raise IngestAbortedError(f"Course {course_code} no longer exists")
    try:
        async with asyncio.timeout(INGEST_TIME_LIMIT_S) as limit:
            result = await work()
    except TimeoutError:
        if limit.expired():
            raise IngestAbortedError(
                f"Processing took longer than {INGEST_TIME_LIMIT_S // 60} minutes; split the PDF and try again"
            ) from None
        raise
    if not await course_exists(course_code):
        # Deleted while this ran: what was just stored belongs to no course, and would
        # reappear in a new course that reuses the code.
        await delete_course(course_code)
        raise IngestAbortedError(f"Course {course_code} was deleted during the upload")
    return result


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
    _discard_cancelled(task_kwargs.get("filepath", ""), task_kwargs.get("owned_permanent", ""))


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
    from app.llm_calls import llm_context
    from app.rag import RAGPipeline, calculate_file_hash

    finished = _finished_earlier(self, filepath, owned_permanent)
    if finished is not None:
        return finished

    keep_files = False
    created_permanent = False
    permanent_path = None
    try:
        if not os.path.isfile(filepath):
            raise IngestAbortedError("The uploaded file is no longer available; upload it again")
        pdfs_dir = Path(settings.PDFS_DIR) / course_code
        pdfs_dir.mkdir(parents=True, exist_ok=True)

        doc_id = calculate_file_hash(filepath)[:16]
        permanent_path = pdfs_dir / f"{doc_id}.pdf"
        file_size = os.path.getsize(filepath)

        # Copy rather than move: the upload stays put until the task reaches a final outcome.
        # owned_permanent: an earlier attempt of this task created the permanent copy.
        created_permanent = not permanent_path.exists() or owned_permanent == str(permanent_path)
        if not permanent_path.exists():
            _store_permanent(filepath, permanent_path)

        _progress = _progress_reporter(self)
        _progress("extracting", 0, 1, message="Extracting pages…", percent=0)
        rag = RAGPipeline()
        # LLM calls (topic classification) are logged against the course and the uploader.
        with llm_context(owner_email, course_code):
            result = _worker_loop.run_until_complete(_ingest_into_course(course_code, lambda: rag.ingest_pdf(
                course_code=course_code,
                document_title=document_title,
                filepath=str(permanent_path),
                topic=topic,
                topic_id=topic_id,
                metadata=metadata,
                file_size=file_size,
                file_url=f"/pdfs/{course_code}/{doc_id}.pdf",
                progress_cb=_progress,
            )))
        result["doc_id"] = doc_id
        # Recorded before the upload is removed: if the worker dies in between, the redelivered
        # task finds this outcome instead of a missing file.
        _persist_outcome(self.request.id, "SUCCESS", result=result)
        return result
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
        _persist_outcome(self.request.id, "FAILURE", error=str(exc) or type(exc).__name__)
        raise
    finally:
        if not keep_files:
            _remove_upload(filepath)


@celery_app.task(bind=True, max_retries=INGEST_MAX_RETRIES)
def ingest_curriculum_task(
    self, course_code: str, document_title: str, filepath: str, topic: str = "", replace: bool = False,
    owner_email: str = "",
) -> dict:
    from app.curriculum import CurriculumManager
    from app.llm_calls import llm_context

    finished = _finished_earlier(self, filepath)
    if finished is not None:
        return finished

    keep_files = False
    try:
        if not os.path.isfile(filepath):
            raise IngestAbortedError("The uploaded file is no longer available; upload it again")
        cm = CurriculumManager()
        # LLM calls (syllabus extraction) are logged against the course and the uploader.
        with llm_context(owner_email, course_code):
            result = _worker_loop.run_until_complete(_ingest_into_course(course_code, lambda: cm.ingest_curriculum(
                course_code=course_code,
                document_title=document_title,
                filepath=filepath,
                topic=topic,
                progress_cb=_progress_reporter(self),
                replace=replace,
            )))
        _persist_outcome(self.request.id, "SUCCESS", result=result)
        return result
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
        _persist_outcome(self.request.id, "FAILURE", error=str(exc) or type(exc).__name__)
        raise
    finally:
        if not keep_files:
            _remove_upload(filepath)


CONTENT_TIME_LIMIT_S = 20 * 60


# Retried like an ingestion. Running it twice is harmless: only the run the unit is waiting for is stored.
@celery_app.task(bind=True, max_retries=INGEST_MAX_RETRIES)
def make_unit_content_task(self, course_code: str, unit_id: str, run: str, owner_email: str = "") -> dict:
    from app.llm_calls import llm_context
    from app.unit_content import ContentError, fail_content, make_content

    async def work() -> int:
        async with asyncio.timeout(CONTENT_TIME_LIMIT_S):
            return await make_content(course_code, unit_id, run)

    try:
        with llm_context(owner_email, course_code):
            return {"items": _worker_loop.run_until_complete(work())}
    except Exception as exc:
        _schedule_retry(self, exc)  # raises when it will run again
        message = str(exc) if isinstance(exc, ContentError) else "The AI service didn't answer. Try again in a few minutes."
        try:
            _worker_loop.run_until_complete(fail_content(unit_id, run, message))
        except Exception:
            logger.exception("Could not record that the content of %s failed", unit_id)
        raise


# The same for the test of a module.
@celery_app.task(bind=True, max_retries=INGEST_MAX_RETRIES)
def make_module_test_task(self, course_code: str, module_no: int, run: str, owner_email: str = "") -> dict:
    from app.llm_calls import llm_context
    from app.module_test import fail_test, make_test
    from app.unit_content import ContentError

    async def work() -> int:
        async with asyncio.timeout(CONTENT_TIME_LIMIT_S):
            return await make_test(course_code, module_no, run)

    try:
        with llm_context(owner_email, course_code):
            return {"questions": _worker_loop.run_until_complete(work())}
    except Exception as exc:
        _schedule_retry(self, exc)  # raises when it will run again
        message = str(exc) if isinstance(exc, ContentError) else "The AI service didn't answer. Try again in a few minutes."
        try:
            _worker_loop.run_until_complete(fail_test(course_code, module_no, run, message))
        except Exception:
            logger.exception("Could not record that the test of module %s of %s failed", module_no, course_code)
        raise


# The same for one student's revision notes. A failure is told to the student, who can ask again.
@celery_app.task(bind=True, max_retries=INGEST_MAX_RETRIES)
def make_revision_notes_task(self, course_code: str, module_no: int, user_email: str, run: str) -> dict:
    from app.llm_calls import llm_context
    from app.revision_notes import AI_DOWN, fail_notes, make_notes
    from app.unit_content import ContentError

    async def work() -> int:
        async with asyncio.timeout(CONTENT_TIME_LIMIT_S):
            return await make_notes(course_code, module_no, user_email, run)

    try:
        with llm_context(user_email, course_code):
            return {"sections": _worker_loop.run_until_complete(work())}
    except Exception as exc:
        _schedule_retry(self, exc)  # raises when it will run again
        message = str(exc) if isinstance(exc, ContentError) else AI_DOWN
        try:
            _worker_loop.run_until_complete(fail_notes(course_code, module_no, user_email, run, message))
        except Exception:
            logger.exception("Could not record that revision notes for module %s of %s failed", module_no, course_code)
        raise


# A script has a handful of written answers, each at most two short calls. Failures aren't retried here: every
# question has its own time to be tried again, and the sweep below comes by for it.
MARKING_TIME_LIMIT_S = 40 * 60


@celery_app.task(bind=True)
def mark_script_task(self, script_id: str) -> dict:
    from app.db import get_db
    from app.llm_calls import llm_context
    from app.marking import mark_script

    async def work() -> dict:
        rows = await (await get_db()).query("SELECT user_id, course_code FROM type::record($id)", {"id": script_id})
        if not rows:
            return {}  # the student or the course is gone
        with llm_context(rows[0]["user_id"], rows[0]["course_code"]):
            async with asyncio.timeout(MARKING_TIME_LIMIT_S):
                return await mark_script(script_id, str(self.request.id))

    return _worker_loop.run_until_complete(work())


@celery_app.task(name="app.tasks.resume_marking_task")
def resume_marking_task() -> dict:
    """Go on with marking that was interrupted, never queued, or failed a while ago."""
    from app.marking import due_scripts

    due = _worker_loop.run_until_complete(due_scripts())
    for script_id in due:
        mark_script_task.apply_async(kwargs={"script_id": script_id})
    return {"scripts": len(due)}


PERSONAL_TIME_LIMIT_S = 3 * 60


# Not retried: the student has the shared version, and will have started before a second try is through.
@celery_app.task
def make_unit_personal_task(course_code: str, unit_id: str, user_email: str) -> dict:
    from app.llm_calls import llm_context
    from app.unit_personal import fail_personal, make_personal

    async def work() -> bool:
        async with asyncio.timeout(PERSONAL_TIME_LIMIT_S):
            return await make_personal(course_code, user_email, unit_id)

    try:
        with llm_context(user_email, course_code):
            return {"personal": _worker_loop.run_until_complete(work())}
    except Exception:
        logger.exception("Could not make a personal version of %s", unit_id)
        _worker_loop.run_until_complete(fail_personal(user_email, unit_id))
        return {"personal": False}


@celery_app.task(name="app.tasks.nightly_scheduler_task")
def nightly_scheduler_task() -> dict:
    from app.scheduler import run_nightly_scheduler
    _worker_loop.run_until_complete(run_nightly_scheduler())
    return {"status": "ok"}


async def reap_orphaned_uploads() -> list[str]:
    """Delete old upload files that no task will process. Returns the deleted names."""
    from app.task_registry import TERMINAL_STATES, get_task

    now = time.time()
    storage = Path(settings.STORAGE_DIR)
    reaped = []
    for path in [*storage.glob("ingest_*.pdf"), *storage.glob("curriculum_*.pdf"),
                 *Path(settings.PDFS_DIR).glob("*/*.part")]:
        try:
            age = now - path.stat().st_mtime
        except OSError:
            continue  # removed by its task meanwhile
        if age < UPLOAD_REAP_AGE_S:
            continue
        if path.suffix == ".pdf" and age < UPLOAD_ABANDONED_AGE_S:
            # Uploads are named after their task. It may still be queued if the workers were down.
            record = await get_task(path.stem.partition("_")[2])
            if record and record.get("status") not in TERMINAL_STATES:
                continue
        path.unlink(missing_ok=True)
        reaped.append(path.name)
    if reaped:
        logger.warning("Removed %d orphaned upload file(s): %s", len(reaped), ", ".join(reaped))
    return reaped


@celery_app.task(name="app.tasks.reap_staging_task")
def reap_staging_task() -> dict:
    """Remove ``~staging~`` chunks and upload files left by an ingest whose worker was killed."""
    from app.rag import reap_stale_staging
    reaped = _worker_loop.run_until_complete(reap_stale_staging())
    uploads = _worker_loop.run_until_complete(reap_orphaned_uploads())
    return {"reaped": reaped, "uploads": uploads}


@signals.worker_ready.connect
def reap_staging_on_startup(sender=None, **kwargs):
    # Enqueue rather than run inline: worker_ready fires in the parent process,
    # and a DB connection opened there would be shared with forked children.
    try:
        reap_staging_task.delay()
        resume_marking_task.delay()
    except Exception:
        logger.exception("Could not enqueue the staging reaper and marking at worker startup")
