"""Readiness checks for /readyz.

Liveness (/healthz) says the process is up. Readiness says it can serve: the
database and the Celery broker answer within a short timeout. LLM and embedding
providers are deliberately left out: an external API outage should show as
"degraded" on /health, not take the instance out of rotation.
"""
from __future__ import annotations

import asyncio
import logging
import os

from app.config import settings

logger = logging.getLogger(__name__)

CHECK_TIMEOUT_S = 2.0


def _broker_url() -> str:
    return os.environ.get("CELERY_BROKER_URL") or settings.REDIS_URL


async def check_surrealdb() -> bool:
    """Probe the current connection only; never run the shared reconnect under our timeout.

    SurrealDBManager.health_check() goes through _get_instance(), which may reconnect (up to
    5 x 30 s, holding the manager lock). Wrapping that in wait_for() would cancel a reconnect
    half way and leak the half-open socket. Instead: with no live connection, start (or join)
    a background reconnect that is not tied to this request and report not ready.
    """
    from app.db import SurrealDBManager, _is_alive

    instance = SurrealDBManager._instance
    if instance is None or not _is_alive(instance):
        SurrealDBManager.reconnect_in_background()
        return False
    await instance.query("RETURN 1")
    return True


async def check_redis() -> bool:
    import redis.asyncio as aioredis

    client = aioredis.from_url(_broker_url(), socket_connect_timeout=CHECK_TIMEOUT_S, socket_timeout=CHECK_TIMEOUT_S)
    try:
        return bool(await client.ping())
    finally:
        await client.aclose()


CHECKS = {"surrealdb": check_surrealdb, "redis": check_redis}


async def _run(name: str, check) -> bool:
    try:
        return bool(await asyncio.wait_for(check(), timeout=CHECK_TIMEOUT_S))
    except Exception as exc:  # timeout or connection error
        logger.warning("Readiness check %s failed: %s", name, type(exc).__name__)
        return False


async def readiness() -> dict[str, bool]:
    names = list(CHECKS)
    results = await asyncio.gather(*(_run(n, CHECKS[n]) for n in names))
    return dict(zip(names, results))
