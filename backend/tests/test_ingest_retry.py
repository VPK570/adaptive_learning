"""#117: ingestion retries transient failures only, keeping files until the final outcome."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from celery.exceptions import Retry
from surrealdb.errors import ConnectionUnavailableError, InternalError
from websockets.exceptions import ConnectionClosed

from app import tasks
from app.pdf_extractor import PDFValidationError
from app.provider_router import ProviderRetriesExhaustedError, ProviderTransientError


def _status_error(code: int) -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "http://llm/x")
    return httpx.HTTPStatusError(f"HTTP {code}", request=req, response=httpx.Response(code, request=req))


def _chained(outer: Exception, cause: Exception) -> Exception:
    try:
        raise outer from cause
    except Exception as e:
        return e


@pytest.mark.parametrize("exc", [
    ProviderTransientError("[embed] failed after 3 retries"),
    httpx.ReadTimeout("slow"),
    httpx.ConnectError("refused"),
    httpx.RemoteProtocolError("dropped"),
    asyncio.TimeoutError(),
    ConnectionError("Could not connect to SurrealDB"),
    ConnectionResetError(),
    ConnectionUnavailableError("no connection"),
    ConnectionClosed(None, None),
    _status_error(429),
    _status_error(503),
    _chained(RuntimeError("wrapped"), httpx.ReadTimeout("slow")),
])
def test_is_transient_true(exc):
    assert tasks.is_transient(exc)


@pytest.mark.parametrize("exc", [
    ValueError("chat HTTP 400: bad request"),
    PDFValidationError("not a PDF"),
    FileNotFoundError("gone.pdf"),
    InternalError("Internal", "schema error"),
    RuntimeError("Document version was not committed"),
    KeyError("data"),
    _status_error(400),
    _status_error(404),
    None,
])
def test_is_transient_false(exc):
    assert not tasks.is_transient(exc)


def test_permanent_error_raised_while_handling_transient_stays_permanent():
    try:
        try:
            raise httpx.ReadTimeout("slow")
        except httpx.ReadTimeout:
            raise ValueError("bad data")  # implicit __context__, not __cause__
    except ValueError as e:
        assert not tasks.is_transient(e)


def test_provider_5xx_already_retried_is_not_retried_again():
    """#140: the provider layer retried 3x; a task retry would make it up to 9 calls."""
    exhausted = _chained(ProviderRetriesExhaustedError("[embed] failed after 3 retries: HTTP 503"), _status_error(503))
    assert not tasks.is_transient(exhausted)
    assert not tasks.is_transient(_chained(RuntimeError("wrapped"), exhausted))


@pytest.mark.asyncio
async def test_provider_raises_exhausted_only_for_persistent_5xx(monkeypatch):
    from app.provider_router import KeyRing, ProviderRouter

    async def no_sleep(_):
        return None

    monkeypatch.setattr("app.provider_router.asyncio.sleep", no_sleep)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503, text="down")

    r = ProviderRouter()
    r._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderRetriesExhaustedError):
        await r._api_post("http://p", "/x", lambda k: {}, KeyRing(["k"]), {}, context="t")
    assert len(calls) == 3

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    r._client = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    with pytest.raises(ProviderTransientError) as info:
        await r._api_post("http://p", "/x", lambda k: {}, KeyRing(["k"]), {}, context="t")
    # Connection refused (e.g. a restarting GPU server) is still worth a task-level retry.
    assert not isinstance(info.value, ProviderRetriesExhaustedError)
    assert tasks.is_transient(info.value)


def test_provider_no_keys_configured_is_permanent_but_cooldown_is_transient():
    from app.provider_router import KeyRing, _no_key_error
    assert not tasks.is_transient(_no_key_error(KeyRing([]), "chat"))
    assert tasks.is_transient(_no_key_error(KeyRing(["k1"]), "chat"))


