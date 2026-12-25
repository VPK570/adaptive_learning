import asyncio
import csv
import io
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field, TypeAdapter, ValidationError

from app.auth import (
    VALID_ROLES,
    _create_user,
    ahash_password,
    get_current_user_from_request,
    get_user_by_email,
    is_duplicate_email_error,
    require_role,
    revoke_all_before,
    validate_new_password,
)
from app.config import settings
from app.courses import (
    MAX_BULK_ENROL,
    TransactionError,
    _defined_tables,
    bulk_enroll,
    get_enrolled_course_codes,
    invalidate_course_context,
    list_course_enrollments,
    remove_enrollment,
    remove_file_within,
    run_transaction,
    set_enrollments,
)
from app.db import SurrealDBManager
from app.login_throttle import login_throttle
from app.task_registry import TERMINAL_STATES
from app.validation import validate_course_code

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_role("admin"))])


class AdminCreateUserRequest(BaseModel):
    email: EmailStr
    password: str
    role: str = "student"
    name: Optional[str] = Field(None, max_length=100)


class AdminUpdateUserRequest(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None
    password: Optional[str] = None


class ClearLockoutRequest(BaseModel):
    """`email` alone clears that account from every IP; `email` + `ip` one pair; `ip` alone the per-IP limit."""
    email: Optional[str] = Field(None, max_length=254)
    ip: Optional[str] = Field(None, max_length=64)


class AssignCoursesRequest(BaseModel):
    course_codes: list[str] = []


class BulkEnrolRequest(BaseModel):
    emails: list[str] = []
    dry_run: bool = True


def _serialize_user(r: dict) -> dict:
    is_active = r.get("is_active", True)
    return {
        "id": r.get("user_id"),
        "email": r.get("email"),
        "role": r.get("role"),
        "name": r.get("name") or r.get("email", "").split("@")[0],
        "status": "active" if is_active else "disabled",
        "created_at": str(r.get("created_at")) if r.get("created_at") else None,
    }


@router.get("/admin/users")
async def list_users(
    response: Response,
    q: str = Query("", max_length=200),
    role: Optional[Literal["student", "faculty", "admin"]] = None,
    user_status: Optional[Literal["active", "disabled"]] = Query(None, alias="status"),
    sort: Literal["newest", "name"] = "newest",
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Users as a JSON array; the `X-Total-Count` header has the number matching before paging.
    Without parameters this returns everyone, newest first."""
    where, params = [], {}
    needle = q.strip().lower()
    if needle:
        where.append("(string::lowercase(name) CONTAINS $q OR email CONTAINS $q)")
        params["q"] = needle
    if role:
        where.append("role = $role")
        params["role"] = role
    if user_status:
        where.append("is_active = $active")
        params["active"] = user_status == "active"
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    # email breaks ties, so users created together (bulk import) can't repeat or vanish between pages
    order = "name_key, email" if sort == "name" else "created_at DESC, email"
    page = ""
    if limit is not None:
        page += " LIMIT $limit"
        params["limit"] = limit
    if offset:
        page += " START $offset"
        params["offset"] = offset

    db = await SurrealDBManager.get_db()
    rows = await db.query(
        f"SELECT *, string::lowercase(name) AS name_key FROM user{clause} ORDER BY {order}{page}", params,
    ) or []
    total = len(rows)
    if page:
        counted = await db.query(f"SELECT count() AS total FROM user{clause} GROUP ALL", params)
        total = counted[0]["total"] if counted else 0
    response.headers["X-Total-Count"] = str(total)
    return [_serialize_user(r) for r in rows]


@router.post("/admin/users", status_code=status.HTTP_201_CREATED)
async def create_user(body: AdminCreateUserRequest):
    role = body.role.lower().strip()
    if role not in VALID_ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid role. Must be one of: {', '.join(sorted(VALID_ROLES))}",
        )
    try:
        validate_new_password(body.password)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    email = body.email.lower().strip()
    existing = await get_user_by_email(email)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )
    try:
        created = await _create_user(email, await ahash_password(body.password), role, name=body.name)
    except ValueError as e:  # created by a parallel request since the check above
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    return _serialize_user(created)


BULK_MAX_ROWS = 500
BULK_MAX_BYTES = 1024 * 1024
BULK_COLUMNS = ("email", "password", "name", "role")
_BULK_HASH_CONCURRENCY = 4
_email_adapter = TypeAdapter(EmailStr)


def parse_user_csv(raw: bytes) -> tuple[list[dict], list[dict]]:
    """(rows, errors) from a CSV with a header line. Raises ValueError if the file itself is unusable.

    Messages never quote cell values: with a shifted column any cell could be a password. The one
    exception is `email`, and only once it has validated as an address."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("The file isn't UTF-8 text. In Excel, save it as \"CSV UTF-8\".") from None
    first_line = text.split("\n", 1)[0]
    delimiter = ";" if ";" in first_line and "," not in first_line else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    header: list[str] | None = None
    rows: list[dict] = []
    errors: list[dict] = []
    seen: dict[str, int] = {}
    try:
        for cells in reader:
            line = reader.line_num
            if not any(c.strip() for c in cells):
                continue
            if header is None:
                header = [c.strip().lower() for c in cells]
                if "email" not in header or "password" not in header:
                    raise ValueError("The first line must name the columns: email, password and, "
                                     "optionally, name and role")
                for i, col in enumerate(header):
                    if col not in BULK_COLUMNS or col in header[:i]:
                        raise ValueError(f"Column {i + 1} of the header is unknown or repeated. "
                                         f"Allowed columns: {', '.join(BULK_COLUMNS)}")
                continue
            if len(rows) + len(errors) >= BULK_MAX_ROWS:
                raise ValueError(f"The file has more than {BULK_MAX_ROWS} users. Split it into smaller files.")
            row, problems = _check_csv_row(header, cells)
            email = row["email"]
            if email:
                if email in seen:
                    problems.append(f"Same email as line {seen[email]}")
                else:
                    seen[email] = line
            row["line"] = line
            if problems:
                errors.append({"line": line, "email": email, "errors": problems})
            else:
                rows.append(row)
    except csv.Error:
        raise ValueError(f"Line {reader.line_num} isn't valid CSV. Check for unbalanced quotes.") from None
    if header is None:
        raise ValueError("The file is empty")
    if not rows and not errors:
        raise ValueError("The file has a header but no users")
    return rows, errors


def _check_csv_row(header: list[str], cells: list[str]) -> tuple[dict, list[str]]:
    problems: list[str] = []
    if len(cells) > len(header):
        problems.append("More values than the header has columns (quote values that contain the separator)")
    values = dict(zip(header, cells))
    raw_email = values.get("email", "").strip().lower()
    email = None
    if not raw_email:
        problems.append("Email is missing")
    else:
        try:
            email = _email_adapter.validate_python(raw_email).lower()
        except ValidationError:
            problems.append("Email isn't a valid address")
    password = values.get("password", "")
    try:
        validate_new_password(password)
    except ValueError as e:
        problems.append(str(e) if password else "Password is missing")
    name = values.get("name", "").strip()
    if len(name) > 100:
        problems.append("Name is longer than 100 characters")
    elif name and not name.isprintable():
        problems.append("Name contains control characters")
    role = values.get("role", "").strip().lower() or "student"
    if role not in VALID_ROLES:
        problems.append(f"Role must be one of: {', '.join(sorted(VALID_ROLES))}")
    return {"email": email, "password": password, "name": name, "role": role}, problems


def _bulk_rejected(errors: list[dict], status_code: int = 422) -> JSONResponse:
    n = len(errors)
    return JSONResponse(status_code=status_code, content={
        "detail": f"{n} row{'' if n == 1 else 's'} need{'s' if n == 1 else ''} fixing. No accounts were created.",
        "errors": sorted(errors, key=lambda e: e["line"]),
    })


@router.post("/admin/users/bulk", status_code=status.HTTP_201_CREATED)
async def bulk_create_users(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user_from_request),
):
    """Create every user in a CSV, or none of them: any bad row rejects the file with per-row errors."""
    raw = await file.read(BULK_MAX_BYTES + 1)
    if len(raw) > BULK_MAX_BYTES:
        raise HTTPException(status_code=413, detail="The file is larger than 1 MB")
    try:
        rows, errors = parse_user_csv(raw)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    db = await SurrealDBManager.get_db()

    async def taken_errors() -> list[dict]:
        taken = set(await db.query("SELECT VALUE email FROM user WHERE email IN $emails",
                                   {"emails": [r["email"] for r in rows]}) or [])
        return [{"line": r["line"], "email": r["email"], "errors": ["An account with this email already exists"]}
                for r in rows if r["email"] in taken]

    errors += await taken_errors()
    if errors:
        return _bulk_rejected(errors)

    # bcrypt is slow on purpose; leave threads free for people signing in meanwhile.
    slots = asyncio.Semaphore(_BULK_HASH_CONCURRENCY)

    async def to_record(r: dict) -> dict:
        async with slots:
            hashed = await ahash_password(r["password"])
        return {"user_id": str(uuid.uuid4()), "email": r["email"], "hashed_password": hashed, "role": r["role"],
                "name": r["name"] or r["email"].split("@")[0], "is_active": True}

    records = await asyncio.gather(*(to_record(r) for r in rows))
    try:
        # One INSERT statement is one transaction: any failing row undoes all of it.
        # run_transaction raises on failure and retries write conflicts.
        results = await run_transaction(db, "INSERT INTO user $rows RETURN AFTER", {"rows": records})
    except Exception as e:
        if not is_duplicate_email_error(e):
            raise
        clashes = await taken_errors()
        if clashes:
            return _bulk_rejected(clashes, status.HTTP_409_CONFLICT)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="Some accounts were just created by someone else. No accounts were created; try again.")
    created = results[0]["result"]
    logger.info("Bulk import: %s created %d users", current_user.get("email"), len(created))
    return {"created": len(created), "users": [_serialize_user(r) for r in created]}


