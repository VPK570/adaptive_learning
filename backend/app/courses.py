import asyncio
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from app.config import settings
from app.db import get_db
from app.validation import MAX_COURSE_NAME_LENGTH, MAX_DESCRIPTION_LENGTH, sanitize_text, validate_course_code

logger = logging.getLogger(__name__)

# Every table holding rows scoped by course_code. Keep in step with course_cascade_delete (latest
# migration that redefines it);
# deleting explicitly here means cleanup does not depend on the event firing. Tables that are not
# defined in the current schema (e.g. one added by a later migration) are skipped at delete time.
COURSE_SCOPED_TABLES = (
    "text_chunk", "image_chunk", "curriculum_chunk", "course_topic", "knowledge_state", "question_log",
    "topic_prerequisite", "enrollment", "document", "quiz", "quiz_draft", "flashcard_set", "chat_message",
    "query_log", "assessment", "assessment_attempt", "learning_event", "ingest_task", "chat_image",
    "course_module", "course_outcome", "curriculum_draft",
    "llm_call", "reward_event", "student_reward", "user_badge",
    "project",  # its project_member rows go with it (project_cascade_delete)
    "question_paper",
    "unit", "exam", "unit_progress", "highlight", "study_time", "unit_content", "unit_item", "unit_cards",
    "item_report", "unit_personal", "module_test", "test_script", "test_mark",
    "revision_run", "revision_answer", "revision_notes",
)


async def get_all_courses_data() -> List[Dict[str, Any]]:
    db = await get_db()
    result = await db.query("SELECT * FROM course ORDER BY created_at DESC")
    return result if isinstance(result, list) else []


async def course_exists(course_code: str) -> bool:
    db = await get_db()
    return bool(await db.query("SELECT id FROM course WHERE course_code = $code LIMIT 1", {"code": course_code}))


async def get_enrolled_course_codes(student_email: str) -> List[str]:
    db = await get_db()
    rows = await db.query(
        "SELECT course_code FROM enrollment WHERE student_id = $email",
        {"email": student_email},
    ) or []
    return [r["course_code"] for r in rows if r.get("course_code")]


async def get_visible_courses(user: Dict[str, Any]) -> List[Dict[str, Any]]:
    role = user.get("role")
    email = user.get("email", "")
    if role == "admin":
        return await get_all_courses_data()
    db = await get_db()
    if role == "faculty":
        result = await db.query(
            "SELECT * FROM course WHERE owner_email = $email ORDER BY created_at DESC",
            {"email": email},
        )
        return result if isinstance(result, list) else []
    codes = await get_enrolled_course_codes(email)
    if not codes:
        return []
    result = await db.query(
        "SELECT * FROM course WHERE course_code IN $codes ORDER BY created_at DESC",
        {"codes": codes},
    )
    return result if isinstance(result, list) else []