class TestIngestRetry:
    @pytest.fixture
    def env(self, monkeypatch, tmp_path):
        # pytest-asyncio closes the loop tasks.py installs at import; use a fresh one.
        loop = asyncio.new_event_loop()
        monkeypatch.setattr(tasks, "_worker_loop", loop)
        monkeypatch.setattr(tasks.settings, "STORAGE_DIR", str(tmp_path))
        monkeypatch.setattr(tasks.settings, "PDFS_DIR", str(tmp_path / "pdfs"))
        monkeypatch.setattr(tasks.random, "uniform", lambda a, b: 1.0)
        persisted, retrying, retry_calls = [], [], []
        monkeypatch.setattr(tasks, "_persist_outcome", lambda tid, status, **kw: persisted.append(status))
        monkeypatch.setattr(tasks, "_task_record", lambda tid: None)
        monkeypatch.setattr("app.courses.course_exists", AsyncMock(return_value=True))
        monkeypatch.setattr(tasks, "_mark_retrying", lambda tid, msg: retrying.append(msg))
        monkeypatch.setattr(tasks, "_remove_if_unreferenced",
                            AsyncMock(side_effect=lambda fp: tasks._remove_upload(fp)))

        def fake_retry(self, exc=None, countdown=None, kwargs=None, **kw):
            retry_calls.append({"exc": exc, "countdown": countdown, "kwargs": kwargs})
            raise Retry(exc=exc, when=countdown)

        for task in (tasks.ingest_pdf_task, tasks.ingest_curriculum_task):
            cls = type(task._get_current_object())
            monkeypatch.setattr(cls, "update_state", lambda self, **kw: None)
            monkeypatch.setattr(cls, "retry", fake_retry)
        upload = tmp_path / "ingest_x.pdf"
        upload.write_bytes(b"%PDF-1.4 retry-117")
        yield SimpleNamespace(tmp=tmp_path, upload=upload, persisted=persisted,
                              retrying=retrying, retry_calls=retry_calls)
        loop.close()

    def _run_pdf(self, env, side_effect, retries=0, **extra):
        with patch("app.rag.RAGPipeline") as rag_cls:
            rag_cls.return_value.ingest_pdf = AsyncMock(side_effect=side_effect)
            return tasks.ingest_pdf_task.apply(kwargs={
                "course_code": "CS101", "document_title": "Doc", "filepath": str(env.upload), **extra,
            }, retries=retries)

    def _permanent_files(self, env):
        return list((env.tmp / "pdfs" / "CS101").iterdir())

    def test_transient_failure_retries_and_keeps_files(self, env):
        outcome = self._run_pdf(env, httpx.ReadTimeout("embed server slow"))
        assert outcome.state == "RETRY"
        assert env.upload.exists()
        [permanent] = self._permanent_files(env)
        assert env.persisted == []
        assert len(env.retrying) == 1 and "retry 1 of 2" in env.retrying[0]
        [call] = env.retry_calls
        assert call["countdown"] == 30
        assert call["kwargs"]["owned_permanent"] == str(permanent)
        assert call["kwargs"]["filepath"] == str(env.upload)

    def test_second_retry_uses_longer_backoff(self, env):
        self._run_pdf(env, ConnectionError("surreal down"), retries=1)
        assert env.retry_calls[0]["countdown"] == 120
        assert env.upload.exists()
        assert env.persisted == []

    def test_permanent_failure_cleans_up_and_fails(self, env):
        outcome = self._run_pdf(env, PDFValidationError("corrupt PDF"))
        assert outcome.failed()
        assert env.retry_calls == [] and env.retrying == []
        assert not env.upload.exists()
        assert self._permanent_files(env) == []
        assert env.persisted == ["FAILURE"]

    def test_retries_exhausted_cleans_up_owned_copy_and_fails(self, env):
        # The first attempt created the permanent copy and passed it on.
        pdfs = env.tmp / "pdfs" / "CS101"
        pdfs.mkdir(parents=True)
        from app.rag import calculate_file_hash
        permanent = pdfs / f"{calculate_file_hash(str(env.upload))[:16]}.pdf"
        permanent.write_bytes(env.upload.read_bytes())
        outcome = self._run_pdf(env, httpx.ReadTimeout("still slow"), retries=2, owned_permanent=str(permanent))
        assert outcome.failed()
        assert env.retry_calls == []
        assert not env.upload.exists()
        assert not permanent.exists()
        assert env.persisted == ["FAILURE"]

    def test_curriculum_transient_failure_retries_and_keeps_upload(self, env):
        with patch("app.curriculum.CurriculumManager") as cm_cls:
            cm_cls.return_value.ingest_curriculum = AsyncMock(side_effect=_status_error(503))
            outcome = tasks.ingest_curriculum_task.apply(kwargs={
                "course_code": "CS101", "document_title": "Syl", "filepath": str(env.upload)})
        assert outcome.state == "RETRY"
        assert env.upload.exists()
        assert env.persisted == []

    def test_curriculum_extraction_failure_is_permanent_task_failure(self, env):
        """#105: a syllabus that cannot be structured fails the task (no silent success, no retry)."""
        from app.curriculum_extract import CurriculumExtractionError
        with patch("app.curriculum.CurriculumManager") as cm_cls:
            cm_cls.return_value.ingest_curriculum = AsyncMock(
                side_effect=CurriculumExtractionError("LLM fallback found no grounded topics"))
            outcome = tasks.ingest_curriculum_task.apply(kwargs={
                "course_code": "CS101", "document_title": "Syl", "filepath": str(env.upload)})
        assert outcome.failed()
        assert env.retry_calls == []
        assert env.persisted == ["FAILURE"]
        assert not env.upload.exists()

    def test_curriculum_retries_exhausted_cleans_up(self, env):
        with patch("app.curriculum.CurriculumManager") as cm_cls:
            cm_cls.return_value.ingest_curriculum = AsyncMock(side_effect=_status_error(503))
            outcome = tasks.ingest_curriculum_task.apply(kwargs={
                "course_code": "CS101", "document_title": "Syl", "filepath": str(env.upload)}, retries=2)
        assert outcome.failed()
        assert not env.upload.exists()
        assert env.persisted == ["FAILURE"]

    def test_broker_error_during_retry_keeps_files(self, env, monkeypatch):
        """#140: if retry() cannot reach the broker, fail without deleting the uploads."""
        persisted_kw = []
        monkeypatch.setattr(tasks, "_persist_outcome",
                            lambda tid, status, **kw: (env.persisted.append(status), persisted_kw.append(kw)))

        def broken_retry(self, **kw):
            raise ConnectionError("redis unreachable")

        monkeypatch.setattr(type(tasks.ingest_pdf_task._get_current_object()), "retry", broken_retry)
        outcome = self._run_pdf(env, httpx.ReadTimeout("embed server slow"))
        assert outcome.failed()
        assert env.upload.exists()
        assert len(self._permanent_files(env)) == 1
        assert env.persisted == ["FAILURE"]
        assert persisted_kw[0]["files_kept"] is True
        assert "could not be queued" in persisted_kw[0]["error"]

    def test_curriculum_broker_error_during_retry_keeps_upload(self, env, monkeypatch):
        def broken_retry(self, **kw):
            raise ConnectionError("redis unreachable")

        monkeypatch.setattr(type(tasks.ingest_curriculum_task._get_current_object()), "retry", broken_retry)
        with patch("app.curriculum.CurriculumManager") as cm_cls:
            cm_cls.return_value.ingest_curriculum = AsyncMock(side_effect=_status_error(503))
            outcome = tasks.ingest_curriculum_task.apply(kwargs={
                "course_code": "CS101", "document_title": "Syl", "filepath": str(env.upload)})
        assert outcome.failed()
        assert env.upload.exists()
        assert env.persisted == ["FAILURE"]

    def test_provider_retries_exhausted_fails_without_task_retry(self, env):
        exhausted = _chained(ProviderRetriesExhaustedError("[embed] failed after 3 retries"), _status_error(503))
        outcome = self._run_pdf(env, exhausted)
        assert outcome.failed()
        assert env.retry_calls == []
        assert not env.upload.exists()
        assert env.persisted == ["FAILURE"]

    def test_revoke_during_backoff_removes_upload_and_owned_copy(self, env):
        owned = env.tmp / "pdfs" / "CS101" / "abc.pdf"
        owned.parent.mkdir(parents=True)
        owned.write_bytes(b"x")
        req = SimpleNamespace(task=tasks.ingest_pdf_task.name,
                              kwargs={"filepath": str(env.upload), "owned_permanent": str(owned)})
        tasks.cleanup_revoked_upload(request=req)
        assert not env.upload.exists()
        assert not owned.exists()