@router.get("/admin/users/lockouts")
async def list_lockouts():
    """Failed sign-ins in the current window: locked (email, IP) pairs and IPs first."""
    return login_throttle.snapshot()


@router.post("/admin/users/lockouts/clear")
async def clear_lockout(body: ClearLockoutRequest, current_user: dict = Depends(get_current_user_from_request)):
    email, ip = (body.email or "").strip(), (body.ip or "").strip()
    if email:
        cleared = login_throttle.clear_account(email, ip or None)
    elif ip:
        cleared = login_throttle.clear_ip(ip)
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Give an email, an ip, or both")
    logger.info("Login lockout cleared by %s: email=%s ip=%s", current_user.get("email"), email or "-", ip or "-")
    return {"cleared": cleared}


@router.post("/admin/users/{user_id}/sign-out")
async def sign_out_user(user_id: str, current_user: dict = Depends(get_current_user_from_request)):
    """End every session of a user. Their password still works. Shares the `password_changed_at`
    cutoff that password changes use, which is only ever read as "reject older tokens"."""
    from app.cache import user_cache
    db = await SurrealDBManager.get_db()
    res = await db.query("UPDATE user SET password_changed_at = $at WHERE user_id = $uid RETURN AFTER",
                         {"at": revoke_all_before(), "uid": user_id})
    if not res:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    user_cache.invalidate()
    logger.info("%s signed out every session of %s", current_user.get("email"), res[0].get("email"))
    return {"status": "success"}


