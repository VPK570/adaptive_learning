"""Collaboration core: projects, membership, notifications.

This is the shared base that the VIT Collab Hub features are ported onto
(see docs/COLLAB_PORT.md). Routers should go through these helpers instead of
querying the `project`, `project_member` and `notification` tables directly,
so access rules live in one place.

Identities are user emails, matching `enrollment.student_id` and `course.owner_email`.
"""

import asyncio
import random
import re
import secrets
import uuid
from typing import Any, Optional
from weakref import WeakValueDictionary

from fastapi import Depends, HTTPException, Request, status

from app.auth import get_current_user_from_request
from app.config import settings
from app.db import SurrealDBManager

PROJECT_KINDS = {"student", "faculty"}
PROJECT_STATUSES = {"active", "completed", "archived"}
MEMBER_ROLES = {"owner", "member", "mentor"}

MAX_SKILLS = 30
MAX_SKILL_LEN = 40
_JOIN_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
_JOIN_CODE_LEN = 6
_GITHUB_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")
_WRITE_ATTEMPTS = 8

# Joins to one project run one at a time (the API is a single process). The UNIQUE seat index
# is not enough: SurrealDB 3.1.5 in memory mode sometimes accepts two simultaneous rows with the same key.
_join_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


# --------------------------------------------------------------------------- write errors

def _statement_error(raw: Any) -> Optional[dict[str, Any]]:
    """The failing statement of a `query_raw` response, or None if every statement succeeded.

    In a failed transaction every later statement reports "not executed due to a failed
    transaction"; this returns the one that actually failed."""
    if not isinstance(raw, dict):
        return {"kind": "Unexpected", "result": repr(raw)}
    if raw.get("error"):
        err = raw["error"]
        return err if isinstance(err, dict) else {"kind": "Error", "result": str(err)}
    errors = [r for r in raw.get("result") or [] if not isinstance(r, dict) or r.get("status") != "OK"]
    if not errors:
        return None
    real = [e for e in errors if "failed transaction" not in str(e.get("result"))
            and "Cannot COMMIT" not in str(e.get("result"))]
    return (real or errors)[0]


def _violates(err: dict[str, Any], *indexes: str) -> bool:
    """True if `err` is a UNIQUE violation of one of the named indexes.

    SurrealDB reports these as "Database index `<name>` already contains ...". Matching the
    exact index name means an unrelated failure is never mistaken for a duplicate."""
    msg = str(err.get("result") or err.get("message") or "")
    return any(f"index `{name}` already contains" in msg for name in indexes)


def _is_write_conflict(err: dict[str, Any]) -> bool:
    """Two transactions touched the same keys at once; the loser should retry (as rewards.py does)."""
    return "conflict" in str(err.get("result") or err.get("message") or "").lower()


async def _retry_pause(attempt: int) -> None:
    await asyncio.sleep(random.uniform(0.002, 0.01) * (attempt + 1))


# --------------------------------------------------------------------------- flag

def require_collab_enabled() -> None:
    """Router dependency: collab endpoints 404 while COLLAB_ENABLED is off."""
    if not settings.COLLAB_ENABLED:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")


# --------------------------------------------------------------------------- profile validation