async def add_owner_names(courses: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Set `owner_name` on each course: the faculty's name, or None when nobody (known) owns it."""
    emails = sorted({c["owner_email"] for c in courses if c.get("owner_email")})
    db = await get_db()
    rows = await db.query("SELECT email, name FROM user WHERE email IN $emails", {"emails": emails}) if emails else []
    names = {r["email"]: (r.get("name") or "").strip() or None for r in rows or []}
    for course in courses:
        course["owner_name"] = names.get(course.get("owner_email"))
    return courses


async def ensure_course_access(user: Dict[str, Any], course_code: str) -> None:
    role = user.get("role")
    if role == "admin":
        return
    email = user.get("email", "")
    db = await get_db()
    rows = await db.query(
        "SELECT owner_email FROM course WHERE course_code = $code",
        {"code": course_code},
    ) or []
    if not rows:
        raise HTTPException(404, f"Course {course_code} not found")
    if role == "faculty":
        if rows[0].get("owner_email") != email:
            raise HTTPException(403, "You do not have access to this course")
        return
    enrolled = await db.query(
        "SELECT * FROM enrollment WHERE student_id = $email AND course_code = $code LIMIT 1",
        {"email": email, "code": course_code},
    ) or []
    if not enrolled:
        raise HTTPException(403, "You are not enrolled in this course")


UNKNOWN_TOPIC_MESSAGE = "That topic is not in this course's approved curriculum. Reload the page and pick it again."


async def course_topics_by_id(course_code: str, topic_ids: List[str]) -> List[Dict[str, Any]]:
    """Resolve topic ids sent by a picker to the course's live topics; 400 for any id that is not
    a topic of this course. Call after ``ensure_course_access``."""
    from app.topics import UnknownTopicError, resolve_topic_ids
    try:
        return await resolve_topic_ids(course_code, topic_ids)
    except UnknownTopicError:
        raise HTTPException(400, UNKNOWN_TOPIC_MESSAGE)


async def course_topic_by_id(course_code: str, topic_id: str) -> Dict[str, Any]:
    found = await course_topics_by_id(course_code, [topic_id])
    if not found:
        raise HTTPException(400, UNKNOWN_TOPIC_MESSAGE)
    return found[0]


async def set_enrollments(student_email: str, course_codes: List[str], assigned_by: Optional[str] = None) -> List[str]:
    db = await get_db()
    codes = list(dict.fromkeys(validate_course_code(c) for c in course_codes))
    if codes:
        existing = await db.query(
            "SELECT course_code, owner_email FROM course WHERE course_code IN $codes",
            {"codes": codes},
        ) or []
        known = {r["course_code"] for r in existing}
        missing = [c for c in codes if c not in known]
        if missing:
            raise ValueError(f"Unknown course code(s): {', '.join(missing)}")
        # Students join a course only once a faculty owns it. Enrolments made before the
        # owner was removed are kept, so re-saving a student's list doesn't fail on them.
        current = set(await get_enrolled_course_codes(student_email))
        unowned = [r["course_code"] for r in existing
                   if not r.get("owner_email") and r["course_code"] not in current]
        if unowned:
            raise ValueError(
                f"Assign a faculty owner before enrolling students in: {', '.join(sorted(unowned))}"
            )
    # One transaction: a failure part way (or a concurrent save) can never leave the student
    # with their old enrolments deleted and only some of the new ones created.
    await run_transaction(
        db,
        "BEGIN TRANSACTION;"
        " DELETE enrollment WHERE student_id = $email;"
        " FOR $code IN $codes {"
        "   CREATE enrollment CONTENT { student_id: $email, course_code: $code, assigned_by: $by };"
        " };"
        " COMMIT TRANSACTION;",
        {"email": student_email, "codes": codes, "by": assigned_by or ""},
    )
    return codes


MAX_BULK_ENROL = 1000
_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


async def bulk_enroll(
    course_code: str, raw_emails: List[str], assigned_by: Optional[str] = None, dry_run: bool = True,
) -> Dict[str, Any]:
    """Sort a pasted list of emails for one course and, unless dry_run, enrol the valid students.

    Adds enrolments only; existing ones are never removed. Raises LookupError for an unknown course.
    """
    db = await get_db()
    code = validate_course_code(course_code)
    course = await db.query(
        "SELECT course_code, owner_email FROM course WHERE course_code = $code LIMIT 1", {"code": code}
    )
    if not course:
        raise LookupError(f"Course {code} not found")
    if not course[0].get("owner_email"):
        # Students join a course only once a faculty owns it.
        raise ValueError(f"Assign a faculty owner to {code} before enrolling students")

    seen: set[str] = set()
    emails: List[str] = []
    invalid: List[str] = []
    duplicates: List[str] = []
    for raw in raw_emails:
        email = (raw or "").strip().strip("<>\"'").lower()
        if not email:
            continue
        if len(email) > 254 or not _EMAIL_RE.match(email):
            invalid.append(raw.strip()[:254])
        elif email in seen:
            if email not in duplicates:
                duplicates.append(email)
        else:
            seen.add(email)
            emails.append(email)

    users = await db.query(
        "SELECT email, role, name FROM user WHERE email IN $emails", {"emails": emails},
    ) if emails else []
    by_email = {u["email"]: u for u in (users or []) if u.get("email")}
    enrolled_rows = await db.query(
        "SELECT student_id FROM enrollment WHERE course_code = $code AND student_id IN $emails",
        {"code": code, "emails": emails},
    ) if emails else []
    already = {r["student_id"] for r in (enrolled_rows or [])}

    to_enrol: List[str] = []
    unknown: List[str] = []
    not_student: List[Dict[str, str]] = []
    already_enrolled: List[str] = []
    for email in emails:
        user = by_email.get(email)
        if not user:
            unknown.append(email)
        elif user.get("role") != "student":
            not_student.append({"email": email, "role": user.get("role") or ""})
        elif email in already:
            already_enrolled.append(email)
        else:
            to_enrol.append(email)

    enrolled = 0
    if not dry_run and to_enrol:
        rows = [{"student_id": e, "course_code": code, "assigned_by": assigned_by or ""} for e in to_enrol]
        await db.query("INSERT IGNORE INTO enrollment $rows", {"rows": rows})
        enrolled = len(to_enrol)

    return {
        "course_code": code,
        "dry_run": dry_run,
        "to_enrol": to_enrol,
        "already_enrolled": already_enrolled,
        "unknown": unknown,
        "not_student": not_student,
        "invalid": invalid,
        "duplicates": duplicates,
        "enrolled": enrolled,
    }


async def list_course_enrollments(course_code: str) -> List[Dict[str, Any]]:
    db = await get_db()
    code = validate_course_code(course_code)
    course = await db.query(
        "SELECT course_code, owner_email FROM course WHERE course_code = $code LIMIT 1", {"code": code}
    )
    if not course:
        raise LookupError(f"Course {code} not found")
    if not course[0].get("owner_email"):
        # Students join a course only once a faculty owns it.
        raise ValueError(f"Assign a faculty owner to {code} before enrolling students")
    rows = await db.query(
        "SELECT student_id, assigned_by, created_at FROM enrollment WHERE course_code = $code ORDER BY student_id",
        {"code": code},
    ) or []
    emails = [r["student_id"] for r in rows if r.get("student_id")]
    users = await db.query(
        "SELECT email, name, user_id FROM user WHERE email IN $emails", {"emails": emails},
    ) if emails else []
    by_email = {u["email"]: u for u in (users or [])}
    return [
        {
            "email": r["student_id"],
            "name": (by_email.get(r["student_id"]) or {}).get("name") or r["student_id"].split("@")[0],
            "user_id": (by_email.get(r["student_id"]) or {}).get("user_id"),
            "assigned_by": r.get("assigned_by") or None,
            "created_at": str(r["created_at"]) if r.get("created_at") else None,
        }
        for r in rows if r.get("student_id")
    ]


async def remove_enrollment(course_code: str, student_email: str) -> bool:
    db = await get_db()
    code = validate_course_code(course_code)
    email = (student_email or "").strip().lower()
    deleted = await db.query(
        "DELETE enrollment WHERE course_code = $code AND student_id = $email RETURN BEFORE",
        {"code": code, "email": email},
    )
    return bool(deleted)


async def build_course_context(course_code: str) -> Dict[str, Any]:
    """Course name/description, document previews and syllabus topics. Cached for a few
    minutes: it is read on every chat message but only changes on ingestion."""
    from app.cache import course_context_cache

    # get_or_load: a load overtaken by invalidate_course_context() must not be cached.
    return await course_context_cache.get_or_load(course_code, lambda: _build_course_context(course_code))


def invalidate_course_context(course_code: str | None = None) -> None:
    from app.cache import course_context_cache
    from app.subject_gate import invalidate_profile
    course_context_cache.invalidate(course_code)
    invalidate_profile(course_code)


async def _build_course_context(course_code: str) -> Dict[str, Any]:
    from app.topics import get_course_topics

    db = await get_db()
    info_rows = await db.query(
        "SELECT course_name, description FROM course WHERE course_code = $code LIMIT 1", {"code": course_code}
    ) or []
    course_info = info_rows[0] if info_rows else {}

    rows = await db.query(
        "SELECT source_title, text, page FROM text_chunk WHERE course_code = $code ORDER BY source_title, page LIMIT 50",
        {"code": course_code},
    ) or []
    doc_previews = []
    seen = set()
    for r in rows:
        title = r["source_title"]
        if title not in seen:
            seen.add(title)
            doc_previews.append({"name": title, "preview": (r.get("text") or "")[:200]})

    topic_rows = await db.query(
        "SELECT topic, count() as cnt FROM text_chunk WHERE course_code = $code AND topic != '' GROUP BY topic",
        {"code": course_code},
    ) or []
    topic_coverage = {r["topic"]: r["cnt"] for r in topic_rows}

    # Syllabus facets (prerequisite, outcomes, modules) feed the subject profile of the
    # scope guardrails. Parsed deterministically from the curriculum PDF text.
    from app.subject_gate import extract_syllabus_facets
    curr_rows = await db.query(
        "SELECT text, page, source_title FROM curriculum_chunk WHERE course_code = $code ORDER BY source_title, page",
        {"code": course_code},
    ) or []
    syllabus_facets = extract_syllabus_facets("\n\n".join(r.get("text") or "" for r in curr_rows))

    topics = await get_course_topics(course_code)
    if topics:
        lines = []
        for t in topics:
            subs = "; ".join(t.get("subtopics", []))
            lines.append(f"{t['topic_name']}" + (f" — {subs}" if subs else ""))
        curriculum_text = "\n".join(lines)
    else:
        curriculum_text = ""

    return {
        "course_name": course_info.get("course_name", course_code),
        "course_description": course_info.get("description", ""),
        "documents": doc_previews,
        "curriculum_topics": curriculum_text,
        "topic_names": [t["topic_name"] for t in topics if t.get("topic_name")],
        "topic_prerequisites": {t["topic_name"]: list(t.get("prerequisites") or []) for t in topics if t.get("topic_name")},
        "topic_coverage": topic_coverage,
        "syllabus_facets": syllabus_facets,
    }

async def create_course(
    course_code: str,
    course_name: str,
    description: str,
    icon: str = "📚",
    owner_email: Optional[str] = None,
) -> Dict[str, Any]:
    course_code = validate_course_code(course_code)
    course_name = sanitize_text(course_name, MAX_COURSE_NAME_LENGTH)
    description = sanitize_text(description, MAX_DESCRIPTION_LENGTH)
    icon = sanitize_text(icon, 10)

    db = await get_db()

    # Check if course already exists
    existing = await db.query("SELECT * FROM course WHERE course_code = $code", {"code": course_code})
    if existing and len(existing) > 0:
        raise ValueError(f"Course with code {course_code} already exists")

    new_course = {
        "course_code": course_code,
        "course_name": course_name,
        "description": description,
        "icon": icon,
    }
    if owner_email:
        new_course["owner_email"] = sanitize_text(owner_email, 254).strip().lower()
    try:
        await db.query("CREATE course CONTENT $content", {"content": new_course})
    except Exception as e:
        # Two requests passed the check above together; the unique index stopped the second.
        if "course_code_idx" in str(e):
            raise ValueError(f"Course with code {course_code} already exists") from e
        raise
    return new_course

async def update_course(
    course_code: str,
    course_name: Optional[str] = None,
    description: Optional[str] = None,
    icon: Optional[str] = None,
    owner_email: Optional[str] = None,
) -> Dict[str, Any]:
    course_code = validate_course_code(course_code)
    db = await get_db()

    update_data = {}
    if course_name is not None:
        update_data["course_name"] = sanitize_text(course_name, MAX_COURSE_NAME_LENGTH)
    if description is not None:
        update_data["description"] = sanitize_text(description, MAX_DESCRIPTION_LENGTH)
    if icon is not None:
        update_data["icon"] = sanitize_text(icon, 10)
    if owner_email is not None:
        update_data["owner_email"] = sanitize_text(owner_email, 254).strip().lower()

    if not update_data:
        res = await db.query("SELECT * FROM course WHERE course_code = $code", {"code": course_code})
        if not res:
            raise ValueError(f"Course with code {course_code} not found")
        return res[0]

    res = await db.query(
        "UPDATE course MERGE $data WHERE course_code = $code RETURN AFTER",
        {"data": update_data, "code": course_code}
    )

    if not res:
        raise ValueError(f"Course with code {course_code} not found")

    # After the write, so a concurrent chat request cannot re-cache the old name.
    invalidate_course_context(course_code)
    return res[0]

def resolve_within(path: str | Path | None, root: str | Path) -> Path | None:
    """Return the resolved path only if it lies strictly inside root, else None."""
    if not path:
        return None
    try:
        root_r = Path(root).resolve()
        p = Path(path).resolve()
    except (OSError, RuntimeError):
        return None
    return p if p != root_r and p.is_relative_to(root_r) else None


def remove_file_within(path: str | Path | None, root: str | Path) -> None:
    """Delete a file, refusing anything outside root. Failures are logged, not raised."""
    p = resolve_within(path, root)
    if p is None:
        if path:
            logger.warning("Refusing to delete %s: outside %s", path, root)
        return
    try:
        p.unlink(missing_ok=True)
    except OSError as e:
        logger.warning("Could not delete %s: %s", p, e)


class TransactionError(RuntimeError):
    """A transaction failed and was rolled back; nothing it contained was written."""


class CourseDeleteError(TransactionError):
    """The course delete transaction failed; nothing was deleted."""


def _raw_results(response: Any, error: type[TransactionError] = TransactionError) -> List[Dict[str, Any]]:
    """Per-statement results from AsyncSurreal.query_raw, raising if any statement failed."""
    if not isinstance(response, dict):
        raise error(f"Unexpected response from database: {response!r}")
    if response.get("error"):
        raise error(str(response["error"]))
    results = response.get("result")
    if not isinstance(results, list):
        raise error(f"Unexpected response from database: {response!r}")
    errors = [r.get("result") for r in results if not isinstance(r, dict) or r.get("status") != "OK"]
    if errors:
        # The first error is the cause; the rest are "not executed due to a failed transaction".
        real = [e for e in errors if "failed transaction" not in str(e) and "Cannot COMMIT" not in str(e)]
        # A conflict that is only found when committing has no other cause than the COMMIT's own error.
        real = real or [e for e in errors if "can be retried" in str(e)]
        raise error(str((real or errors)[0]))
    return results


_TRANSACTION_ATTEMPTS = 4


async def run_transaction(
    db, sql: str, params: Dict[str, Any], error: type[TransactionError] = TransactionError,
) -> List[Dict[str, Any]]:
    """Run a BEGIN...COMMIT script and return its per-statement results; raise if it rolled back.

    Never send a transaction through ``db.query``: the SDK only looks at the first
    statement (BEGIN), so a rolled-back transaction returns None as if it had worked.
    A write conflict with a concurrent transaction is retried, as SurrealDB asks.
    """
    for attempt in range(1, _TRANSACTION_ATTEMPTS + 1):
        try:
            return _raw_results(await db.query_raw(sql, params), error)
        except TransactionError as e:
            if attempt == _TRANSACTION_ATTEMPTS or "can be retried" not in str(e):
                raise
            await asyncio.sleep(0.05 * attempt)
    raise AssertionError("unreachable")


async def _defined_tables(db) -> set[str]:
    info = await db.query("INFO FOR DB")
    tables = info.get("tables") if isinstance(info, dict) else None
    return set(tables or {})


async def delete_course(course_code: str):
    course_code = validate_course_code(course_code)
    db = await get_db()
    invalidate_course_context(course_code)
    params = {"code": course_code}

    defined = await _defined_tables(db)
    tables = [t for t in COURSE_SCOPED_TABLES if t in defined]

    # One transaction: the file references are read from the same snapshot that is deleted,
    # and any failing statement rolls back every delete.
    statements = [
        "BEGIN TRANSACTION;",
        "SELECT file_path FROM document WHERE course_code = $code;",
        "SELECT session_id FROM chat_message WHERE course_code = $code GROUP BY session_id;",
        *(f"DELETE {t} WHERE course_code = $code;" for t in tables),
        "DELETE course WHERE course_code = $code;",
        "COMMIT TRANSACTION;",
    ]
    results = await run_transaction(db, "\n".join(statements), params, CourseDeleteError)
    # Again: a chat request may have cached the course while the delete was running.
    invalidate_course_context(course_code)
    docs = results[1].get("result") or []
    sessions = results[2].get("result") or []
    session_ids = {r.get("session_id") for r in sessions if r.get("session_id")}

    # Files go only after the transaction committed, never outside the configured roots, and a
    # failure here is logged rather than raised: the course is already gone.
    pdfs_root = Path(settings.PDFS_DIR)
    for d in docs:
        remove_file_within(d.get("file_path"), pdfs_root)
    course_pdf_dir = resolve_within(pdfs_root / course_code, pdfs_root)
    if course_pdf_dir is not None and course_pdf_dir.is_dir():
        shutil.rmtree(course_pdf_dir, ignore_errors=True)

    chat_root = Path(settings.UPLOAD_DIR) / "chat"
    for sid in session_ids:
        # Session ids are client-chosen and may be reused across courses: keep the folder while
        # any other course still has messages in that session.
        try:
            still_used = await db.query(
                "SELECT count() AS n FROM chat_message WHERE session_id = $sid GROUP ALL", {"sid": sid}
            ) or []
        except Exception as e:
            logger.warning("Skipping chat image cleanup for session %s: %s", sid, e)
            continue
        if still_used and still_used[0].get("n"):
            continue
        session_dir = resolve_within(chat_root / str(sid), chat_root)
        if session_dir is not None and session_dir.is_dir():
            shutil.rmtree(session_dir, ignore_errors=True)