@router.patch("/admin/users/{user_id}")
async def update_user(user_id: str, body: AdminUpdateUserRequest, request: Request):
    db = await SurrealDBManager.get_db()
    existing = await db.query("SELECT * FROM user WHERE user_id = $uid LIMIT 1", {"uid": user_id})
    if not existing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # An admin can't lock themselves out: no self-demotion or self-deactivation. Another
    # admin can still do either. (Password changes for yourself go through /users/me/password.)
    acting = await get_current_user_from_request(request)
    if existing[0].get("email") == acting.get("email"):
        if body.role is not None and body.role.lower().strip() != "admin":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="You can't remove your own admin role")
        if body.is_active is False:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="You can't deactivate your own account")

    updates: dict = {}
    if body.role is not None:
        role = body.role.lower().strip()
        if role not in VALID_ROLES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid role. Must be one of: {', '.join(sorted(VALID_ROLES))}",
            )
        updates["role"] = role
    if body.is_active is not None:
        updates["is_active"] = body.is_active
    if body.password is not None:
        try:
            validate_new_password(body.password)
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
        updates["hashed_password"] = await ahash_password(body.password)
        # A reset also signs the user out everywhere: tokens issued before now stop working.
        updates["password_changed_at"] = revoke_all_before()

    if updates:
        from app.cache import user_cache
        res = await db.query(
            "UPDATE user MERGE $data WHERE user_id = $uid RETURN AFTER",
            {"data": updates, "uid": user_id},
        )
        # after the write, so a request racing the update can't re-cache the old user
        user_cache.invalidate()
        if "hashed_password" in updates:
            # They are about to sign in with the new password; old wrong guesses shouldn't block that.
            login_throttle.clear_account(res[0].get("email") or "")
        return _serialize_user(res[0])
    return _serialize_user(existing[0])