@pytest.mark.asyncio
async def test_mark_retrying_is_not_terminal(surreal_db):
    from app import task_registry
    await surreal_db.query("DELETE ingest_task")
    await task_registry.record_task("retry-1", owner_email="a@b.c", course_code="CS101", kind="pdf")
    await task_registry.mark_retrying("retry-1", "Temporary error; retrying in 30s (retry 1 of 2)")
    rec = await task_registry.get_task("retry-1")
    assert rec["status"] == "RETRYING"
    assert rec["status"] not in task_registry.TERMINAL_STATES
    assert "retry 1 of 2" in rec["retry_message"]


@pytest.mark.asyncio
async def test_finish_task_records_files_kept(surreal_db):
    from app import task_registry
    await surreal_db.query("DELETE ingest_task")
    await task_registry.record_task("kept-1", owner_email="a@b.c", course_code="CS101", kind="pdf")
    await task_registry.finish_task("kept-1", "FAILURE", error="retry not queued", files_kept=True)
    rec = await task_registry.get_task("kept-1")
    assert rec["status"] == "FAILURE" and rec["files_kept"] is True


@pytest.mark.asyncio
async def test_status_endpoint_reports_retry_message(monkeypatch):
    from app.routers import tasks as tasks_router
    record = {"owner_email": "f@x", "status": "RETRYING", "retry_message": "retrying in 30s (retry 1 of 2)",
              "created_at": 0}
    monkeypatch.setattr(tasks_router, "_owned_task", AsyncMock(return_value=record))
    monkeypatch.setattr(tasks_router.celery_app, "AsyncResult",
                        lambda tid: MagicMock(state="RETRY"))
    body = await tasks_router.get_task_status("t1", user={"email": "f@x"})
    assert body["status"] == "RETRY"
    assert body["error"] is None
    assert body["progress"]["stage"] == "retrying"
    assert body["progress"]["message"] == record["retry_message"]
