"""Authentication — password hashing and JWT token handling.

Self-hosted JWT auth (no external provider) so user data stays on
university infrastructure, per the project's privacy requirements.
"""

import asyncio
import logging
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import bcrypt
import jwt
from fastapi import HTTPException, Request, status

from app.config import settings
from app.db import SurrealDBManager

logger = logging.getLogger(__name__)

VALID_ROLES = {"student", "faculty", "admin"}


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode()[:72], hashed.encode())
    except Exception:
        return False


async def ahash_password(plain: str) -> str:
    """bcrypt is ~250 ms of CPU; run it off the event loop so a login burst
    (a whole class signing in at once) doesn't stall every websocket stream."""
    return await asyncio.to_thread(hash_password, plain)


async def averify_password(plain: str, hashed: str) -> bool:
    return await asyncio.to_thread(verify_password, plain, hashed)


def create_access_token(data: dict[str, Any], expires_minutes: Optional[int] = None) -> str:
    """Create a signed JWT. `data` should include the subject and role."""
    to_encode = data.copy()
    minutes = expires_minutes if expires_minutes is not None else settings.JWT_EXPIRE_MINUTES
    now = datetime.now(timezone.utc)
    # iat lets the auth middleware reject tokens issued before the last password change.
    to_encode.update({"exp": now + timedelta(minutes=minutes), "iat": int(now.timestamp())})
    return jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict[str, Any]:
    """Decode and verify a JWT. Raises 401 if invalid or expired."""
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
        return payload
    except jwt.PyJWTError as e:
        logger.info("Token rejected: %s", e)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_user_by_email(email: str) -> Optional[dict[str, Any]]:
    db = await SurrealDBManager.get_db()
    result = await db.query(
        "SELECT * FROM user WHERE email = $email",
        {"email": email.lower().strip()},
    )
    rows = result if result else []
    if not rows:
        return None
    u = rows[0]
    return {
        "id": u.get("user_id"),
        "email": u.get("email"),
        "hashed_password": u.get("hashed_password"),
        "role": u.get("role"),
        "name": u.get("name"),
        "is_active": u.get("is_active", True),
        "created_at": str(u.get("created_at")) if u.get("created_at") else None,
        "password_changed_at": _epoch(u.get("password_changed_at")),
    }


def _epoch(value: Any) -> Optional[float]:
    """A SurrealDB datetime (datetime, or an ISO string from older drivers) as epoch seconds."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def token_revoked(payload: dict[str, Any], user: dict[str, Any]) -> bool:
    """True when the token was issued before the user's last password change.

    `iat` has whole-second resolution, so a token minted in the same second as the change
    (the one returned by the change itself) still passes. Tokens without `iat` predate this
    check and are treated as revoked only once the user has changed their password."""
    changed = user.get("password_changed_at")
    if not changed:
        return False
    iat = payload.get("iat")
    if not isinstance(iat, (int, float)):
        return True
    return iat < int(changed)


# Hash of a random password: verified against when the email is unknown, so a login for a
# missing account costs the same bcrypt time as a wrong password (no user enumeration by timing).
_DUMMY_HASH = bcrypt.hashpw(uuid.uuid4().bytes, bcrypt.gensalt()).decode()


async def authenticate(email: str, password: str) -> Optional[dict[str, Any]]:
    """The user for these credentials, or None. Always pays one bcrypt verification."""
    user = await get_user_by_email(email)
    hashed = (user or {}).get("hashed_password") or _DUMMY_HASH
    ok = await averify_password(password, hashed)
    return user if user and ok else None


# Of the development accounts, and printed in this public repository. In production nobody can sign in
# with it or choose it.
PUBLISHED_PASSWORD = "password123"

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72  # bcrypt ignores everything past 72 bytes


def validate_new_password(password: str) -> None:
    """Raise ValueError with a user-facing message if `password` is not acceptable."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_BYTES} bytes")
    if not password.strip():
        raise ValueError("Password can't be only whitespace")
    if settings.ENV == "production" and password == PUBLISHED_PASSWORD:
        raise ValueError("This password is publicly known. Choose another one")


async def set_password(email: str, new_password: str) -> None:
    """Store a new password hash and revoke every token issued before now."""
    from app.cache import user_cache
    db = await SurrealDBManager.get_db()
    await db.query(
        "UPDATE user SET hashed_password = $pw, password_changed_at = $at WHERE email = $email",
        # App clock, not time::now(): the same clock stamps the token `iat` it is compared with.
        {"pw": await ahash_password(new_password), "at": datetime.now(timezone.utc), "email": email.lower().strip()},
    )
    user_cache.invalidate(email.lower().strip())


def revoke_all_before() -> datetime:
    """`password_changed_at` value that revokes every token issued up to and including now.

    `iat` has whole-second resolution and token_revoked() lets the current second through (for the
    fresh token a self-service change returns), so round up: a token minted this second goes too."""
    return datetime.fromtimestamp(math.floor(datetime.now(timezone.utc).timestamp()) + 1, timezone.utc)


async def get_user_cached(email: str) -> Optional[dict[str, Any]]:
    """Auth-path lookup with a short TTL cache (see app/cache.py)."""
    from app.cache import user_cache
    key = (email or "").lower().strip()
    if not key:
        return None
    user = user_cache.get(key)
    if user is None:
        user = await get_user_by_email(key)
        if user is not None:
            user_cache.set(key, user)
    return user


def is_duplicate_email_error(e: Exception) -> bool:
    """True for a violation of the unique email index (two requests creating one account at once)."""
    return "user_email_idx" in str(e)


async def _create_user(
    email: str,
    hashed_password: str,
    role: str,
    name: Optional[str] = None,
    is_active: bool = True,
) -> dict[str, Any]:
    db = await SurrealDBManager.get_db()
    user_id = str(uuid.uuid4())
    display_name = (name or "").strip() or email.split("@")[0]
    try:
        result = await db.query(
            "CREATE user CONTENT { user_id: $uid, email: $email, hashed_password: $pw, role: $role, name: $name, is_active: $active }",
            {
                "uid": user_id,
                "email": email.lower().strip(),
                "pw": hashed_password,
                "role": role,
                "name": display_name,
                "active": is_active,
            },
        )
    except Exception as e:
        if is_duplicate_email_error(e):
            raise ValueError("An account with this email already exists") from None
        raise
    return result[0]


async def get_current_user_from_request(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_role(*allowed_roles: str):
    async def _checker(request: Request) -> dict[str, Any]:
        user = await get_current_user_from_request(request)
        if user.get("role") not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action",
            )
        return user
    return _checker
