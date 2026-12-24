"""What the PDF reader shows: the pages of a unit (#194) and a student's highlights (#196).

Documents are matched by id first and by title second: a file that was uploaded again has a new id,
and a unit or highlight made before that still belongs to it.
"""
import hashlib
import json
from typing import Any

from app.chat_history import RECORD_ID_RE
from app.db import get_db

MAX_HIGHLIGHTS_PER_COURSE = 1000


class HighlightLimitError(Exception):
    """The student has as many highlights in this course as we keep."""


def record_key(record_id: str, table: str) -> str | None:
    """The part after "table:", or None when no such record can exist."""
    key = record_id.removeprefix(f"{table}:")
    return key if RECORD_ID_RE.fullmatch(key) else None


async def readable_documents(course_code: str) -> list[dict[str, Any]]:
    """The course's notes that have a PDF, newest first. Never the syllabus."""
    return await (await get_db()).query(
        "SELECT id, filename, file_url, created_at FROM document "
        "WHERE course_code = $cc AND doc_type = 'material' AND file_url != NONE ORDER BY created_at DESC",
        {"cc": course_code},
    ) or []


def find_document(documents: list[dict[str, Any]], document_id: str, title: str) -> dict[str, Any] | None:
    return (next((d for d in documents if str(d["id"]) == document_id), None)
            or next((d for d in documents if d["filename"] == title), None))


async def get_unit(course_code: str, unit_id: str, *, drafts: bool) -> dict[str, Any] | None:
    """A unit with what to read in it, in order. Pages of a deleted document are left out."""
    key = record_key(unit_id, "unit")
    rows = await (await get_db()).query(
        "SELECT * FROM type::record('unit', $key) WHERE course_code = $cc AND (status = 'published' OR $drafts)",
        {"key": key, "cc": course_code, "drafts": drafts},
    ) if key else []
    if not rows:
        return None
    unit = rows[0]
    documents = await readable_documents(course_code)
    pages = []
    for part in unit.get("pages") or []:
        doc = find_document(documents, part["document_id"], part["document"])
        if doc and part["first"] <= part["last"]:
            pages.append({"document": doc["filename"], "file_url": doc["file_url"],
                          "first": part["first"], "last": part["last"]})
    return {"id": str(unit["id"]), "title": unit["title"], "module_no": unit["module_no"], "pages": pages}


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(row["id"]), "document": row["document"], "page": row["page"], "text": row["text"],
            "rects": (row.get("position") or {}).get("rects") or []}


async def list_highlights(user_email: str, course_code: str) -> list[dict[str, Any]]:
    rows = await (await get_db()).query(
        "SELECT * FROM highlight WHERE user_id = $uid AND course_code = $cc ORDER BY created_at",
        {"uid": user_email, "cc": course_code},
    ) or []
    return [_public(r) for r in rows]


async def add_highlight(user_email: str, course_code: str, document: str, page: int, text: str,
                        rects: list) -> dict[str, Any] | None:
    """Save a highlight; the same one twice is kept once. None when the course has no such document."""
    doc = next((d for d in await readable_documents(course_code) if d["filename"] == document), None)
    if doc is None:
        return None
    db = await get_db()
    key = hashlib.sha256(json.dumps([user_email, course_code, document, page, text, rects]).encode()).hexdigest()
    total = await db.query(
        "SELECT count() FROM highlight WHERE user_id = $uid AND course_code = $cc GROUP ALL",
        {"uid": user_email, "cc": course_code},
    )
    if total and total[0]["count"] >= MAX_HIGHLIGHTS_PER_COURSE:
        raise HighlightLimitError
    rows = await db.query(
        "UPSERT type::record('highlight', $key) SET user_id = $uid, course_code = $cc, document_id = $doc_id, "
        "document = $doc, page = $page, text = $text, position = { rects: $rects } RETURN AFTER",
        {"key": key, "uid": user_email, "cc": course_code, "doc_id": str(doc["id"]), "doc": document,
         "page": page, "text": text, "rects": rects},
    )
    return _public(rows[0])


async def delete_highlight(user_email: str, highlight_id: str) -> bool:
    """False when the student has no such highlight, also when it is someone else's."""
    key = record_key(highlight_id, "highlight")
    if key is None:
        return False
    return bool(await (await get_db()).query(
        "DELETE type::record('highlight', $key) WHERE user_id = $uid RETURN BEFORE", {"key": key, "uid": user_email}))
