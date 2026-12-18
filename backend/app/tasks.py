import asyncio
import logging
import os
import time

from celery import Celery, signals
from celery.beat import PersistentScheduler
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


@celery_app.task(bind=True, max_retries=3, default_retry_delay=5)
def ingest_pdf_task(self, course_code: str, document_title: str, filepath: str, topic: str = "", metadata: dict | None = None) -> dict:
    import shutil
    from pathlib import Path

    # Move file to permanent storage
    pdfs_dir = Path(settings.STORAGE_DIR) / "pdfs" / course_code
    pdfs_dir.mkdir(parents=True, exist_ok=True)

    from app.rag import RAGPipeline, calculate_file_hash
    content_hash = calculate_file_hash(filepath)
    doc_id = content_hash[:16]
    permanent_path = pdfs_dir / f"{doc_id}.pdf"
    file_url = f"/pdfs/{course_code}/{doc_id}.pdf"
    file_size = os.path.getsize(filepath)

    if os.path.exists(str(permanent_path)):
        os.remove(filepath)
    else:
        shutil.move(filepath, str(permanent_path))

    def _progress(stage: str, done: int, total: int, **extra) -> None:
        self.update_state(state="PROGRESS", meta={
            "stage": stage, "done": done, "total": total,
            "percent": int(done * 100 / total) if total else 0, **extra,
        })

    _progress("extracting", 0, 1)

    rag = RAGPipeline()
    try:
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
        return result
    finally:
        if os.path.exists(str(permanent_path)) and os.path.getsize(str(permanent_path)) == 0:
            os.remove(str(permanent_path))


@celery_app.task(bind=True, max_retries=3, default_retry_delay=5)
def ingest_curriculum_task(self, course_code: str, document_title: str, filepath: str, topic: str = "") -> dict:
    from app.curriculum import CurriculumManager
    cm = CurriculumManager()
    try:
        return _worker_loop.run_until_complete(cm.ingest_curriculum(
            course_code=course_code,
            document_title=document_title,
            filepath=filepath,
            topic=topic,
        ))
    finally:
        if os.path.exists(filepath):
            os.remove(filepath)


@celery_app.task(name="app.tasks.nightly_scheduler_task")
def nightly_scheduler_task() -> dict:
    from app.scheduler import run_nightly_scheduler
    _worker_loop.run_until_complete(run_nightly_scheduler())
    return {"status": "ok"}