# Every table holding rows that belong to one account, by the field that holds its email. A
# deleted account's rows go with it, so an account later registered with the same email starts
# clean instead of inheriting the old history. Course rows are not listed: owned courses are
# unassigned instead. Tables not defined in the current schema are skipped at delete time.
USER_SCOPED_TABLES = (
    ("user_id", (
        "chat_message", "chat_image", "query_log", "quiz", "quiz_draft", "flashcard_set", "llm_call",
        "reward_event", "student_reward", "user_badge",
        "unit_progress", "unit_cards", "unit_personal", "item_report", "highlight", "study_time", "study_clock",
        "test_script", "test_mark", "revision_run", "revision_answer", "revision_notes",
    )),
    ("student_id", (
        "enrollment", "knowledge_state", "question_log", "learner_profile", "learning_event",
        "assessment_attempt",
    )),
    ("user_email", ("project_member", "notification")),
    # projects the account owns; their project_member rows go with them (project_cascade_delete).
    # Saved question papers are owner-only, so they'd otherwise pass to a re-registered email.
    ("owner_email", ("project", "question_paper")),
)


@router.delete("/admin/users/{user_id}")
async def delete_user(user_id: str, current_user: dict = Depends(get_current_user_from_request)):
    """Delete an account with everything keyed by its email: enrolments, chat history, quizzes,
    decks, learning records, rewards, projects it owns and notifications. Courses it owned are
    left without an owner (an admin can reassign them)."""
    db = await SurrealDBManager.get_db()
    rows = await db.query("SELECT * FROM user WHERE user_id = $uid LIMIT 1", {"uid": user_id})
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    target = rows[0]
    email = target.get("email") or ""
    if email.lower() == (current_user.get("email") or "").lower():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot delete your own account")
    if target.get("role") == "admin":
        admins = await db.query("SELECT count() AS n FROM user WHERE role = 'admin' GROUP ALL") or []
        if (admins[0].get("n") if admins else 0) <= 1:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot delete the last admin")

    from app.cache import user_cache
    defined = await _defined_tables(db)
    # Rows are keyed by the stored email exactly as written. (`= $email`, not `IN [...]`: SurrealDB
    # 3.1 DELETE ... WHERE f IN $list skips rows when f leads a composite index.)
    params = {"uid": user_id, "email": email, "terminal": sorted(TERMINAL_STATES)}
    # One transaction (one query string: each query borrows a pool connection), so a failing
    # statement rolls back every delete and the account is never half removed.
    statements = [
        "BEGIN TRANSACTION;",
        "UPDATE course SET owner_email = NONE WHERE owner_email = $email RETURN AFTER;",
        "SELECT path FROM chat_image WHERE user_id = $email;",
        *(f"DELETE {t} WHERE {field} = $email;"
          for field, tables in USER_SCOPED_TABLES for t in tables if t in defined),
        # finished ingestion tasks only: an in-flight one still guards its staging data
        *(["DELETE ingest_task WHERE owner_email = $email AND status IN $terminal;"]
          if "ingest_task" in defined else []),
        "DELETE user WHERE user_id = $uid;",
        "COMMIT TRANSACTION;",
    ]
    try:
        results = await run_transaction(db, "\n".join(statements), params)
    except TransactionError as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not delete user") from e
    # after the write, so a request racing the delete can't re-cache the user
    user_cache.invalidate()
    unassigned = results[1].get("result") or []
    for c in unassigned:
        if c.get("course_code"):
            invalidate_course_context(c["course_code"])
    chat_root = Path(settings.UPLOAD_DIR) / "chat"
    for img in results[2].get("result") or []:
        remove_file_within(img.get("path"), chat_root)
    return {
        "status": "deleted",
        "id": user_id,
        "unassigned_courses": [c.get("course_code") for c in unassigned if c.get("course_code")],
    }


@router.get("/admin/users/{user_id}/courses")
async def get_user_courses(user_id: str):
    db = await SurrealDBManager.get_db()
    rows = await db.query("SELECT * FROM user WHERE user_id = $uid LIMIT 1", {"uid": user_id})
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    user = rows[0]
    if user.get("role") != "student":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Courses can only be assigned to students",
        )
    return {"course_codes": await get_enrolled_course_codes(user["email"])}


