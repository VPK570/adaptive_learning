"""Auth routes — register and login. Issues JWT tokens.

These two routes must stay PUBLIC (no token required) — you can't have a
token before you log in.
"""


import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr
from slowapi.util import get_remote_address

from app.auth import (
    PUBLISHED_PASSWORD,
    _create_user,
    ahash_password,
    authenticate,
    create_access_token,
    get_user_by_email,
    validate_new_password,
)
from app.config import settings
from app.login_throttle import login_throttle

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    role: str = "student"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    name: str | None = None


@router.post("/register", response_model=TokenResponse)
async def register(body: RegisterRequest):
    if not settings.ALLOW_SELF_REGISTRATION:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-registration is disabled. Contact an administrator.",
        )

    role = "student"

    try:
        validate_new_password(body.password)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    existing = await get_user_by_email(body.email)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    try:
        await _create_user(body.email.lower().strip(), await ahash_password(body.password), role)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))

    token = create_access_token({"sub": body.email.lower().strip(), "role": role})
    return TokenResponse(access_token=token, role=role)


@router.post("/login", response_model=TokenResponse)
async def login(request: Request, form: OAuth2PasswordRequestForm = Depends()):
    # OAuth2PasswordRequestForm uses "username" — we treat it as email.
    ip = get_remote_address(request)
    wait = login_throttle.retry_after(form.username, ip)
    if wait:
        minutes = max(1, round(wait / 60))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed sign-in attempts. Try again in about {minutes} minute"
                   f"{'' if minutes == 1 else 's'}.",
            headers={"Retry-After": str(wait)},
        )
    login_throttle.reserve(form.username, ip)
    try:
        user = await authenticate(form.username, form.password)
    finally:
        login_throttle.release(form.username, ip)
    if not user:
        login_throttle.record_failure(form.username, ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if settings.ENV == "production" and form.password == PUBLISHED_PASSWORD:
        login_throttle.record_failure(form.username, ip)
        logger.error("Refused a sign-in with the published development password: %s", user["email"])
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account still has a publicly known password. Ask your administrator for a new one.",
        )
    if not user.get("is_active", True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled. Contact an administrator.",
        )

    login_throttle.record_success(form.username, ip)
    token = create_access_token({"sub": user["email"], "role": user.get("role", "student")})
    return TokenResponse(access_token=token, role=user.get("role", "student"), name=user.get("name"))
