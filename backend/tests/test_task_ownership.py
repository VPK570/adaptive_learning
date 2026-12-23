"""#117: ingestion task status/revoke are owner-scoped, expiry is explicit, uploads are cleaned up."""
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app import task_registry
from app.auth import create_access_token

OWNER = {"email": "fac@uni.edu", "role": "faculty", "is_active": True}
OTHER = {"email": "other@uni.edu", "role": "faculty", "is_active": True}
ADMIN = {"email": "admin@uni.edu", "role": "admin", "is_active": True}


def _record(**over):
    rec = {"task_id": "t1", "owner_email": OWNER["email"], "course_code": "CS101",
           "kind": "pdf", "status": "PENDING", "created_at": time.time()}
    rec.update(over)
    return rec


def _call(monkeypatch, method, user, record, celery_state="PENDING", celery_info=None):
    import server
    monkeypatch.setattr("app.auth.settings.JWT_SECRET", "test-secret-for-unit-tests-only-32chars")
    token = create_access_token({"sub": user["email"], "role": user["role"]})
    async_result = MagicMock(state=celery_state, info=celery_info, result=celery_info)
    async_result.successful.return_value = celery_state == "SUCCESS"
    async_result.failed.return_value = celery_state == "FAILURE"
    revoke = MagicMock()
    finish = AsyncMock(return_value="REVOKED")
    with patch("server.get_user_cached", new=AsyncMock(return_value=user)), \
         patch("app.task_registry.get_task", new=AsyncMock(return_value=record)), \
         patch("app.task_registry.revoke_if_pending", new=finish), \
         patch("app.routers.tasks.celery_app.AsyncResult", return_value=async_result), \
         patch("app.routers.tasks.celery_app.control.revoke", new=revoke):
        resp = TestClient(server.app).request(method, "/tasks/t1", headers={"Authorization": f"Bearer {token}"})
    return resp, revoke, finish


class TestTaskStatusAccess:
    def test_owner_sees_progress(self, monkeypatch):
        resp, _, _ = _call(monkeypatch, "GET", OWNER, _record(), "PROGRESS", {"stage": "text", "percent": 40})
        assert resp.status_code == 200
        assert resp.json()["progress"]["percent"] == 40

    def test_other_user_gets_404(self, monkeypatch):
        resp, _, _ = _call(monkeypatch, "GET", OTHER, _record(), "SUCCESS", {"chunks": 3})
        assert resp.status_code == 404
        assert "chunks" not in resp.text

    def test_unknown_task_gets_404(self, monkeypatch):
        resp, _, _ = _call(monkeypatch, "GET", OWNER, None)
        assert resp.status_code == 404

    def test_admin_sees_any_task(self, monkeypatch):
        resp, _, _ = _call(monkeypatch, "GET", ADMIN, _record(), "SUCCESS", {"chunks": 3})
        assert resp.status_code == 200
        assert resp.json()["result"] == {"chunks": 3}

    def test_expired_result_falls_back_to_persisted_outcome(self, monkeypatch):
        rec = _record(status="FAILURE", error="bad pdf", created_at=time.time() - 7200)
        resp, _, _ = _call(monkeypatch, "GET", OWNER, rec, "PENDING")
        assert resp.json()["status"] == "FAILURE"
        assert resp.json()["error"] == "bad pdf"

    def test_old_pending_without_outcome_is_expired(self, monkeypatch):
        resp, _, _ = _call(monkeypatch, "GET", OWNER, _record(created_at=time.time() - 7200), "PENDING")
        assert resp.json()["status"] == "EXPIRED"

    def test_recent_pending_stays_pending(self, monkeypatch):
        resp, _, _ = _call(monkeypatch, "GET", OWNER, _record(), "PENDING")
        assert resp.json()["status"] == "PENDING"


class TestTaskRevoke:
    def test_other_faculty_cannot_revoke(self, monkeypatch):
        resp, revoke, _ = _call(monkeypatch, "DELETE", OTHER, _record())
        assert resp.status_code == 404
        revoke.assert_not_called()

    def test_owner_revokes_queued_task_without_terminate(self, monkeypatch):
        resp, revoke, finish = _call(monkeypatch, "DELETE", OWNER, _record())
        assert resp.status_code == 200
        revoke.assert_called_once_with("t1")
        finish.assert_awaited_once()

    def test_running_task_is_not_killed(self, monkeypatch):
        resp, revoke, _ = _call(monkeypatch, "DELETE", OWNER, _record(), "PROGRESS", {"stage": "text"})
        assert resp.status_code == 409
        revoke.assert_not_called()