@router.put("/admin/users/{user_id}/courses")
async def assign_user_courses(
    user_id: str,
    body: AssignCoursesRequest,
    current_user: dict = Depends(get_current_user_from_request),
):
    db = await SurrealDBManager.get_db()
    rows = await db.query("SELECT * FROM user WHERE user_id = $uid LIMIT 1", {"uid": user_id})
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    user = rows[0]
    if user.get("role") != "student":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Courses can only be assigned to students",
        )
    try:
        codes = await set_enrollments(user["email"], body.course_codes, assigned_by=current_user.get("email"))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return {"course_codes": codes}


@router.delete("/admin/courses/{course_code}/owner")
async def unassign_course_owner(course_code: str):
    """Remove the owning faculty from a course (PUT /courses/{code} can only set an owner)."""
    try:
        course_code = validate_course_code(course_code)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    db = await SurrealDBManager.get_db()
    res = await db.query(
        "UPDATE course SET owner_email = NONE WHERE course_code = $code RETURN AFTER",
        {"code": course_code},
    )
    if not res:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")
    return {"status": "success", "course_code": course_code, "owner_email": None}


@router.post("/admin/courses/{course_code}/enrol")
async def bulk_enrol_course(
    course_code: str,
    body: BulkEnrolRequest,
    current_user: dict = Depends(get_current_user_from_request),
):
    """Preview (dry_run) or apply a bulk enrolment of students by email. Only adds enrolments."""
    if len(body.emails) > MAX_BULK_ENROL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Too many emails: at most {MAX_BULK_ENROL} per batch",
        )
    try:
        return await bulk_enroll(course_code, body.emails, assigned_by=current_user.get("email"), dry_run=body.dry_run)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/admin/courses/{course_code}/enrolments")
async def get_course_enrolments(course_code: str):
    try:
        return await list_course_enrollments(course_code)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/admin/courses/{course_code}/enrolments", status_code=status.HTTP_204_NO_CONTENT)
async def delete_course_enrolment(course_code: str, email: str):
    try:
        removed = await remove_enrollment(course_code, email)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Enrolment not found")


@router.get("/admin/metrics")
async def platform_metrics():
    from app.metrics import metrics
    return metrics.snapshot()


@router.get("/admin/stats")
async def platform_stats():
    db = await SurrealDBManager.get_db()
    user_result = await db.query("SELECT count() AS total FROM user GROUP ALL")
    user_count = user_result[0]["total"] if user_result else 0

    course_result = await db.query("SELECT count() AS total FROM course GROUP ALL")
    course_count = course_result[0]["total"] if course_result else 0

    doc_result = await db.query("SELECT count() AS total FROM document GROUP ALL")
    doc_count = doc_result[0]["total"] if doc_result else 0

    conv_result = await db.query("SELECT count() AS total FROM (SELECT session_id FROM chat_message GROUP BY session_id) GROUP ALL")
    conv_count = conv_result[0]["total"] if conv_result else 0

    since = datetime.now(timezone.utc) - timedelta(days=13)
    per_day = await db.query(
        "SELECT time::format(timestamp, '%Y-%m-%d') AS day, count() AS n FROM query_log "
        "WHERE timestamp >= $since GROUP BY day", {"since": since.replace(hour=0, minute=0, second=0, microsecond=0)}) or []
    active = await db.query(
        "RETURN array::len(array::union("
        "(SELECT VALUE user_id FROM query_log WHERE timestamp > time::now() - 7d GROUP BY user_id), "
        "(SELECT VALUE student_id FROM question_log WHERE timestamp > time::now() - 7d GROUP BY student_id)))")
    # What needs an administrator: courses students can't use yet, students with nothing to open.
    empty = await db.query(
        "SELECT VALUE course_code FROM course WHERE course_code NOT IN (SELECT VALUE course_code FROM document)") or []
    unassigned = await db.query(
        "SELECT count() AS total FROM user WHERE role = 'student' "
        "AND email NOT IN (SELECT VALUE student_id FROM enrollment) GROUP ALL") or []

    return {
        "questions_per_day": {r["day"]: r["n"] for r in per_day},
        "active_students_7d": active if isinstance(active, int) else (active or [0])[0],
        "courses_without_documents": sorted(empty),
        "students_without_courses": unassigned[0]["total"] if unassigned else 0,
        "total_users": user_count,
        "total_courses": course_count,
        "total_documents": doc_count,
        "total_conversations": conv_count,
    }
