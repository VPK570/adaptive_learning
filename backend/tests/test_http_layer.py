"""The HTTP layer in server.py: middleware order, body limits, error responses, client IP trust."""
import json
import logging
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

import server
from app.auth import create_access_token
from app.validation import MAX_FILE_SIZE

ORIGIN = server.settings.CORS_ORIGINS.split(",")[0].strip()
USER = {"email": "test@test.com", "role": "faculty", "is_active": True}


@pytest.fixture
def auth():
    with patch("server.get_user_cached", new=AsyncMock(return_value=dict(USER))):
        yield {"Authorization": f"Bearer {create_access_token({'sub': USER['email'], 'role': 'faculty'})}"}


async def _request(method, path, app=None, client=("127.0.0.1", 40000), **kwargs):
    transport = httpx.ASGITransport(app=app or server.app, client=client, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        return await ac.request(method, path, **kwargs)


def _failing_courses(exc):
    """GET /courses is any authenticated route; make its first call blow up."""
    return patch("app.routers.courses.get_visible_courses", new=AsyncMock(side_effect=exc))


# --------------------------------------------------------------------- body limit

class _Chunks:
    """A body with no Content-Length that records how much of it was actually read."""

    def __init__(self, total, head=b"", size=256 * 1024):
        self.total, self.head, self.size, self.sent = total, head, size, 0

    async def __aiter__(self):
        if self.head:
            yield self.head
        while self.sent < self.total:
            self.sent += self.size
            yield b"a" * self.size


MULTIPART = {"Content-Type": "multipart/form-data; boundary=XX"}
FILE_PART = (b'--XX\r\nContent-Disposition: form-data; name="course_code"\r\n\r\nCS1\r\n'
             b'--XX\r\nContent-Disposition: form-data; name="file"; filename="a.pdf"\r\n'
             b'Content-Type: application/pdf\r\n\r\n')


@pytest.mark.asyncio
async def test_chunked_upload_is_cut_off_at_the_limit(auth):
    body = _Chunks(MAX_FILE_SIZE * 3, head=FILE_PART)
    resp = await _request("POST", "/curriculum", content=body, headers={**auth, **MULTIPART})
    assert "content-length" not in resp.request.headers
    assert resp.status_code == 413
    assert "File size exceeds limit" in resp.json()["detail"]
    assert body.sent <= MAX_FILE_SIZE + 2 * body.size  # stopped reading, didn't drain the rest


@pytest.mark.asyncio
async def test_public_json_route_cannot_be_fed_a_huge_body():
    body = _Chunks(MAX_FILE_SIZE)
    resp = await _request("POST", "/auth/register", content=body, headers={"Content-Type": "application/json"})
    assert resp.status_code == 413
    assert body.sent <= server.MAX_BODY_SIZE + 2 * body.size


@pytest.mark.asyncio
async def test_declared_length_is_checked_for_every_method(auth):
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        resp = await _request(method, "/courses", content=b"x" * (server.MAX_BODY_SIZE + 1), headers=auth)
        assert resp.status_code == 413, method
        assert resp.json()["detail"] == "Request body is too large"


@pytest.mark.asyncio
async def test_small_chunked_body_passes(auth):
    async def body():
        yield b'{"course_code": "CS1"'
        yield b"}"

    resp = await _request("POST", "/courses", content=body(), headers={**auth, "Content-Type": "application/json"})
    assert resp.status_code == 422  # parsed; course_name is missing


# --------------------------------------------------------------------- middleware order

@pytest.mark.asyncio
async def test_early_responses_carry_cors_and_request_id(auth):
    cross = {"Origin": ORIGIN}
    unauthorized = await _request("GET", "/courses", headers=cross)
    assert unauthorized.status_code == 401
    too_big = await _request("POST", "/courses", content=b"x" * (server.MAX_BODY_SIZE + 1), headers={**auth, **cross})
    assert too_big.status_code == 413
    with _failing_courses(RuntimeError("boom")):
        crashed = await _request("GET", "/courses", headers={**auth, **cross, "X-Request-ID": "trace-1"})
    assert crashed.status_code == 500
    assert crashed.headers["X-Request-ID"] == "trace-1"
    for resp in (unauthorized, too_big, crashed):
        assert resp.headers["access-control-allow-origin"] == ORIGIN


@pytest.mark.asyncio
async def test_preflight_needs_no_token():
    resp = await _request("OPTIONS", "/courses", headers={
        "Origin": ORIGIN, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"})
    assert resp.status_code == 200
    assert (await _request("OPTIONS", "/courses", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})).status_code == 400


def test_public_paths_match_whole_segments():
    assert server._is_public("/auth/login") and server._is_public("/healthz")
    for path in ("/authors", "/healthy", "/docsearch", "/metricsx", "/courses"):
        assert not server._is_public(path), path


# --------------------------------------------------------------------- errors

@pytest.mark.asyncio
async def test_unexpected_error_details_stay_in_the_log(auth, caplog):
    with _failing_courses(RuntimeError("secret ws://db:8000")), caplog.at_level(logging.ERROR, logger="server"):
        resp = await _request("GET", "/courses", headers=auth)
    assert resp.status_code == 500
    assert resp.json() == {"detail": "Internal server error"}
    assert "secret ws://db:8000" in caplog.text


@pytest.mark.asyncio
async def test_only_our_own_value_errors_reach_the_client(auth):
    from app import provider_router, validation

    with _failing_courses(lambda *a, **k: validation.validate_id("bad id!")):
        ours = await _request("GET", "/courses", headers=auth)
    assert ours.status_code == 400
    assert "invalid characters" in ours.json()["detail"]

    with _failing_courses(lambda *a, **k: json.loads("{secret")):
        parse_error = await _request("GET", "/courses", headers=auth)
    assert parse_error.status_code == 500
    assert parse_error.json() == {"detail": "Internal server error"}

    with _failing_courses(provider_router.ProviderTransientError("[chat] HTTP 503: upstream key=abc")):
        provider = await _request("GET", "/courses", headers=auth)
    assert provider.status_code == 502
    assert "key=abc" not in provider.text


SECRET = "hunter2-hunter2"


@pytest.mark.asyncio
@pytest.mark.parametrize("path,kwargs,field", [
    # A missing field makes pydantic report the whole object as its input.
    ("/auth/register", {"json": {"password": SECRET}}, "email"),
    ("/auth/register", {"json": {"email": "a@test.edu", "password": [SECRET]}}, "password"),
    ("/users/me/password", {"json": {"current_password": SECRET, "new_password": SECRET * 40}}, "new_password"),
    ("/users/me/password", {"json": SECRET}, "body"),
    ("/admin/users", {"json": {"password": SECRET, "role": "student"}}, "email"),
    ("/auth/login", {"data": {"password": SECRET}}, "username"),
    ("/auth/register", {"content": '{"password": "%s"' % SECRET, "headers": {"Content-Type": "application/json"}}, None),
])
async def test_validation_errors_do_not_echo_the_request(caplog, path, kwargs, field):
    admin = {"email": "root@test.edu", "role": "admin", "is_active": True}
    token = create_access_token({"sub": admin["email"], "role": "admin"})
    headers = {**kwargs.pop("headers", {}), "Authorization": f"Bearer {token}"}
    with patch("server.get_user_cached", new=AsyncMock(return_value=admin)), caplog.at_level(logging.DEBUG):
        resp = await _request("POST", path, headers=headers, **kwargs)
    assert resp.status_code == 422
    assert SECRET not in resp.text
    assert SECRET not in caplog.text
    detail = resp.json()["detail"]
    assert detail and all(set(e) == {"type", "loc", "msg"} for e in detail)  # what lib/errors.ts reads
    if field:
        assert field in [e["loc"][-1] for e in detail]


@pytest.mark.asyncio
async def test_database_outage_is_503_not_a_sign_out():
    """The frontend signs the user out on a 401, so a database blip must not produce one."""
    token = create_access_token({"sub": USER["email"], "role": "faculty"})
    with patch("server.get_user_cached", new=AsyncMock(side_effect=ConnectionError("db down"))):
        resp = await _request("GET", "/courses", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 503
        assert resp.headers["Retry-After"]
        assert "db down" not in resp.text
        bad = await _request("GET", "/courses", headers={"Authorization": "Bearer nope"})
        assert bad.status_code == 401


@pytest.mark.asyncio
async def test_dependency_errors_in_a_route_are_503(auth):
    for exc in (ConnectionError("ws://db"), TimeoutError("Timed out after 30s")):
        with _failing_courses(exc):
            resp = await _request("GET", "/courses", headers=auth)
        assert resp.status_code == 503
        assert str(exc) not in resp.text


@pytest.mark.asyncio
async def test_http_exceptions_are_untouched(auth):
    with _failing_courses(HTTPException(404, "No such course")):
        resp = await _request("GET", "/courses", headers=auth)
    assert (resp.status_code, resp.json()) == (404, {"detail": "No such course"})


@pytest.mark.asyncio
async def test_path_cannot_forge_a_log_line(caplog):
    with caplog.at_level(logging.INFO, logger="server"):
        await _request("GET", "/x%0A2026-01-01%20ERROR%20forged")
    lines = [r.getMessage() for r in caplog.records if "forged" in r.getMessage()]
    assert lines and all("\n" not in line for line in lines)


# --------------------------------------------------------------------- rate limit storage

@pytest.mark.asyncio
async def test_rate_limiter_survives_a_redis_outage(auth):
    # Port 1 refuses connections, like a stopped Redis.
    dead = server._build_limiter("redis://127.0.0.1:1/0")
    with patch.dict(server.app.state._state, {"limiter": dead}), \
         patch("app.routers.courses.get_visible_courses", new=AsyncMock(return_value=[])):
        for _ in range(3):
            assert (await _request("GET", "/courses", headers=auth)).status_code == 200


# --------------------------------------------------------------------- client IP

REPO = Path(__file__).resolve().parents[2]
TRUSTED = re.search(r"^ENV FORWARDED_ALLOW_IPS=(\S+)", (REPO / "backend" / "Dockerfile").read_text(), re.M)


async def _seen_ip(peer, forwarded):
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["client"][0])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    assert TRUSTED, "backend/Dockerfile must set FORWARDED_ALLOW_IPS"
    headers = {"X-Forwarded-For": forwarded} if forwarded else {}
    await _request("GET", "/", app=ProxyHeadersMiddleware(app, trusted_hosts=TRUSTED.group(1)),
                   client=(peer, 1), headers=headers)
    return seen[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("peer,forwarded,expected", [
    ("172.18.0.7", "203.0.113.9", "203.0.113.9"),                       # Caddy on the compose network
    ("192.168.96.4", "10.20.30.40", "10.20.30.40"),                     # campus LAN client
    ("172.18.0.7", "1.1.1.1, 203.0.113.9, 127.0.0.1", "203.0.113.9"),   # spoofed entry through cloudflared
    ("203.0.113.9", "1.1.1.1", "203.0.113.9"),                          # not a proxy: header ignored
    ("172.18.0.7", None, "172.18.0.7"),
])
async def test_client_ip_behind_the_proxies(peer, forwarded, expected):
    assert await _seen_ip(peer, forwarded) == expected


def test_caddy_only_accepts_forwarded_headers_from_loopback():
    """Trusting private ranges here would let any campus machine pick its own X-Forwarded-For."""
    text = (REPO / "Caddyfile").read_text()
    m = re.search(r"trusted_proxies static (.+)", text)
    assert m and m.group(1).strip() == "{$TRUSTED_PROXIES:127.0.0.1/32 ::1/128}"
