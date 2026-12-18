"""#123: /healthz is liveness only; /readyz gates on SurrealDB + Redis; provider health is cached."""
import asyncio
import time
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app import readiness
from app.config import settings
from app.readiness import provider_health


@pytest.fixture(autouse=True)
def _reset_provider_cache():
    provider_health.clear()
    yield
    provider_health.clear()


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
    assert resp.json() == {"status": "ok"}


def test_readyz_ok_when_all_dependencies_answer():
    with _with_checks(surrealdb=True, redis=True), \
         patch("app.provider_router.router.health_status", new=AsyncMock(return_value={"llm": True})):
        resp = _client().get("/readyz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"] == {"surrealdb": "ok", "redis": "ok"}


@pytest.mark.parametrize("down", ["surrealdb", "redis"])
def test_readyz_503_when_a_dependency_fails(down):
    with _with_checks(surrealdb=down != "surrealdb", redis=down != "redis"):
        resp = _client().get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["status"] == "not_ready"
    assert resp.json()["checks"][down] == "error"


def test_readyz_503_on_exception():
    checks = {"surrealdb": AsyncMock(side_effect=ConnectionError("down")), "redis": AsyncMock(return_value=True)}
    with patch.dict(readiness.CHECKS, checks, clear=True):
        resp = _client().get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["checks"]["surrealdb"] == "error"


def test_readyz_times_out_quickly_on_hanging_dependency(monkeypatch):
    monkeypatch.setattr(settings, "READINESS_TIMEOUT", 0.1)

    async def hang():
        await asyncio.sleep(10)
        return True

    with patch.dict(readiness.CHECKS, {"surrealdb": hang, "redis": AsyncMock(return_value=True)}, clear=True):
        start = time.monotonic()
        resp = _client().get("/readyz")
        elapsed = time.monotonic() - start
    assert resp.status_code == 503
    assert elapsed < 2


def test_readyz_recovers_when_dependency_returns():
    state = {"up": False}

    async def flaky():
        if not state["up"]:
            raise ConnectionError("refused")
        return True

    with patch.dict(readiness.CHECKS, {"surrealdb": flaky, "redis": AsyncMock(return_value=True)}, clear=True):
        client = _client()
        assert client.get("/readyz").status_code == 503
        state["up"] = True
        assert client.get("/readyz").status_code == 200


def test_provider_outage_does_not_gate_readiness():
    provider_health.status = {"llm": False, "embeddings": False}
    provider_health.checked_at = time.monotonic()
    with _with_checks(surrealdb=True, redis=True):
        resp = _client().get("/readyz")
    assert resp.status_code == 200
    assert resp.json()["providers"] == {"llm": "error", "embeddings": "error"}


def test_readyz_does_not_wait_for_provider_probe():
    async def slow_probe():
        await asyncio.sleep(5)
        return {"llm": True, "embeddings": True}

    with _with_checks(surrealdb=True, redis=True), \
         patch("app.provider_router.router.health_status", new=slow_probe):
        start = time.monotonic()
        resp = _client().get("/readyz")
    assert resp.status_code == 200
    assert resp.json()["providers"] == "unknown"
    assert time.monotonic() - start < 2


def test_health_caches_provider_probes():
    probe = AsyncMock(return_value={"llm": True, "embeddings": True})
    with patch("app.provider_router.router.health_status", new=probe), \
         patch("app.db.SurrealDBManager.health_check", new=AsyncMock(return_value=True)):
        client = _client()
        for _ in range(5):
            resp = client.get("/health")
            assert resp.status_code == 200
            assert resp.json()["status"] == "ok"
    assert probe.await_count == 1


def test_health_reprobes_after_ttl(monkeypatch):
    probe = AsyncMock(return_value={"llm": True, "embeddings": False})
    with patch("app.provider_router.router.health_status", new=probe), \
         patch("app.db.SurrealDBManager.health_check", new=AsyncMock(return_value=True)):
        client = _client()
        assert client.get("/health").json()["status"] == "degraded"
        provider_health.checked_at -= settings.PROVIDER_HEALTH_TTL + 1
        client.get("/health")
    assert probe.await_count == 2


@pytest.mark.asyncio
async def test_provider_probe_is_single_flight():
    calls = 0

    async def probe():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return {"llm": True, "embeddings": True}

    with patch("app.provider_router.router.health_status", new=probe):
        results = await asyncio.gather(*(provider_health.get() for _ in range(20)))
    assert calls == 1
    assert all(r == {"llm": True, "embeddings": True} for r in results)


@pytest.mark.asyncio
async def test_provider_probe_exception_reports_down():
    with patch("app.provider_router.router.health_status", new=AsyncMock(side_effect=RuntimeError("boom"))):
        assert await provider_health.get() == {"llm": False, "embeddings": False}


@pytest.mark.asyncio
async def test_real_surrealdb_check(surreal_db):
    assert await readiness._run("surrealdb", readiness.check_surrealdb) is True


@pytest.mark.asyncio
async def test_unreachable_redis_is_not_ready(monkeypatch):
    import redis.asyncio as aioredis

    client = aioredis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.5, socket_timeout=0.5)
    monkeypatch.setattr(readiness, "redis_client", lambda: client)
    assert await readiness._run("redis", readiness.check_redis) is False
    await client.aclose()


@pytest.mark.asyncio
async def test_readiness_timeout_does_not_cancel_shared_connect(monkeypatch):
    """With no pool, readiness starts one detached connect and never cancels it on timeout."""
    from app.db import SurrealDBManager

    monkeypatch.setattr(SurrealDBManager, "_instance", None)
    monkeypatch.setattr(SurrealDBManager, "_connect_task", None)
    release = asyncio.Event()
    connects = 0

    async def hung_get_db():
        nonlocal connects
        connects += 1
        await release.wait()
        return None

    monkeypatch.setattr(SurrealDBManager, "get_db", hung_get_db)
    assert await readiness._run("surrealdb", readiness.check_surrealdb) is False
    assert await readiness._run("surrealdb", readiness.check_surrealdb) is False
    task = SurrealDBManager._connect_task
    await asyncio.sleep(0)  # let the detached connect start
    assert task is not None and not task.done()
    assert connects == 1  # the second probe joined the in-flight connect
    release.set()
    await task
