"""Ownership records and short-lived signed URLs for uploaded chat images (#116).

`<img src>` cannot send an Authorization header, so GET /chat-images/... is reachable
without a bearer token and the URL signature is the credential: an HMAC over the image id,
its owner, its course and an expiry, keyed from JWT_SECRET. Only images with a `chat_image`
record can be signed, so legacy uploads (no record) are never served.
"""

import hashlib
import hmac
import logging
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.config import settings
from app.db import get_db

logger = logging.getLogger(__name__)

UPLOAD_DIR = Path(settings.UPLOAD_DIR) / "chat"

_KEY_CONTEXT = b"chat-image-url:v1"


def _signing_key() -> bytes | None:
    secret = settings.JWT_SECRET
    if not secret:
        return None
    # Separate key from the JWT key, so a URL signature can never be confused with a token.
    return hmac.new(secret.encode(), _KEY_CONTEXT, hashlib.sha256).digest()


def _signature(key: bytes, image_id: str, user_id: str, course_code: str, exp: int) -> str:
    msg = "\n".join((image_id, user_id, course_code, str(exp))).encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def signed_url(record: dict[str, Any], ttl: int | None = None, now: float | None = None) -> str | None:
    key = _signing_key()
    if key is None:
        return None
    exp = int((now if now is not None else time.time()) + (ttl or settings.CHAT_IMAGE_URL_TTL_SECONDS))
    sig = _signature(key, record["image_id"], record["user_id"], record["course_code"], exp)
    return f"/chat-images/{quote(record['image_id'])}?exp={exp}&sig={sig}"


def verify_signature(record: dict[str, Any], exp: str, sig: str, now: float | None = None) -> bool:
    key = _signing_key()
    if key is None:
        return False
    try:
        exp_i = int(exp)
    except (TypeError, ValueError):
        return False
    if exp_i < (now if now is not None else time.time()):
        return False
    if not isinstance(sig, str) or not sig.isascii():
        # compare_digest raises TypeError on non-ASCII str; a forged sig is a 403, not a 500.
        return False
    expected = _signature(key, record["image_id"], record["user_id"], record["course_code"], exp_i)
    return hmac.compare_digest(expected.encode(), sig.encode())


async def session_belongs_to(user_id: str, course_code: str, session_id: str) -> bool:
    """Sessions have no table of their own: a session belongs to the user unless another
    user (or another course) already wrote messages or images under that id."""
    db = await get_db()
    params = {"sid": session_id, "uid": user_id, "code": course_code}
    for table in ("chat_message", "chat_image"):
        rows = await db.query(
            f"SELECT id FROM {table} WHERE session_id = $sid AND (user_id != $uid OR course_code != $code) LIMIT 1",
            params,
        ) or []
        if rows:
            return False
    return True


async def create_record(image_id: str, user_id: str, course_code: str, session_id: str, path: str) -> dict:
    db = await get_db()
    rows = await db.query(
        "CREATE chat_image CONTENT { image_id: $iid, user_id: $uid, course_code: $code, session_id: $sid, "
        "path: $path } RETURN AFTER",
        {"iid": image_id, "uid": user_id, "code": course_code, "sid": session_id, "path": path},
    ) or []
    return rows[0] if rows else {
        "image_id": image_id, "user_id": user_id, "course_code": course_code, "session_id": session_id, "path": path,
    }


async def get_record(image_id: str) -> dict | None:
    db = await get_db()
    rows = await db.query("SELECT * FROM chat_image WHERE image_id = $iid LIMIT 1", {"iid": image_id}) or []
    return rows[0] if rows else None


async def owned_records(
    user_id: str, course_code: str, image_ids: list[str], session_id: str | None = None,
) -> list[dict]:
    """Records for `image_ids` owned by the user in this course (and session, if given), in request order."""
    ids = [i for i in dict.fromkeys(image_ids) if isinstance(i, str) and i]
    if not ids or not user_id:
        return []
    query = "SELECT * FROM chat_image WHERE image_id IN $ids AND user_id = $uid AND course_code = $code"
    params: dict[str, Any] = {"ids": ids, "uid": user_id, "code": course_code}
    if session_id is not None:
        query += " AND session_id = $sid"
        params["sid"] = session_id
    rows = await (await get_db()).query(query, params) or []
    by_id = {r["image_id"]: r for r in rows}
    return [by_id[i] for i in ids if i in by_id]


async def delete_session_images(user_id: str, course_code: str, session_id: str) -> int:
    """Remove the images a user uploaded in a conversation, rows and files. Returns how many."""
    if not user_id:
        return 0
    rows = await (await get_db()).query(
        "DELETE chat_image WHERE user_id = $uid AND course_code = $code AND session_id = $sid RETURN BEFORE",
        {"uid": user_id, "code": course_code, "sid": session_id},
    ) or []
    for row in rows:
        path = resolve_path(row)
        if path is None:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("could not delete chat image %s: %s", row.get("image_id"), e)
    return len(rows)


def resolve_path(record: dict) -> Path | None:
    root = UPLOAD_DIR.resolve()
    path = (UPLOAD_DIR / record.get("image_id", "")).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return None
    return path
