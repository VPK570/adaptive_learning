"""Prometheus metrics for the API, DB pool, Celery and backups (#123).

The API runs as one uvicorn worker, so the default in-process registry is enough;
Prometheus scrapes ``/metrics`` continuously, which is what makes the numbers survive
restarts. Celery counters live in Redis (the worker is a separate process) and are
read back at scrape time.
"""
from __future__ import annotations

import hmac
import ipaddress
import logging
import os
from collections.abc import Iterable, Mapping
from datetime import datetime

from prometheus_client import Counter, Gauge, Histogram
from prometheus_client.core import REGISTRY, CounterMetricFamily, GaugeMetricFamily
from prometheus_client.registry import Collector

logger = logging.getLogger(__name__)

# --- HTTP -----------------------------------------------------------------
HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests by route template and status code.",
    ["method", "route", "status"],
)
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds", "HTTP request latency by route template.",
    ["method", "route"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)

# --- Dependencies -----------------------------------------------------------
DEPENDENCY_UP = Gauge("dependency_up", "1 if a critical dependency answered the last readiness check.",
                      ["dependency"])
PROVIDER_UP = Gauge("provider_up", "1 if the cached LLM/embedding provider probe succeeded (not gating).",
                    ["provider"])

# --- SurrealDB pool ---------------------------------------------------------
DB_POOL_SIZE = Gauge("db_pool_size", "Configured maximum SurrealDB connections.")
DB_POOL_OPEN = Gauge("db_pool_connections_open", "SurrealDB connections currently open.")
DB_IN_FLIGHT = Gauge("db_pool_in_flight", "SurrealDB calls currently waiting for or holding a connection.")
DB_QUERY_LATENCY = Histogram(
    "db_query_duration_seconds", "SurrealDB call latency, including time waiting for a pooled connection.",
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
DB_POOL_WAIT = Histogram(
    "db_pool_wait_seconds", "Time spent waiting for a free pooled SurrealDB connection.",
    buckets=(0.0005, 0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 5, 30),
)
DB_CONNECTION_ERRORS = Counter("db_connection_errors_total",
                               "SurrealDB connections discarded after a connection-level failure.")

# --- Celery state kept in Redis (written by the worker/beat, read at scrape) ---
REDIS_PREFIX = "obs:"
CELERY_TASKS_KEY = REDIS_PREFIX + "celery_tasks"            # hash: "<task>|<state>" -> count
WORKER_HEARTBEAT_KEY = REDIS_PREFIX + "worker_heartbeat"    # hash: hostname -> unix ts
BEAT_HEARTBEAT_KEY = REDIS_PREFIX + "beat_heartbeat"        # string: unix ts
CELERY_QUEUES = ("celery",)
INGEST_TASKS = ("ingest_pdf_task", "ingest_curriculum_task")


class CeleryStatsCollector(Collector):
    """Exposes the last snapshot fetched from Redis by ``refresh_celery_stats``."""

    def __init__(self) -> None:
        self.snapshot: dict | None = None

    def collect(self) -> Iterable:
        snap = self.snapshot
        if not snap:
            return
        q = GaugeMetricFamily("celery_queue_length", "Messages waiting in a Celery queue.", labels=["queue"])
        for name, depth in snap["queues"].items():
            q.add_metric([name], depth)
        yield q

        tasks = CounterMetricFamily("celery_tasks", "Celery task outcomes recorded by workers.",
                                    labels=["task", "state"])
        ingest_failures = 0.0
        for (task, state), count in snap["tasks"].items():
            tasks.add_metric([task, state], count)
            if state == "failure" and task in INGEST_TASKS:
                ingest_failures += count
        yield tasks
        yield CounterMetricFamily("ingestion_failures", "Ingestion tasks that failed after all retries.",
                                  value=ingest_failures)

        hb = GaugeMetricFamily("celery_worker_last_heartbeat_timestamp_seconds",
                               "Unix time a worker last ran the heartbeat task.", labels=["worker"])
        for worker, ts in snap["workers"].items():
            hb.add_metric([worker], ts)
        yield hb
        if snap.get("beat") is not None:
            yield GaugeMetricFamily("celery_beat_last_heartbeat_timestamp_seconds",
                                    "Unix time beat last ticked.", value=snap["beat"])


celery_stats = CeleryStatsCollector()


async def refresh_celery_stats(client) -> None:
    """Fetch queue depth, task counters and heartbeats from Redis into the collector."""
    try:
        queues = {q: int(await client.llen(q)) for q in CELERY_QUEUES}
        raw_tasks = await client.hgetall(CELERY_TASKS_KEY)
        raw_workers = await client.hgetall(WORKER_HEARTBEAT_KEY)
        beat = await client.get(BEAT_HEARTBEAT_KEY)
    except Exception as exc:
        logger.warning("Could not read Celery stats from Redis: %s", type(exc).__name__)
        celery_stats.snapshot = None
        return
    tasks = {}
    for field, count in raw_tasks.items():
        field = field.decode() if isinstance(field, bytes) else field
        task, _, state = field.partition("|")
        tasks[(task, state)] = float(count)
    workers = {(k.decode() if isinstance(k, bytes) else k): float(v) for k, v in raw_workers.items()}
    celery_stats.snapshot = {
        "queues": queues, "tasks": tasks, "workers": workers,
        "beat": float(beat) if beat is not None else None,
    }


# --- Backups (#121 writes the status file) -----------------------------------
def read_backup_timestamp(path: str) -> float | None:
    """Unix time of the last successful backup, or None if unknown.

    The file may hold a unix timestamp or an ISO-8601 time; anything else falls
    back to the file's mtime. A missing file is not an error.
    """
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path) as fh:
            text = fh.read().strip()
        try:
            return float(text)
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return os.path.getmtime(path)
    except OSError:
        return None


class BackupCollector(Collector):
    def collect(self) -> Iterable:
        from app.config import settings

        ts = read_backup_timestamp(settings.BACKUP_STATUS_FILE)
        if ts is not None:
            yield GaugeMetricFamily("backup_last_success_timestamp",
                                    "Unix time of the last successful backup (from BACKUP_STATUS_FILE).",
                                    value=ts)


_registered = False


def register_collectors() -> None:
    global _registered
    if not _registered:
        REGISTRY.register(celery_stats)
        REGISTRY.register(BackupCollector())
        _registered = True


register_collectors()


# --- /metrics access control -------------------------------------------------
_FORWARD_HEADERS = ("x-forwarded-for", "x-real-ip", "forwarded")
# RFC 1918 + IPv6 unique-local: Docker/LAN addresses. Loopback is checked separately.
_INTERNAL_NETWORKS = tuple(ipaddress.ip_network(n) for n in
                           ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


def metrics_access_allowed(client_host: str | None, headers: Mapping[str, str], token: str,
                           allow_private: bool) -> bool:
    """Allow a valid bearer token, or a direct (un-proxied) request from a private address.

    Requests that went through Caddy or the Next proxy carry X-Forwarded-For, so they
    never count as "internal" even though they arrive from a Docker-network address.
    """
    auth = headers.get("authorization", "")
    if token and auth.startswith("Bearer ") and hmac.compare_digest(auth[len("Bearer "):], token):
        return True
    if not allow_private or not client_host:
        return False
    if any(h in headers for h in _FORWARD_HEADERS):
        return False
    try:
        ip = ipaddress.ip_address(client_host)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_loopback or any(ip in net for net in _INTERNAL_NETWORKS)
