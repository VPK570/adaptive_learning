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
