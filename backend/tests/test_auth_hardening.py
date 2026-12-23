"""Password change, session revocation, login throttling and admin self-lockout guards."""
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest

from app.auth import create_access_token, token_revoked, validate_new_password
from app.cache import user_cache
from app.login_throttle import LoginThrottle
from tests.conftest import auth_headers


def _client():
    from server import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _login(ac, email, password):
    return await ac.post("/auth/login", data={"username": email, "password": password})


# ------------------------------------------------------------------ unit

def test_token_revoked_compares_iat_with_password_change():
    changed = datetime.now(timezone.utc).timestamp()
    user = {"password_changed_at": changed}
    assert token_revoked({"iat": int(changed) - 10}, user) is True
    assert token_revoked({"iat": int(changed)}, user) is False      # same second: the new token
    assert token_revoked({"iat": int(changed) + 5}, user) is False
    assert token_revoked({}, user) is True                         # pre-iat token after a change
    assert token_revoked({}, {"password_changed_at": None}) is False


def test_tokens_carry_iat():
    from jose import jwt

    from app.config import settings
    payload = jwt.decode(create_access_token({"sub": "a@b.c"}), settings.JWT_SECRET,
                         algorithms=[settings.JWT_ALGORITHM])
    assert abs(payload["iat"] - time.time()) < 5


@pytest.mark.parametrize("pw,ok", [("short", False), ("        ", False), ("x" * 73, False),
                                    ("goodpassword", True), ("é" * 36, True), ("é" * 37, False)])
def test_validate_new_password(pw, ok):
    if ok:
        validate_new_password(pw)
    else:
        with pytest.raises(ValueError):
            validate_new_password(pw)


def test_throttle_locks_account_ip_pair_only():
    t = LoginThrottle(per_account=3, per_ip=100, window_s=60)
    for _ in range(3):
        assert t.retry_after("a@x.com", "1.1.1.1") == 0
        t.record_failure("A@x.com ", "1.1.1.1")              # normalised email
    assert t.retry_after("a@x.com", "1.1.1.1") > 0
    assert t.retry_after("a@x.com", "2.2.2.2") == 0          # owner elsewhere is not locked out
    assert t.retry_after("b@x.com", "1.1.1.1") == 0


def test_throttle_ip_ceiling_and_success_reset():
    t = LoginThrottle(per_account=50, per_ip=4, window_s=60)
    for i in range(4):
        t.record_failure(f"u{i}@x.com", "9.9.9.9")
    assert t.retry_after("new@x.com", "9.9.9.9") > 0
    t2 = LoginThrottle(per_account=2, per_ip=100, window_s=60)
    t2.record_failure("a@x.com", "1.1.1.1")
    t2.record_success("a@x.com", "1.1.1.1")
    t2.record_failure("a@x.com", "1.1.1.1")
    assert t2.retry_after("a@x.com", "1.1.1.1") == 0


def test_throttle_window_expires():
    t = LoginThrottle(per_account=1, per_ip=100, window_s=10)
    with patch("app.login_throttle.time.monotonic", return_value=1000.0):
        t.record_failure("a@x.com", "1.1.1.1")
        assert t.retry_after("a@x.com", "1.1.1.1") > 0
    with patch("app.login_throttle.time.monotonic", return_value=1011.0):
        assert t.retry_after("a@x.com", "1.1.1.1") == 0


# ------------------------------------------------------------------ API

@pytest.mark.asyncio
async def test_change_password_revokes_old_tokens(surreal_db, make_user):
    user = await make_user("pw@test.com", "student")
    # `old` is minted now (it makes the change); `stale` was issued two minutes ago.
    old = create_access_token({"sub": user["email"], "role": "student"})
    stale = {"Authorization": "Bearer " + _token_issued_at(user, -120)}
    async with _client() as ac:
        r = await ac.post("/users/me/password", headers={"Authorization": f"Bearer {old}"},
                          json={"current_password": "wrong-password", "new_password": "brandnew123"})
        assert r.status_code == 400
        r = await ac.post("/users/me/password", headers={"Authorization": f"Bearer {old}"},
                          json={"current_password": "password123", "new_password": "password123"})
        assert r.status_code == 400
        r = await ac.post("/users/me/password", headers={"Authorization": f"Bearer {old}"},
                          json={"current_password": "password123", "new_password": "brandnew123"})
        assert r.status_code == 200, r.text
        fresh = r.json()["access_token"]
        user_cache.invalidate()

        assert (await ac.get("/users/me", headers=stale)).status_code == 401
        assert (await ac.get("/users/me", headers={"Authorization": f"Bearer {fresh}"})).status_code == 200

        assert (await _login(ac, user["email"], "password123")).status_code == 401
        assert (await _login(ac, user["email"], "brandnew123")).status_code == 200


def _token_issued_at(user, offset_s):
    from jose import jwt

    from app.config import settings
    now = datetime.now(timezone.utc) + timedelta(seconds=offset_s)
    return jwt.encode({"sub": user["email"], "role": user["role"], "iat": int(now.timestamp()),
                       "exp": now + timedelta(hours=1)}, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


@pytest.mark.asyncio
async def test_admin_password_reset_revokes_sessions(surreal_db, make_user):
    admin = await make_user("adm@test.com", "admin")
    student = await make_user("stu@test.com", "student")
    stale = {"Authorization": "Bearer " + _token_issued_at(student, -120)}
    async with _client() as ac:
        assert (await ac.get("/users/me", headers=stale)).status_code == 200
        r = await ac.patch(f"/admin/users/{student['id']}", headers=auth_headers(admin),
                           json={"password": "resetpass99"})
        assert r.status_code == 200, r.text
        user_cache.invalidate()
        assert (await ac.get("/users/me", headers=stale)).status_code == 401


@pytest.mark.asyncio
async def test_admin_cannot_lock_themselves_out(surreal_db, make_user):
    admin = await make_user("self@test.com", "admin")
    other = await make_user("other-admin@test.com", "admin")
    async with _client() as ac:
        r = await ac.patch(f"/admin/users/{admin['id']}", headers=auth_headers(admin), json={"role": "student"})
        assert r.status_code == 400
        r = await ac.patch(f"/admin/users/{admin['id']}", headers=auth_headers(admin), json={"is_active": False})
        assert r.status_code == 400
        # Another admin still can.
        r = await ac.patch(f"/admin/users/{admin['id']}", headers=auth_headers(other), json={"role": "faculty"})
        assert r.status_code == 200
        assert r.json()["role"] == "faculty"


@pytest.mark.asyncio
async def test_login_is_throttled_after_repeated_failures(surreal_db, make_user, monkeypatch):
    from app.login_throttle import login_throttle
    monkeypatch.setattr(login_throttle.account, "limit", 3)
    user = await make_user("brute@test.com", "student")
    async with _client() as ac:
        for _ in range(3):
            assert (await _login(ac, user["email"], "nope-nope")).status_code == 401
        r = await _login(ac, user["email"], "password123")   # even the right password waits
        assert r.status_code == 429
        assert int(r.headers["Retry-After"]) > 0
        # Unknown accounts get the same 401 as a wrong password.
        assert (await _login(ac, "ghost@test.com", "whatever1")).status_code == 401
