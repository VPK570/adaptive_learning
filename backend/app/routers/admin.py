from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr

from app.auth import (
    VALID_ROLES,
    _create_user,
    ahash_password,
    get_current_user_from_request,
    get_user_by_email,
    require_role,
)
from app.config import settings
from app.courses import (
    MAX_BULK_ENROL,
    CourseDeleteError,
    _defined_tables,
    _raw_results,
    bulk_enroll,
    get_enrolled_course_codes,
    invalidate_course_context,
    list_course_enrollments,
    remove_enrollment,
    remove_file_within,
    set_enrollments,
)
from app.db import SurrealDBManager
from app.task_registry import TERMINAL_STATES
from app.validation import validate_course_code

router = APIRouter(dependencies=[Depends(require_role("admin"))])


class AdminCreateUserRequest(BaseModel):
    email: EmailStr
    password: str
    role: str = "student"
    name: Optional[str] = None


class AdminUpdateUserRequest(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None
    password: Optional[str] = None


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
async def list_users():
    db = await SurrealDBManager.get_db()
    result = await db.query("SELECT * FROM user ORDER BY created_at DESC")
    rows = result if result else []
    return [_serialize_user(r) for r in rows]


@router.post("/admin/users", status_code=status.HTTP_201_CREATED)
async def create_user(body: AdminCreateUserRequest):
    role = body.role.lower().strip()
    if role not in VALID_ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid role. Must be one of: {', '.join(sorted(VALID_ROLES))}",
        )
    if len(body.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters",
        )
    email = body.email.lower().strip()
    existing = await get_user_by_email(email)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )
    created = await _create_user(email, await ahash_password(body.password), role, name=body.name)
    return _serialize_user(created)


@router.patch("/admin/users/{user_id}")
async def update_user(user_id: str, body: AdminUpdateUserRequest):
    db = await SurrealDBManager.get_db()
    existing = await db.query("SELECT * FROM user WHERE user_id = $uid LIMIT 1", {"uid": user_id})
    if not existing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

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
        if len(body.password) < 8:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Password must be at least 8 characters",
            )
        updates["hashed_password"] = await ahash_password(body.password)

    if updates:
        from app.cache import user_cache
        res = await db.query(
            "UPDATE user MERGE $data WHERE user_id = $uid RETURN AFTER",
            {"data": updates, "uid": user_id},
        )
        # after the write, so a request racing the update can't re-cache the old user
        user_cache.invalidate()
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
        results = _raw_results(await db.query_raw("\n".join(statements), params))
    except CourseDeleteError as e:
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

    return {
        "total_users": user_count,
        "total_courses": course_count,
        "total_documents": doc_count,
        "total_conversations": conv_count,
    }