def normalize_skills(skills: list[str]) -> list[str]:
    """Trim, drop empties and case-insensitive duplicates, keep the first spelling."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in skills:
        s = " ".join(str(raw).split())
        if not s:
            continue
        if len(s) > MAX_SKILL_LEN:
            raise ValueError(f"Skill '{s[:20]}…' is longer than {MAX_SKILL_LEN} characters")
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    if len(out) > MAX_SKILLS:
        raise ValueError(f"At most {MAX_SKILLS} skills")
    return out


def validate_github_username(name: str) -> str:
    name = name.strip().lstrip("@")
    if not _GITHUB_RE.match(name):
        raise ValueError("Invalid GitHub username")
    return name


# --------------------------------------------------------------------------- projects

def generate_join_code() -> str:
    return "".join(secrets.choice(_JOIN_CODE_ALPHABET) for _ in range(_JOIN_CODE_LEN))


def serialize_project(row: dict[str, Any], member_count: Optional[int] = None) -> dict[str, Any]:
    out = {
        "id": row.get("project_id"),
        "title": row.get("title"),
        "description": row.get("description", ""),
        "kind": row.get("kind"),
        "status": row.get("status"),
        "owner_email": row.get("owner_email"),
        "course_code": row.get("course_code"),
        "topic_names": row.get("topic_names", []),
        "required_skills": row.get("required_skills", []),
        "max_members": row.get("max_members"),
        "join_code": row.get("join_code"),
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
    }
    if member_count is not None:
        out["member_count"] = member_count
    return out


async def create_project(
    owner: dict[str, Any],
    title: str,
    description: str = "",
    kind: str = "student",
    course_code: Optional[str] = None,
    topic_names: Optional[list[str]] = None,
    required_skills: Optional[list[str]] = None,
    max_members: Optional[int] = None,
) -> dict[str, Any]:
    """Create a project and make the creator its owner. Returns the raw row."""
    title = title.strip()
    if not title:
        raise ValueError("Title is required")
    if kind not in PROJECT_KINDS:
        raise ValueError(f"kind must be one of {sorted(PROJECT_KINDS)}")
    if kind == "faculty" and owner.get("role") not in ("faculty", "admin"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only faculty can create faculty projects")
    cap = settings.PROJECT_MAX_MEMBERS if max_members is None else max_members
    if not 1 <= cap <= 50:
        raise ValueError("max_members must be between 1 and 50")

    db = await SurrealDBManager.get_db()
    project_id = str(uuid.uuid4())
    params = {
        "pid": project_id, "title": title, "desc": description.strip(), "kind": kind,
        "owner": owner["email"], "cc": course_code, "topics": topic_names or [],
        "skills": normalize_skills(required_skills or []), "cap": cap,
    }
    # The project and its owner's membership are written in one transaction, so a failure
    # never leaves a project without an owner. join_code is UNIQUE: on the rare collision
    # (or a write conflict) the whole transaction rolls back and we retry with a new code.
    for attempt in range(_WRITE_ATTEMPTS):
        params["code"] = generate_join_code()
        raw = await db.query_raw(
            "BEGIN TRANSACTION;"
            "CREATE project CONTENT { project_id: $pid, title: $title, description: $desc, kind: $kind, "
            "owner_email: $owner, course_code: $cc, topic_names: $topics, required_skills: $skills, "
            "max_members: $cap, join_code: $code };"
            "CREATE project_member CONTENT { project_id: $pid, user_email: $owner, role: 'owner', seat: '1' };"
            "COMMIT TRANSACTION;",
            params,
        )
        err = _statement_error(raw)
        if err is None:
            # Results line up with statements; BEGIN/COMMIT may or may not report one.
            created = [r["result"][0] for r in raw["result"] if isinstance(r.get("result"), list) and r["result"]]
            return next(row for row in created if "join_code" in row)
        if not (_violates(err, "project_join_code_idx") or _is_write_conflict(err)):
            raise RuntimeError(f"Could not create project: {err.get('result') or err}")
        await _retry_pause(attempt)
    raise RuntimeError("Could not allocate a unique join code")


async def get_project(project_id: str) -> Optional[dict[str, Any]]:
    db = await SurrealDBManager.get_db()
    rows = await db.query("SELECT * FROM project WHERE project_id = $pid LIMIT 1", {"pid": project_id})
    return rows[0] if rows else None


async def get_project_by_code(code: str) -> Optional[dict[str, Any]]:
    db = await SurrealDBManager.get_db()
    rows = await db.query(
        "SELECT * FROM project WHERE join_code = $c LIMIT 1", {"c": code.strip().upper()},
    )
    return rows[0] if rows else None


async def get_member_role(project_id: str, email: str) -> Optional[str]:
    db = await SurrealDBManager.get_db()
    rows = await db.query(
        "SELECT role FROM project_member WHERE project_id = $pid AND user_email = $e LIMIT 1",
        {"pid": project_id, "e": email},
    )
    return rows[0]["role"] if rows else None


async def list_members(project_id: str) -> list[dict[str, Any]]:
    db = await SurrealDBManager.get_db()
    rows = await db.query(
        "SELECT user_email, role, joined_at FROM project_member WHERE project_id = $pid ORDER BY joined_at",
        {"pid": project_id},
    )
    return [
        {"email": r["user_email"], "role": r["role"], "joined_at": str(r.get("joined_at") or "")}
        for r in rows or []
    ]


async def list_projects_for_user(email: str) -> list[dict[str, Any]]:
    """Projects the user belongs to (any role), newest first."""
    db = await SurrealDBManager.get_db()
    member_rows = await db.query("SELECT project_id FROM project_member WHERE user_email = $e", {"e": email})
    ids = [r["project_id"] for r in member_rows or []]
    if not ids:
        return []
    rows = await db.query("SELECT * FROM project WHERE project_id IN $ids ORDER BY created_at DESC", {"ids": ids})
    return rows or []


async def add_member(project_id: str, email: str, role: str = "member") -> dict[str, Any]:
    """Add a user to a project, enforcing the member cap atomically.

    Mentors do not count toward the cap. Raises ValueError if the user is
    already a member or the project is full, LookupError if it doesn't exist.
    """
    if role not in MEMBER_ROLES:
        raise ValueError(f"role must be one of {sorted(MEMBER_ROLES)}")
    async with _join_locks.setdefault(project_id, asyncio.Lock()):
        return await _add_member(project_id, email, role)


async def _add_member(project_id: str, email: str, role: str) -> dict[str, Any]:
    project = await get_project(project_id)
    if not project:
        raise LookupError("Project not found")
    if project.get("status") != "active":
        raise ValueError("Project is not accepting members")
    if await get_member_role(project_id, email):
        raise ValueError("Already a member of this project")

    if role == "mentor":
        # Mentors don't take a numbered seat, so give them one that's unique per user.
        for attempt in range(_WRITE_ATTEMPTS):
            if await _create_member(project_id, email, role, f"mentor:{email}"):
                return project
            # Rejected: either added concurrently (then report it like any other duplicate)
            # or a write conflict with another join (then try again).
            if await get_member_role(project_id, email):
                raise ValueError("Already a member of this project")
            await _retry_pause(attempt)
        raise RuntimeError("Could not add mentor: too many concurrent writes")

    # Each non-mentor member holds a numbered seat "1".."max_members", and
    # (project_id, seat) is UNIQUE, which backs up the lock in add_member.
    db = await SurrealDBManager.get_db()
    seats = [str(n) for n in range(1, project["max_members"] + 1)]
    for attempt in range(len(seats) + _WRITE_ATTEMPTS):
        rows = await db.query("SELECT seat FROM project_member WHERE project_id = $pid", {"pid": project_id})
        taken = {r["seat"] for r in rows or []}
        free = next((s for s in seats if s not in taken), None)
        if free is None:
            raise ValueError("Project is full")
        if await _create_member(project_id, email, role, free):
            return project
        # Lost the race for that seat (or joined concurrently): re-check and try the next one.
        if await get_member_role(project_id, email):
            raise ValueError("Already a member of this project")
        await _retry_pause(min(attempt, _WRITE_ATTEMPTS - 1))
    # Never saw a full project, only conflicts: don't claim there is no seat.
    raise RuntimeError("Could not join: too many concurrent writes")


async def _create_member(project_id: str, email: str, role: str, seat: str) -> bool:
    """Insert a membership row. False if it lost to another write: the seat or the user is
    already taken (a UNIQUE index rejected it), or a concurrent transaction conflicted.
    Any other database error raises."""
    db = await SurrealDBManager.get_db()
    raw = await db.query_raw(
        "CREATE project_member CONTENT { project_id: $pid, user_email: $e, role: $role, seat: $seat }",
        {"pid": project_id, "e": email, "role": role, "seat": seat},
    )
    err = _statement_error(raw)
    if err is None:
        return True
    if _violates(err, "project_member_seat_idx", "project_member_unique") or _is_write_conflict(err):
        return False
    raise RuntimeError(f"Could not add project member: {err.get('result') or err}")


async def join_by_code(code: str, user: dict[str, Any]) -> dict[str, Any]:
    project = await get_project_by_code(code)
    if not project:
        raise LookupError("Invalid join code")
    return await add_member(project["project_id"], user["email"], "member")


async def remove_member(project_id: str, email: str) -> None:
    db = await SurrealDBManager.get_db()
    if await get_member_role(project_id, email) == "owner":
        raise ValueError("The owner cannot be removed")
    await db.query(
        "DELETE project_member WHERE project_id = $pid AND user_email = $e", {"pid": project_id, "e": email},
    )


async def ensure_project_access(user: dict[str, Any], project_id: str, roles: Optional[set[str]] = None) -> dict:
    """Return the project if `user` may act on it, else raise 404/403.

    Admins always pass. Faculty who own the linked course pass as mentors.
    `roles` limits which membership roles are accepted (default: any).
    A user with no role on the project gets the same 404 as for a missing project, so
    project ids can't be probed; 403 only means "you are on this project, but not in that role".
    """
    project = await get_project(project_id)
    if not project:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if user.get("role") == "admin":
        return project
    role = await get_member_role(project_id, user["email"])
    if role is None and user.get("role") == "faculty" and project.get("course_code"):
        db = await SurrealDBManager.get_db()
        owns = await db.query(
            "SELECT course_code FROM course WHERE course_code = $cc AND owner_email = $e LIMIT 1",
            {"cc": project["course_code"], "e": user["email"]},
        )
        if owns:
            role = "mentor"
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if roles is not None and role not in roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your project role does not allow this")
    return project


def require_project_member(*roles: str):
    """FastAPI dependency for routes with a `{project_id}` path parameter.

        @router.patch("/projects/{project_id}")
        async def edit(project = Depends(require_project_member("owner"))): ...
    """
    allowed = set(roles) or None

    async def _dep(request: Request, user: dict = Depends(get_current_user_from_request)) -> dict:
        project_id = request.path_params.get("project_id")
        if not project_id:
            raise RuntimeError("require_project_member used on a route without {project_id}")
        return await ensure_project_access(user, project_id, allowed)

    return _dep


# --------------------------------------------------------------------------- notifications

def serialize_notification(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "kind": row.get("kind"),
        "title": row.get("title"),
        "body": row.get("body", ""),
        "link": row.get("link"),
        "read": row.get("read", False),
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
    }


async def notify(
    user_email: str,
    kind: str,
    title: str,
    body: str = "",
    link: Optional[str] = None,
    dedupe_key: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Create an in-app notification.

    With `dedupe_key`, a second call while an unread notification with the same
    key exists is a no-op (returns None), so retries and bursts don't spam. The
    unique index on (user_email, open_dedupe_key) decides this, so it holds under
    concurrency too; `mark_read` clears open_dedupe_key so the key can be used again.
    """
    db = await SurrealDBManager.get_db()
    params = {"e": user_email, "kind": kind, "title": title, "body": body, "link": link, "k": dedupe_key}
    for attempt in range(_WRITE_ATTEMPTS):
        raw = await db.query_raw(
            "CREATE notification CONTENT { user_email: $e, kind: $kind, title: $title, body: $body, "
            "link: $link, dedupe_key: $k, open_dedupe_key: $k }",
            params,
        )
        err = _statement_error(raw)
        if err is None:
            rows = raw["result"][0]["result"]
            return rows[0] if rows else None
        if _violates(err, "notification_open_dedupe_uniq"):
            return None
        if not _is_write_conflict(err):
            raise RuntimeError(f"Could not create notification: {err.get('result') or err}")
        await _retry_pause(attempt)
    raise RuntimeError("Could not create notification: too many concurrent writes")


