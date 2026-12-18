"""Readiness and provider health (#123).

- Liveness (``/healthz``): the process is up. No dependency calls.
- Readiness (``/readyz``): SurrealDB and the Redis broker answer within
  ``READINESS_TIMEOUT`` seconds. 503 otherwise.
- Provider health (LLM / embeddings): probed at most once per
  ``PROVIDER_HEALTH_TTL`` seconds and shared by all callers. It is reported but
  never gates readiness, so an external API outage shows as "degraded" instead
  of taking the API out of rotation.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable

from app.config import settings
from app.observability import DEPENDENCY_UP, PROVIDER_UP

logger = logging.getLogger(__name__)


def _broker_url() -> str:
    return os.environ.get("CELERY_BROKER_URL") or settings.REDIS_URL


_redis_client = None
_redis_loop = None


def redis_client():
    """One shared asyncio Redis client with short timeouts, per event loop."""
    global _redis_client, _redis_loop
    loop = asyncio.get_running_loop()
    if _redis_client is None or _redis_loop is not loop:
        import redis.asyncio as aioredis

        t = settings.READINESS_TIMEOUT
        _redis_client = aioredis.from_url(_broker_url(), socket_connect_timeout=t, socket_timeout=t)
        _redis_loop = loop
    return _redis_client


async def check_surrealdb() -> bool:
    from app.db import SurrealDBManager

    # Pass the deadline down so health_check never runs the shared connect under it.
    return await SurrealDBManager.health_check(timeout=settings.READINESS_TIMEOUT)


async def check_redis() -> bool:
    return bool(await redis_client().ping())


CHECKS: dict[str, Callable[[], Awaitable[bool]]] = {"surrealdb": check_surrealdb, "redis": check_redis}


async def _run(name: str, check: Callable[[], Awaitable[bool]]) -> bool:
    try:
        return bool(await asyncio.wait_for(check(), timeout=settings.READINESS_TIMEOUT))
    except Exception as exc:  # timeout or connection error
        logger.warning("Readiness check %s failed: %s", name, type(exc).__name__)
        return False


async def readiness() -> dict[str, bool]:
    """Run all critical checks concurrently and update the dependency_up gauges."""
    names = list(CHECKS)
    results = await asyncio.gather(*(_run(n, CHECKS[n]) for n in names))
    out = dict(zip(names, results))
    for name, ok in out.items():
        DEPENDENCY_UP.labels(dependency=name).set(1 if ok else 0)
    return out


# --- Provider health cache ---------------------------------------------------
class ProviderHealthCache:
    """Single-flight, TTL-cached provider probe so health endpoints cannot fan out to providers."""

    def __init__(self) -> None:
        self.status: dict[str, bool] | None = None
        self.checked_at = 0.0
        self._task: asyncio.Task | None = None

    def clear(self) -> None:
        self.status = None
        self.checked_at = 0.0
        self._task = None

    def _stale(self) -> bool:
        return self.status is None or time.monotonic() - self.checked_at > settings.PROVIDER_HEALTH_TTL

    async def _probe(self) -> dict[str, bool]:
        from app.provider_router import router as llm_router

        try:
            status = await llm_router.health_status()
        except Exception as exc:
            logger.warning("Provider health probe failed: %s", type(exc).__name__)
            status = {"llm": False, "embeddings": False}
        self.status = status
        self.checked_at = time.monotonic()
        for name, ok in status.items():
            PROVIDER_UP.labels(provider=name).set(1 if ok else 0)
        return status

    def _refresh_task(self) -> asyncio.Task:
        task = self._task
        if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
            task = asyncio.ensure_future(self._probe())
            self._task = task
        return task

    async def get(self) -> dict[str, bool]:
        """Cached status, refreshing (once, shared) when older than the TTL."""
        if self._stale():
            return await asyncio.shield(self._refresh_task())
        return self.status

    def peek(self) -> dict[str, bool] | None:
        """Last known status without waiting; kicks off a background refresh if stale."""
        if self._stale():
            self._refresh_task()
        return self.status


provider_health = ProviderHealthCache()
