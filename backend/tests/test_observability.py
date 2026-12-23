"""#123: /metrics access control and content, request IDs, worker/beat health probes."""
import os
import time
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app import readiness
from app.config import settings
from app.observability import metrics_access_allowed, read_backup_timestamp


class FakeRedis:
    def __init__(self):
        self.data = {
            "celery": 3,
            "obs:celery_tasks": {b"ingest_pdf_task|failure": b"2", b"ingest_pdf_task|success": b"5"},
            "obs:worker_heartbeat": {b"celery@w1": b"1700000000.5"},
            "obs:beat_heartbeat": b"1700000001",
        }

    async def llen(self, key):
        return self.data.get(key, 0)

    async def hgetall(self, key):
        return self.data.get(key, {})

    async def get(self, key):
        return self.data.get(key)


@pytest.fixture
def healthy_deps():
    checks = {"surrealdb": AsyncMock(return_value=True), "redis": AsyncMock(return_value=True)}
    with patch.dict(readiness.CHECKS, checks, clear=True), \
         patch("app.readiness.redis_client", new=lambda: FakeRedis()), \
         patch("app.provider_router.router.health_status",
               new=AsyncMock(return_value={"llm": True, "embeddings": True})):
        yield


async def _get(path, client_ip="127.0.0.1", headers=None):
    import server
    transport = httpx.ASGITransport(app=server.app, client=(client_ip, 40000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        return await ac.get(path, headers=headers or {})


# --- access control ------------------------------------------------------------
@pytest.mark.parametrize("host,headers,token,allow_private,expected", [
    ("127.0.0.1", {}, "", True, True),
    ("172.18.0.5", {}, "", True, True),             # docker network, direct scrape
    ("10.1.2.3", {}, "", True, True),
    ("8.8.8.8", {}, "", True, False),           # public address
    ("172.18.0.5", {"x-forwarded-for": "8.8.8.8"}, "", True, False),  # came through Caddy/Next
    ("172.18.0.5", {"forwarded": "for=1.2.3.4"}, "", True, False),
    ("127.0.0.1", {}, "", False, False),            # private access disabled, no token
    ("8.8.8.8", {"authorization": "Bearer s3cret"}, "s3cret", True, True),
    ("8.8.8.8", {"authorization": "Bearer wrong"}, "s3cret", True, False),
    ("8.8.8.8", {"authorization": "Bearer "}, "", True, False),  # empty token never matches
    ("testclient", {}, "", True, False),            # not an IP
    (None, {}, "", True, False),
])
def test_metrics_access_rules(host, headers, token, allow_private, expected):
    assert metrics_access_allowed(host, headers, token, allow_private) is expected


@pytest.mark.asyncio
async def test_metrics_internal_scrape_allowed(healthy_deps):
    await _get("/healthz")  # a labelled metric has no samples until the first request
    resp = await _get("/metrics", client_ip="172.18.0.9")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    body = resp.text
    for name in ("http_requests_total", "http_request_duration_seconds_bucket", "dependency_up",
                 "db_pool_in_flight", "db_query_duration_seconds_bucket", "celery_queue_length",
                 "celery_tasks_total", "ingestion_failures_total", "celery_worker_last_heartbeat_timestamp_seconds",
                 "celery_beat_last_heartbeat_timestamp_seconds", "process_resident_memory_bytes"):
        assert name in body, name
    assert 'dependency_up{dependency="surrealdb"} 1.0' in body
    assert 'celery_queue_length{queue="celery"} 3.0' in body
    assert "ingestion_failures_total 2.0" in body


@pytest.mark.asyncio
async def test_metrics_public_or_proxied_request_forbidden(healthy_deps):
    assert (await _get("/metrics", client_ip="8.8.8.8")).status_code == 403
    proxied = await _get("/metrics", client_ip="172.18.0.2", headers={"X-Forwarded-For": "8.8.8.8"})
    assert proxied.status_code == 403
    assert "http_requests_total" not in proxied.text


@pytest.mark.asyncio
async def test_metrics_token(monkeypatch, healthy_deps):
    monkeypatch.setattr(settings, "METRICS_TOKEN", "a-long-scrape-token")
    ok = await _get("/metrics", client_ip="8.8.8.8", headers={"Authorization": "Bearer a-long-scrape-token"})
    assert ok.status_code == 200
    bad = await _get("/metrics", client_ip="8.8.8.8", headers={"Authorization": "Bearer nope"})
    assert bad.status_code == 403


@pytest.mark.asyncio
async def test_metrics_does_not_need_jwt_but_admin_metrics_does(healthy_deps):
    assert (await _get("/metrics")).status_code == 200
    assert (await _get("/admin/metrics")).status_code == 401


@pytest.mark.asyncio
async def test_route_label_is_templated(healthy_deps):
    await _get("/chat-images/sess1/nope.png")
    body = (await _get("/metrics")).text
    assert 'route="/chat-images/{session_id}/{file_name}"' in body
    assert "sess1" not in body


# --- backup age ---------------------------------------------------------------
def test_backup_timestamp_formats(tmp_path):
    missing = tmp_path / "nope"
    assert read_backup_timestamp(str(missing)) is None
    assert read_backup_timestamp("") is None

    f = tmp_path / "last_success"
    f.write_text("1700000000\n")
    assert read_backup_timestamp(str(f)) == 1700000000.0
    f.write_text("2026-01-02T03:04:05Z")
    assert read_backup_timestamp(str(f)) == 1767323045.0
    f.write_text("garbage")
    assert read_backup_timestamp(str(f)) == pytest.approx(os.path.getmtime(f))


@pytest.mark.asyncio
async def test_backup_gauge_absent_then_present(monkeypatch, tmp_path, healthy_deps):
    status = tmp_path / "last_success"
    monkeypatch.setattr(settings, "BACKUP_STATUS_FILE", str(status))
    body = (await _get("/metrics")).text
    assert "\nbackup_last_success_timestamp " not in body

    status.write_text("1700000000")
    body = (await _get("/metrics")).text
    assert "backup_last_success_timestamp 1.7e+09" in body


# --- request IDs --------------------------------------------------------------
@pytest.mark.asyncio
async def test_request_id_echoed_and_sanitized():
    resp = await _get("/healthz", headers={"X-Request-ID": "abc-123"})
    assert resp.headers["X-Request-ID"] == "abc-123"
    resp = await _get("/healthz", headers={"X-Request-ID": "bad\nid"})
    assert resp.headers["X-Request-ID"] != "bad\nid"
    assert len(resp.headers["X-Request-ID"]) == 12


@pytest.mark.asyncio
async def test_access_log_carries_request_id(caplog):
    import logging
    with caplog.at_level(logging.INFO, logger="server"):
        await _get("/chat-images/s/x.png", headers={"X-Request-ID": "trace-me-1"})
    lines = [r for r in caplog.records if r.name == "server" and "/chat-images" in r.getMessage()]
    assert lines and lines[0].request_id == "trace-me-1"


def test_json_log_format():
    import json
    import logging

    from app.logging_middleware import JsonFormatter, request_id_var

    token = request_id_var.set("rid-42")
    try:
        record = logging.LogRecord("x", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        record.request_id = "rid-42"
        out = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert out["msg"] == "hello world"
    assert out["request_id"] == "rid-42"
    assert out["level"] == "INFO"


def test_uvicorn_logs_use_our_format_and_never_the_query_string(capsys):
    """uvicorn's access lines would put the signature of a chat-image URL in the log."""
    import logging

    from app.logging_middleware import configure_logging

    names = ("", "uvicorn", "uvicorn.error", "uvicorn.access")
    saved = {n: (logging.getLogger(n).handlers[:], logging.getLogger(n).propagate, logging.getLogger(n).level)
             for n in names}
    try:
        for name in names[1:]:  # what uvicorn sets up before importing the app
            logging.getLogger(name).addHandler(logging.StreamHandler())
            logging.getLogger(name).setLevel(logging.INFO)
        configure_logging("json")
        logging.getLogger("uvicorn.error").info("Started")
        logging.getLogger("uvicorn.access").info("GET /chat-images/s/x.png?sig=secret")
    finally:
        for name, (handlers, propagate, level) in saved.items():
            log = logging.getLogger(name)
            log.handlers[:], log.propagate = handlers, propagate
            log.setLevel(level)
    err = capsys.readouterr().err
    assert err.count("Started") == 1 and '"msg": "Started"' in err
    assert "secret" not in err


# --- worker / beat probes -------------------------------------------------------
def test_beat_healthcheck(tmp_path):
    from app.healthcheck import main

    hb = tmp_path / "hb"
    assert main(["beat", "--file", str(hb)]) == 1          # never ticked
    hb.write_text("x")
    assert main(["beat", "--file", str(hb), "--max-age", "60"]) == 0
    old = time.time() - 600
    os.utime(hb, (old, old))
    assert main(["beat", "--file", str(hb), "--max-age", "60"]) == 1


def test_beat_tick_writes_heartbeat(tmp_path, monkeypatch):
    from app import tasks

    hb = tmp_path / "hb"
    monkeypatch.setattr(tasks, "_last_beat_heartbeat", 0.0)
    with patch.object(tasks, "_stats_client") as client:
        tasks.write_beat_heartbeat(str(hb))
    assert hb.exists()
    client.return_value.set.assert_called_once()


def test_worker_healthcheck(monkeypatch):
    from app import healthcheck
    from app.tasks import celery_app

    with patch.object(celery_app.control, "ping", return_value=[{"celery@x": {"ok": "pong"}}]):
        assert healthcheck.main(["worker"]) == 0
    with patch.object(celery_app.control, "ping", return_value=[]):
        assert healthcheck.main(["worker"]) == 1
    with patch.object(celery_app.control, "ping", side_effect=OSError("broker down")):
        assert healthcheck.main(["worker"]) == 1


def test_task_outcomes_recorded_in_redis():
    from app import tasks

    class T:
        name = "app.tasks.ingest_pdf_task"

    with patch.object(tasks, "_stats_client") as client:
        tasks._on_task_failure(sender=T())
        tasks._on_task_success(sender=T())
        client.return_value.hincrby.side_effect = ConnectionError("redis down")
        tasks._on_task_retry(sender=T())  # must not raise
    calls = [c.args for c in client.return_value.hincrby.call_args_list]
    assert ("obs:celery_tasks", "ingest_pdf_task|failure", 1) in calls
    assert ("obs:celery_tasks", "ingest_pdf_task|success", 1) in calls
