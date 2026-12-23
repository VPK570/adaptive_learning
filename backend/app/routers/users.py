from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import (
    authenticate,
    create_access_token,
    get_current_user_from_request,
    set_password,
    validate_new_password,
)
from app.cache import user_cache
from app.collab import normalize_skills, validate_github_username
from app.db import SurrealDBManager
from app.login_throttle import login_throttle

router = APIRouter()


class UpdateUserRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    # Collaboration profile. Omit a field to leave it unchanged; send "" to clear a text field.
    skills: Optional[list[str]] = None
    github_username: Optional[str] = Field(None, max_length=40)
    reg_no: Optional[str] = Field(None, max_length=20)
    bio: Optional[str] = Field(None, max_length=500)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., max_length=256)
    new_password: str = Field(..., max_length=256)


def _serialize(row):
    return {
        "id": row.get("user_id"),
        "email": row.get("email"),
        "role": row.get("role"),
        "name": row.get("name") or row.get("email", "").split("@")[0],
        "created_at": str(row.get("created_at")) if row.get("created_at") else None,
        "skills": row.get("skills") or [],
        "github_username": row.get("github_username"),
        "reg_no": row.get("reg_no"),
        "bio": row.get("bio"),
    }


def _build_updates(body: UpdateUserRequest) -> dict:
    """Validate the request into a {field: value} map. None means clear the field."""
    updates: dict = {}
    if body.name is not None:
        updates["name"] = body.name
    if body.skills is not None:
        updates["skills"] = normalize_skills(body.skills)
    if body.github_username is not None:
        gh = body.github_username.strip()
        updates["github_username"] = validate_github_username(gh) if gh else None
    if body.reg_no is not None:
        reg = body.reg_no.strip().upper()
        if reg and not reg.isalnum():
            raise ValueError("Registration number must be letters and digits only")
        updates["reg_no"] = reg or None
    if body.bio is not None:
        updates["bio"] = body.bio.strip() or None
    return updates


@router.get("/users/me")
async def get_current_user(user: dict = Depends(get_current_user_from_request)):
    db = await SurrealDBManager.get_db()
    result = await db.query("SELECT * FROM user WHERE email = $email", {"email": user["email"]})
    rows = result if result else []
    if not rows:
        raise HTTPException(404, "User not found")
    return _serialize(rows[0])


@router.put("/users/me")
async def update_current_user(body: UpdateUserRequest, user: dict = Depends(get_current_user_from_request)):
    email = user["email"]
    db = await SurrealDBManager.get_db()
    try:
        updates = _build_updates(body)
    except ValueError as e:
        raise HTTPException(422, str(e))

    if updates:
        # Field names come from the fixed set in _build_updates, never from the client.
        assignments = ", ".join(
            f"{field} = NONE" if value is None else f"{field} = ${field}" for field, value in updates.items()
        )
        params = {k: v for k, v in updates.items() if v is not None}
        params["email"] = email
        result = await db.query(f"UPDATE user SET {assignments} WHERE email = $email RETURN AFTER", params)
        user_cache.invalidate(email.lower().strip())
    else:
        result = await db.query("SELECT * FROM user WHERE email = $email", {"email": email})

    rows = result if result else []
    if not rows:
        raise HTTPException(404, "User not found")
    return _serialize(rows[0])


@router.post("/users/me/password")
async def change_password(body: ChangePasswordRequest, user: dict = Depends(get_current_user_from_request)):
    """Change your own password. Every other session is signed out (tokens issued before now
    stop working); the response carries a fresh token for this one. Wrong current passwords are
    limited per account, like sign-in failures."""
    email = user["email"]
    wait = login_throttle.reauth_retry_after(email)
    if wait:
        minutes = max(1, round(wait / 60))
        raise HTTPException(
            429,
            f"Too many incorrect passwords. Try again in about {minutes} minute{'' if minutes == 1 else 's'}.",
            headers={"Retry-After": str(wait)},
        )
    login_throttle.reauth_reserve(email)
    try:
        verified = await authenticate(email, body.current_password)
    except BaseException:
        login_throttle.reauth_release(email)
        raise
    if not verified:
        raise HTTPException(400, "Current password is incorrect")
    login_throttle.reauth_clear(email)
    if body.new_password == body.current_password:
        raise HTTPException(400, "New password must be different from the current one")
    try:
        validate_new_password(body.new_password)
    except ValueError as e:
        raise HTTPException(400, str(e))
    await set_password(user["email"], body.new_password)
    token = create_access_token({"sub": user["email"], "role": user.get("role", "student")})
    return {"access_token": token, "token_type": "bearer"}
