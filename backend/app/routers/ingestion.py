import os
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse

from app.auth import require_role
from app.config import settings
from app.courses import course_topic_by_id, ensure_course_access, invalidate_course_context, remove_file_within
from app.db import get_db
from app.pdf_extractor import PDFValidationError, validate_pdf_bytes
from app.schemas import CurriculumDraftAction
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
    topic_id: Annotated[str, Form(max_length=100)] = "",
    user=Depends(require_role("faculty", "admin")),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    topic_id = topic_id.strip()
    if topic_id:
        # Tag from the curriculum picker: chunks store the topic name, resolved from this course only.
        topic = (await course_topic_by_id(course_code, topic_id))["topic_name"]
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
            kwargs={"course_code": course_code, "document_title": title, "filepath": temp_path, "topic": topic,
                    "topic_id": topic_id, "owner_email": user.get("email", "")},
            task_id=task_id,
        )
        return {"task_id": task_id, "status": "PENDING"}
    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


async def _enqueue_curriculum(file: UploadFile, course_code: str, topic: str, user: dict, replace: bool) -> dict:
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
            kwargs={"course_code": course_code, "document_title": title, "filepath": temp_path,
                    "topic": topic, "replace": replace, "owner_email": user.get("email", "")},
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

@router.post("/curriculum")
async def upload_curriculum(
    request: Request,
    file: Annotated[UploadFile, Form(...)],
    course_code: Annotated[str, Form(...)],
    topic: Annotated[str, Form()] = "",
    user=Depends(require_role("faculty", "admin")),
):
    """Upload a course's syllabus. A course holds one curriculum: when it already has
    one this returns 409 and the client must replace it explicitly (PUT)."""
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(topic, MAX_TOPIC_LENGTH)
    if await request.app.state.curriculum.has_curriculum(course_code):
        return JSONResponse(status_code=409, content={
            "detail": "course already has a curriculum",
            "replace_endpoint": "PUT /curriculum",
        })
    return await _enqueue_curriculum(file, course_code, topic, user, replace=False)


@router.put("/curriculum")
async def replace_curriculum(
    file: Annotated[UploadFile, Form(...)],
    course_code: Annotated[str, Form(...)],
    topic: Annotated[str, Form()] = "",
    user=Depends(require_role("faculty", "admin")),
):
    """Replace the course's syllabus. The old document and chunks are swapped out in
    the ingest transaction; live topics change only when the new draft is approved."""
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(topic, MAX_TOPIC_LENGTH)
    return await _enqueue_curriculum(file, course_code, topic, user, replace=True)


@router.get("/curriculum/draft")
async def get_curriculum_draft(
    request: Request,
    course_code: str = Query(...),
    user=Depends(require_role("faculty", "admin")),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    # No pending draft is the normal state: answer 200 with null rather than a 404 the
    # browser logs as a failed request on every course-page load.
    return await request.app.state.curriculum.get_draft(course_code) or None


async def _draft_course(request: Request, draft_id: str, user: dict) -> str:
    """Resolve a draft to its course and check the caller may manage that course."""
    draft = await request.app.state.curriculum.find_draft(draft_id)
    if not draft or draft.get("status") != "pending":
        raise HTTPException(404, "No pending curriculum draft with that id")
    await ensure_course_access(user, draft["course_code"])
    return draft["course_code"]


@router.put("/curriculum/draft")
async def save_curriculum_draft(
    request: Request,
    body: CurriculumDraftAction,
    user=Depends(require_role("faculty", "admin")),
):
    if body.payload is None:
        raise HTTPException(400, "payload is required")
    course_code = await _draft_course(request, body.draft_id, user)
    return await request.app.state.curriculum.save_draft(course_code, body.draft_id, body.payload)


@router.post("/curriculum/approve")
async def approve_curriculum_draft(
    request: Request,
    body: CurriculumDraftAction,
    user=Depends(require_role("faculty", "admin")),
):
    course_code = await _draft_course(request, body.draft_id, user)
    try:
        return await request.app.state.curriculum.approve_draft(course_code, body.draft_id, body.payload)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/curriculum/reject")
async def reject_curriculum_draft(
    request: Request,
    body: CurriculumDraftAction,
    user=Depends(require_role("faculty", "admin")),
):
    course_code = await _draft_course(request, body.draft_id, user)
    await request.app.state.curriculum.reject_draft(course_code, body.draft_id)
    return {"status": "rejected"}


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
    # One curriculum per course: removing it clears the live tree and any draft.
    from app.topics import clear_curriculum
    await clear_curriculum(course_code)
    await db.query("DELETE curriculum_draft WHERE course_code = $code", {"code": course_code})

    invalidate_course_context(course_code)
    await _remove_unreferenced_pdf(db, file_path)
    return {"status": "success"}
