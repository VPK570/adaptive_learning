"""The password printed in the README must be useless on a server."""
import subprocess
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from app import accounts
from app.auth import PUBLISHED_PASSWORD, _create_user, authenticate, get_user_by_email, hash_password, token_revoked
from app.config import settings

ROOT = Path(__file__).resolve().parents[2]


@pytest_asyncio.fixture
async def users(surreal_db):
    emails = ["pub-admin@test.com", "own-password@uni.edu", "new-admin@uni.edu"]
    drop = "DELETE user WHERE email IN $emails"
    await surreal_db.query(drop, {"emails": emails})
    await _create_user(emails[0], hash_password(PUBLISHED_PASSWORD), "admin")
    await _create_user(emails[1], hash_password("a-private-one"), "student")
    yield emails
    await surreal_db.query(drop, {"emails": emails})


async def _login(email: str, password: str) -> httpx.Response:
    from server import app
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/auth/login", data={"username": email, "password": password})


@pytest.mark.asyncio
async def test_published_password_is_refused_in_production_only(users, monkeypatch):
    assert (await _login(users[0], PUBLISHED_PASSWORD)).status_code == 200
    monkeypatch.setattr(settings, "ENV", "production")
    refused = await _login(users[0], PUBLISHED_PASSWORD)
    assert refused.status_code == 403 and "access_token" not in refused.json()
    assert (await _login(users[1], "a-private-one")).status_code == 200
    # Not a way to find out which accounts exist or still have it.
    assert (await _login(users[1], PUBLISHED_PASSWORD)).status_code == 401
    assert (await _login("nobody@uni.edu", PUBLISHED_PASSWORD)).status_code == 401


def test_published_password_cannot_be_chosen_in_production(monkeypatch):
    from app.auth import validate_new_password
    validate_new_password(PUBLISHED_PASSWORD)
    monkeypatch.setattr(settings, "ENV", "production")
    with pytest.raises(ValueError, match="publicly known"):
        validate_new_password(PUBLISHED_PASSWORD)


@pytest.mark.asyncio
async def test_replacing_published_passwords_leaves_other_accounts_alone(users):
    import time
    issued = {"iat": int(time.time())}
    rows = {email: (role, password) for email, role, password in await accounts.replace_published_passwords()}
    role, password = rows[users[0]]
    assert role == "admin" and users[1] not in rows
    assert await authenticate(users[0], PUBLISHED_PASSWORD) is None
    assert await authenticate(users[0], password)
    assert token_revoked(issued, await get_user_by_email(users[0])), "existing sessions end"
    assert await authenticate(users[1], "a-private-one")
    assert users[0] not in [r[0] for r in await accounts.replace_published_passwords()], "nothing left to do"


@pytest.mark.asyncio
async def test_first_admin_and_reset(users):
    [(email, role, password)] = await accounts.create_admin(users[2])
    assert role == "admin" and await authenticate(email, password)
    with pytest.raises(ValueError, match="already exists"):
        await accounts.create_admin(users[2])
    [(_, _, second)] = await accounts.reset_password(users[2])
    assert await authenticate(users[2], password) is None and await authenticate(users[2], second)
    with pytest.raises(ValueError, match="No account"):
        await accounts.reset_password("nobody@uni.edu")


@pytest.mark.parametrize(("env", "flag", "created"), [
    ("development", False, False), ("development", True, True), ("production", True, False)])
@pytest.mark.asyncio
async def test_development_accounts_are_opt_in(surreal_db, monkeypatch, env, flag, created):
    from server import app, lifespan
    emails = ["student@test.com", "faculty@test.com", "admin@test.com"]
    await surreal_db.query("DELETE user WHERE email IN $e", {"e": emails})
    monkeypatch.setattr(settings, "ENV", env)
    monkeypatch.setattr(settings, "CREATE_DEV_USERS", flag)
    async with lifespan(app):
        found = [e for e in emails if await get_user_by_email(e)]
    assert found == (emails if created else [])


def test_kept_settings_file_is_never_committed():
    name = "backend/.env.before-20261224T000000Z"
    assert subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", name]).returncode == 0
    assert ".env.before-*" in (ROOT / "backend/.dockerignore").read_text().split()