async def list_notifications(user_email: str, unread_only: bool = False, limit: int = 50) -> list[dict]:
    db = await SurrealDBManager.get_db()
    where = "user_email = $e" + (" AND read = false" if unread_only else "")
    rows = await db.query(
        f"SELECT * FROM notification WHERE {where} ORDER BY created_at DESC LIMIT $lim",
        {"e": user_email, "lim": max(1, min(limit, 200))},
    )
    return rows or []


async def unread_count(user_email: str) -> int:
    db = await SurrealDBManager.get_db()
    rows = await db.query(
        "SELECT count() AS n FROM notification WHERE user_email = $e AND read = false GROUP ALL",
        {"e": user_email},
    )
    return rows[0]["n"] if rows else 0


async def mark_read(user_email: str, notification_ids: Optional[list[str]] = None) -> None:
    """Mark the given notifications (or all, if None) read. Only touches the user's own rows."""
    db = await SurrealDBManager.get_db()
    if notification_ids is None:
        await db.query(
            "UPDATE notification SET read = true, open_dedupe_key = NONE WHERE user_email = $e AND read = false",
            {"e": user_email},
        )
        return
    await db.query(
        "UPDATE notification SET read = true, open_dedupe_key = NONE WHERE user_email = $e AND <string> id IN $ids",
        {"e": user_email, "ids": notification_ids},
    )
