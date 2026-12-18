"""#123: /healthz is liveness only; /readyz returns 503 when a critical dependency is down."""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app import readiness


def _client():
    import server
    return TestClient(server.app)


def _with_checks(**results):
    checks = {name: AsyncMock(return_value=ok) for name, ok in results.items()}
    return patch.dict(readiness.CHECKS, checks, clear=True)


def test_healthz_is_dependency_free():
    with _with_checks(surrealdb=False, redis=False):
        resp = _client().get("/healthz")
    assert resp.status_code == 200


def test_readyz_ok_when_all_dependencies_answer():
    with _with_checks(surrealdb=True, redis=True):
        resp = _client().get("/readyz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready", "checks": {"surrealdb": "ok", "redis": "ok"}}


@pytest.mark.parametrize("down", ["surrealdb", "redis"])
def test_readyz_503_when_a_dependency_fails(down):
    with _with_checks(**{"surrealdb": down != "surrealdb", "redis": down != "redis"}):
        resp = _client().get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["checks"][down] == "error"


def test_readyz_is_public():
    with _with_checks(surrealdb=True, redis=True):
        assert _client().get("/readyz").status_code == 200


@pytest.mark.asyncio
async def test_slow_check_times_out(monkeypatch):
    monkeypatch.setattr(readiness, "CHECK_TIMEOUT_S", 0.05)

    async def hang():
        await asyncio.sleep(5)
        return True

    with patch.dict(readiness.CHECKS, {"slow": hang}, clear=True):
        assert await readiness.readiness() == {"slow": False}


@pytest.mark.asyncio
async def test_exception_counts_as_not_ready():
    with patch.dict(readiness.CHECKS, {"boom": AsyncMock(side_effect=ConnectionError("x"))}, clear=True):
        assert await readiness.readiness() == {"boom": False}


def test_health_caches_provider_probes(monkeypatch):
    from app.routers import query
    monkeypatch.setitem(query._provider_health, "status", None)
    probe = AsyncMock(return_value={"llm": True, "embeddings": True})
    with patch("app.provider_router.router.health_status", new=probe), \
         patch("app.db.SurrealDBManager.health_check", new=AsyncMock(return_value=True)):
        client = _client()
        for _ in range(3):
            assert client.get("/health").status_code == 200
    assert probe.await_count == 1


@pytest.mark.asyncio
async def test_health_provider_refresh_is_single_flight(monkeypatch):
    from app.routers import query
    monkeypatch.setitem(query._provider_health, "status", None)
    started = asyncio.Event()

    async def slow_probe():
        started.set()
        await asyncio.sleep(0.05)
        return {"llm": True, "embeddings": True}

    probe = AsyncMock(side_effect=slow_probe)
    with patch("app.provider_router.router.health_status", new=probe):
        results = await asyncio.gather(*(query._cached_provider_health() for _ in range(5)))
    assert probe.await_count == 1
    assert all(r == {"llm": True, "embeddings": True} for r in results)


@pytest.mark.asyncio
async def test_readyz_timeout_does_not_cancel_shared_reconnect(monkeypatch):
    """A hung reconnect keeps running in the background after the readiness check gives up."""
    from app.db import SurrealDBManager

    monkeypatch.setattr(readiness, "CHECK_TIMEOUT_S", 0.05)
    monkeypatch.setattr(SurrealDBManager, "_instance", None)
    monkeypatch.setattr(SurrealDBManager, "_reconnect_task", None)
    release = asyncio.Event()
    connects = 0

    async def hung_get_instance():
        nonlocal connects
        connects += 1
        await release.wait()
        return object()

    monkeypatch.setattr(SurrealDBManager, "_get_instance", hung_get_instance)
    with patch.dict(readiness.CHECKS, {"surrealdb": readiness.check_surrealdb}, clear=True):
        assert await readiness.readiness() == {"surrealdb": False}
        assert await readiness.readiness() == {"surrealdb": False}
    task = SurrealDBManager._reconnect_task
    assert task is not None and not task.done() and not task.cancelled()
    assert connects == 1  # second probe joined the in-flight reconnect
    release.set()
    await task


@pytest.mark.asyncio
async def test_readyz_probes_live_connection(monkeypatch):
    from app.db import SurrealDBManager

    class Live:
        recv_task = None
        query = AsyncMock(return_value=[1])

    monkeypatch.setattr(SurrealDBManager, "_instance", Live())
    assert await readiness.check_surrealdb() is True
    Live.query.assert_awaited_once_with("RETURN 1")


def test_beat_heartbeat_age(tmp_path, monkeypatch):
    from app import beat_heartbeat

    hb = tmp_path / "hb"
    monkeypatch.setattr(beat_heartbeat, "HEARTBEAT_FILE", hb)
    assert beat_heartbeat.main() == 1  # missing
    beat_heartbeat.touch(hb)
    assert beat_heartbeat.main() == 0
    import os
    old = hb.stat().st_mtime - beat_heartbeat.MAX_AGE_S - 10
    os.utime(hb, (old, old))
    assert beat_heartbeat.main() == 1


def test_heartbeat_scheduler_touches_file_on_tick(tmp_path, monkeypatch):
    from celery.beat import PersistentScheduler

    from app import beat_heartbeat

    hb = tmp_path / "hb"
    monkeypatch.setattr(beat_heartbeat, "HEARTBEAT_FILE", hb)
    monkeypatch.setattr(beat_heartbeat, "touch", lambda path=hb: path.write_text("x"))
    monkeypatch.setattr(PersistentScheduler, "tick", lambda self, *a, **k: 7.0)
    sched = object.__new__(beat_heartbeat.HeartbeatScheduler)
    assert sched.tick() == 7.0
    assert hb.exists()
