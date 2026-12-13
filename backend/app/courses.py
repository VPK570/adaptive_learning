from typing import Any, Dict, List, Optional

from app.db import get_db
from app.validation import MAX_COURSE_NAME_LENGTH, MAX_DESCRIPTION_LENGTH, sanitize_text, validate_course_code


async def get_all_courses_data() -> List[Dict[str, Any]]:
    db = await get_db()
    result = await db.query("SELECT * FROM course ORDER BY created_at DESC")
    return result if isinstance(result, list) else []


async def build_course_context(course_code: str) -> Dict[str, Any]:
    from app.topics import get_course_topics

    courses = await get_all_courses_data()
    course_info = next((c for c in courses if c["course_code"] == course_code), {})

    db = await get_db()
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
        "topic_coverage": topic_coverage,
    }

async def create_course(course_code: str, course_name: str, description: str, icon: str = "📚") -> Dict[str, Any]:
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
    await db.query("CREATE course CONTENT $content", {"content": new_course})
    return new_course

async def update_course(course_code: str, course_name: Optional[str] = None, description: Optional[str] = None, icon: Optional[str] = None) -> Dict[str, Any]:
    course_code = validate_course_code(course_code)
    db = await get_db()

    update_data = {}
    if course_name is not None:
        update_data["course_name"] = sanitize_text(course_name, MAX_COURSE_NAME_LENGTH)
    if description is not None:
        update_data["description"] = sanitize_text(description, MAX_DESCRIPTION_LENGTH)
    if icon is not None:
        update_data["icon"] = sanitize_text(icon, 10)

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

    await db.query("DELETE course WHERE course_code = $code", {"code": course_code})
    # Also delete related chunks in other tables
    await db.query("DELETE text_chunk WHERE course_code = $code", {"code": course_code})
    await db.query("DELETE image_chunk WHERE course_code = $code", {"code": course_code})
    await db.query("DELETE curriculum_chunk WHERE course_code = $code", {"code": course_code})