class TestRegistry:
    def test_can_access(self):
        assert task_registry.can_access(OWNER, _record())
        assert task_registry.can_access(ADMIN, _record())
        assert not task_registry.can_access(OTHER, _record())
        assert not task_registry.can_access({"role": "faculty"}, _record(owner_email=""))
        assert not task_registry.can_access(OWNER, None)

    @pytest.mark.asyncio
    async def test_record_and_finish_roundtrip(self, surreal_db):
        await surreal_db.query("DELETE ingest_task")
        await task_registry.record_task("roundtrip-1", owner_email="a@b.c", course_code="CS101", kind="pdf")
        await task_registry.finish_task("roundtrip-1", "SUCCESS", result={"chunks": 2})
        rec = await task_registry.get_task("roundtrip-1")
        assert rec["owner_email"] == "a@b.c"
        assert rec["status"] == "SUCCESS"
        assert rec["result"] == {"chunks": 2}
        assert await task_registry.get_task("missing") is None

    @pytest.mark.asyncio
    async def test_revoke_does_not_overwrite_worker_success(self, surreal_db):
        await surreal_db.query("DELETE ingest_task")
        await task_registry.record_task("race-1", owner_email="a@b.c", course_code="CS101", kind="pdf")
        # Worker persists SUCCESS after the API checked the status but before it wrote REVOKED.
        await task_registry.finish_task("race-1", "SUCCESS", result={"chunks": 2})
        assert await task_registry.revoke_if_pending("race-1") == "SUCCESS"
        rec = await task_registry.get_task("race-1")
        assert rec["status"] == "SUCCESS"
        assert rec["result"] == {"chunks": 2}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("outcome", ["SUCCESS", "FAILURE"])
    async def test_late_worker_outcome_does_not_overwrite_cancel(self, surreal_db, outcome):
        tid = f"late-{outcome}"
        await task_registry.record_task(tid, owner_email="a@x", course_code="C1", kind="material")
        assert await task_registry.revoke_if_pending(tid) == "REVOKED"
        await task_registry.mark_retrying(tid, "again")
        await task_registry.finish_task(tid, outcome, result={"ok": True}, error="boom")
        record = await task_registry.get_task(tid)
        assert record["status"] == "REVOKED"
        assert record["error"] == "Cancelled"
        assert record.get("result") is None

    @pytest.mark.asyncio
    async def test_revoke_marks_pending_task(self, surreal_db):
        await surreal_db.query("DELETE ingest_task")
        await task_registry.record_task("race-2", owner_email="a@b.c", course_code="CS101", kind="pdf")
        assert await task_registry.revoke_if_pending("race-2") == "REVOKED"
        assert (await task_registry.get_task("race-2"))["error"] == "Cancelled"

    @pytest.mark.asyncio
    async def test_revoke_missing_task_returns_none(self, surreal_db):
        await surreal_db.query("DELETE ingest_task")
        assert await task_registry.revoke_if_pending("nope") is None


class TestIngestTaskCleanup:
    def _run(self, monkeypatch, tmp_path, ingest):
        import asyncio

        from app import tasks
        # pytest-asyncio closes the loop tasks.py installs at import; use a fresh one.
        loop = asyncio.new_event_loop()
        monkeypatch.setattr(tasks, "_worker_loop", loop)
        monkeypatch.setattr(tasks.settings, "STORAGE_DIR", str(tmp_path))
        monkeypatch.setattr(tasks.settings, "PDFS_DIR", str(tmp_path / "pdfs"))
        upload = tmp_path / "ingest_x.pdf"
        upload.write_bytes(b"%PDF-1.4 hello")
        persisted = []
        monkeypatch.setattr(tasks, "_persist_outcome", lambda tid, status, **kw: persisted.append(status))
        monkeypatch.setattr(tasks, "_task_record", lambda tid: None)
        monkeypatch.setattr("app.courses.course_exists", AsyncMock(return_value=True))
        monkeypatch.setattr(tasks, "_remove_if_unreferenced",
                            AsyncMock(side_effect=lambda fp: tasks._remove_upload(fp)))
        monkeypatch.setattr(type(tasks.ingest_pdf_task._get_current_object()), "update_state", lambda self, **kw: None)
        with patch("app.rag.RAGPipeline") as rag_cls:
            rag_cls.return_value.ingest_pdf = ingest
            outcome = tasks.ingest_pdf_task.apply(kwargs={
                "course_code": "CS101", "document_title": "Doc", "filepath": str(upload)})
        loop.close()
        return upload, persisted, outcome

    def test_failure_removes_upload_and_new_permanent_file(self, monkeypatch, tmp_path):
        upload, persisted, outcome = self._run(monkeypatch, tmp_path, AsyncMock(side_effect=RuntimeError("boom")))
        assert outcome.failed()
        assert not upload.exists()
        assert list((tmp_path / "pdfs" / "CS101").iterdir()) == []
        assert persisted == ["FAILURE"]

    def test_success_keeps_permanent_file_and_drops_upload(self, monkeypatch, tmp_path):
        upload, persisted, outcome = self._run(monkeypatch, tmp_path, AsyncMock(return_value={"status": "ok"}))
        assert outcome.successful(), outcome.traceback
        assert not upload.exists()
        assert len(list((tmp_path / "pdfs" / "CS101").iterdir())) == 1
        assert persisted == ["SUCCESS"]

    def test_revoked_queued_task_drops_upload(self, monkeypatch, tmp_path):
        from app import tasks
        monkeypatch.setattr(tasks.settings, "STORAGE_DIR", str(tmp_path))
        monkeypatch.setattr(tasks.settings, "PDFS_DIR", str(tmp_path / "pdfs"))
        upload = tmp_path / "ingest_y.pdf"
        upload.write_bytes(b"x")
        req = SimpleNamespace(task=tasks.ingest_pdf_task.name, kwargs={"filepath": str(upload)})
        tasks.cleanup_revoked_upload(request=req)
        assert not upload.exists()

    def test_cleanup_never_leaves_storage_dir(self, monkeypatch, tmp_path):
        from app import tasks
        monkeypatch.setattr(tasks.settings, "STORAGE_DIR", str(tmp_path / "storage"))
        monkeypatch.setattr(tasks.settings, "PDFS_DIR", str(tmp_path / "storage" / "pdfs"))
        outside = tmp_path / "keep.pdf"
        outside.write_bytes(b"x")
        tasks._remove_upload(str(outside))
        assert outside.exists()
