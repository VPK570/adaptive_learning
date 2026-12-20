import os
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile

from app.auth import require_role
from app.config import settings
from app.courses import ensure_course_access, invalidate_course_context, remove_file_within
from app.db import get_db
from app.pdf_extractor import PDFValidationError, validate_pdf_bytes
from app.task_registry import record_task
from app.tasks import ingest_curriculum_task, ingest_pdf_task
from app.validation import (
    MAX_COURSE_NAME_LENGTH,
    MAX_FILE_SIZE,
    MAX_TOPIC_LENGTH,
    sanitize_text,
    validate_course_code,
)

router = APIRouter()


async def _read_valid_pdf(file: UploadFile) -> bytes:
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are supported")
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(413, "File size exceeds limit (15MB)")
    try:
        validate_pdf_bytes(content, file.content_type)
    except PDFValidationError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    return content


@router.post("/ingest")
async def ingest_pdf(
    file: Annotated[UploadFile, Form(description="PDF file to ingest")],
    course_code: Annotated[str, Form()] = "BAECE102",
    topic: Annotated[str, Form()] = "",
    user=Depends(require_role("faculty", "admin")),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(topic, MAX_TOPIC_LENGTH)

    content = await _read_valid_pdf(file)

    storage_dir = Path(settings.STORAGE_DIR)
    storage_dir.mkdir(parents=True, exist_ok=True)
    temp_path = str(storage_dir / f"ingest_{uuid.uuid4().hex}.pdf")
    try:
        with open(temp_path, "wb") as f:
            f.write(content)

        title = Path(file.filename).stem.replace("-", " ").replace("_", " ")
        title = sanitize_text(title, MAX_COURSE_NAME_LENGTH)

        # Record the owner before enqueueing so the task is never visible unowned.
        task_id = uuid.uuid4().hex
        await record_task(task_id, owner_email=user.get("email", ""), course_code=course_code, kind="pdf")
        ingest_pdf_task.apply_async(
            kwargs={"course_code": course_code, "document_title": title, "filepath": temp_path, "topic": topic},
            task_id=task_id,
        )
        return {"task_id": task_id, "status": "PENDING"}
    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


@router.post("/curriculum")
async def upload_curriculum(
    file: Annotated[UploadFile, Form(...)],
    course_code: Annotated[str, Form(...)],
    topic: Annotated[str, Form()] = "",
    user=Depends(require_role("faculty", "admin")),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(topic, MAX_TOPIC_LENGTH)
    content = await _read_valid_pdf(file)

    storage_dir = Path(settings.STORAGE_DIR)
    storage_dir.mkdir(parents=True, exist_ok=True)
    temp_path = str(storage_dir / f"curriculum_{uuid.uuid4().hex}.pdf")
    try:
        with open(temp_path, "wb") as f:
            f.write(content)

        title = Path(file.filename).stem.replace("-", " ").replace("_", " ")
        title = sanitize_text(title, MAX_COURSE_NAME_LENGTH)

        # Record the owner before enqueueing so the task is never visible unowned.
        task_id = uuid.uuid4().hex
        await record_task(task_id, owner_email=user.get("email", ""), course_code=course_code, kind="curriculum")
        ingest_curriculum_task.apply_async(
            kwargs={"course_code": course_code, "document_title": title, "filepath": temp_path, "topic": topic},
            task_id=task_id,
        )
        return {"task_id": task_id, "status": "PENDING"}
    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


async def _remove_unreferenced_pdf(db, file_path: str | None) -> None:
    """PDFs are stored by content hash, so two documents can share one file: only delete it
    once no document row points at it, and never outside PDFS_DIR."""
    if not file_path:
        return
    others = await db.query("SELECT id FROM document WHERE file_path = $fp LIMIT 1", {"fp": file_path})
    if not others:
        remove_file_within(file_path, settings.PDFS_DIR)


@router.delete("/materials/{course_code}")
async def delete_material(
    course_code: str,
    filename: str = Query(...),
    user=Depends(require_role("faculty", "admin")),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    # Get file_path from document record for physical file cleanup
    db = await get_db()
    doc = await db.query(
        "SELECT file_path FROM document WHERE course_code = $code AND filename = $title",
        {"code": course_code, "title": filename},
    )
    file_path = doc[0].get("file_path") if doc else None

    await db.query("DELETE text_chunk WHERE course_code = $code AND source_title = $title",
                   {"code": course_code, "title": filename})
    await db.query("DELETE image_chunk WHERE course_code = $code AND source_title = $title",
                   {"code": course_code, "title": filename})
    await db.query("DELETE document WHERE course_code = $code AND filename = $title",
                   {"code": course_code, "title": filename})

    invalidate_course_context(course_code)
    await _remove_unreferenced_pdf(db, file_path)
    return {"status": "success"}


@router.delete("/curriculum/{course_code}")
async def delete_curriculum(
    course_code: str,
    filename: str = Query(...),
    user=Depends(require_role("faculty", "admin")),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    db = await get_db()

    # Get file_path from document record for physical file cleanup
    doc = await db.query(
        "SELECT file_path FROM document WHERE course_code = $code AND filename = $title",
        {"code": course_code, "title": filename},
    )
    file_path = doc[0].get("file_path") if doc else None

    await db.query("DELETE curriculum_chunk WHERE course_code = $code AND source_title = $title",
                   {"code": course_code, "title": filename})
    await db.query("DELETE document WHERE course_code = $code AND filename = $title",
                   {"code": course_code, "title": filename})
    # ponytail: clear topics instead of re-extracting
    await db.query("DELETE course_topic WHERE course_code = $code", {"code": course_code})
    await db.query("DELETE topic_prerequisite WHERE course_code = $code", {"code": course_code})

    invalidate_course_context(course_code)
    await _remove_unreferenced_pdf(db, file_path)
    return {"status": "success"}
