from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from app.db import get_db
from app.validation import MAX_COURSE_NAME_LENGTH, MAX_DESCRIPTION_LENGTH, sanitize_text, validate_course_code


async def get_all_courses_data() -> List[Dict[str, Any]]:
    db = await get_db()
    result = await db.query("SELECT * FROM course ORDER BY created_at DESC")
    return result if isinstance(result, list) else []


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


async def set_enrollments(student_email: str, course_codes: List[str], assigned_by: Optional[str] = None) -> List[str]:
    db = await get_db()
    codes = list(dict.fromkeys(validate_course_code(c) for c in course_codes))
    if codes:
        existing = await db.query(
            "SELECT course_code FROM course WHERE course_code IN $codes",
            {"codes": codes},
        ) or []
        known = {r["course_code"] for r in existing}
        missing = [c for c in codes if c not in known]
        if missing:
            raise ValueError(f"Unknown course code(s): {', '.join(missing)}")
    await db.query("DELETE enrollment WHERE student_id = $email", {"email": student_email})
    for code in codes:
        await db.query(
            "CREATE enrollment CONTENT { student_id: $email, course_code: $code, assigned_by: $by }",
            {"email": student_email, "code": code, "by": assigned_by or ""},
        )
    return codes


async def build_course_context(course_code: str) -> Dict[str, Any]:
    """Course name/description, document previews and syllabus topics. Cached for a few
    minutes: it is read on every chat message but only changes on ingestion."""
    from app.cache import course_context_cache

    cached = course_context_cache.get(course_code)
    if cached is not None:
        return cached
    ctx = await _build_course_context(course_code)
    course_context_cache.set(course_code, ctx)
    return ctx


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
    await db.query("CREATE course CONTENT $content", {"content": new_course})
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

    invalidate_course_context(course_code)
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

    return res[0]

async def delete_course(course_code: str):
    course_code = validate_course_code(course_code)
    db = await get_db()
    invalidate_course_context(course_code)

    # The course_cascade_delete event (db.py) removes every dependent row.
    await db.query("DELETE course WHERE course_code = $code", {"code": course_code})
    # Also delete related chunks in other tables
    await db.query("DELETE text_chunk WHERE course_code = $code", {"code": course_code})
    await db.query("DELETE image_chunk WHERE course_code = $code", {"code": course_code})
    await db.query("DELETE curriculum_chunk WHERE course_code = $code", {"code": course_code})
    await db.query("DELETE enrollment WHERE course_code = $code", {"code": course_code})
