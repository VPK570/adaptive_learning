import asyncio
import logging
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse

from app.auth import require_role
from app.config import settings
from app.courses import (
    course_exists,
    course_topic_by_id,
    ensure_course_access,
    invalidate_course_context,
    remove_file_within,
    run_transaction,
)
from app.db import get_db
from app.pdf_extractor import PDFValidationError, validate_pdf_bytes
from app.schemas import CurriculumDraftAction
from app.task_registry import finish_task, record_task
from app.tasks import ingest_curriculum_task, ingest_pdf_task
from app.validation import (
    MAX_DOCUMENT_TITLE_LENGTH,
    MAX_FILE_SIZE,
    MAX_TOPIC_LENGTH,
    sanitize_text,
    strip_invisible,
    validate_course_code,
)

logger = logging.getLogger(__name__)

router = APIRouter()


async def _read_valid_pdf(file: UploadFile) -> bytes:
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are supported")
    # One byte over the limit is enough to know: a chunked request has no Content-Length for
    # the middleware to check.
    content = await file.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(413, "File size exceeds limit (15MB)")
    try:
        # In a thread: parsing a large PDF would stall every other request of the one API worker.
        await asyncio.to_thread(validate_pdf_bytes, content, file.content_type)
    except PDFValidationError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    return content


def _document_title(filename: str) -> str:
    """Title shown to users and matched on re-upload: the file name without folders or suffix."""
    name = strip_invisible(filename).replace("\\", "/").rsplit("/", 1)[-1]
    title = Path(name).stem.replace("-", " ").replace("_", " ")
    return sanitize_text(title, MAX_DOCUMENT_TITLE_LENGTH) or "Untitled"


async def _enqueue_upload(task, kind: str, prefix: str, file: UploadFile, course_code: str, user: dict, **extra) -> dict:
    """Validate and store an uploaded PDF, then queue the task that ingests it."""
    if not await course_exists(course_code):  # admins pass ensure_course_access for any code
        raise HTTPException(404, f"Course {course_code} not found")
    content = await _read_valid_pdf(file)
    owner = user.get("email", "")
    task_id = uuid.uuid4().hex
    storage_dir = Path(settings.STORAGE_DIR)
    storage_dir.mkdir(parents=True, exist_ok=True)
    # Named after the task, so the reaper can tell whose upload a leftover file is.
    upload = storage_dir / f"{prefix}_{task_id}.pdf"
    try:
        await asyncio.to_thread(upload.write_bytes, content)
        # Record the owner before enqueueing so the task is never visible unowned.
        await record_task(task_id, owner_email=owner, course_code=course_code, kind=kind)
        try:
            await asyncio.to_thread(
                task.apply_async,
                kwargs={"course_code": course_code, "document_title": _document_title(file.filename),
                        "filepath": str(upload), "owner_email": owner, **extra},
                task_id=task_id,
            )
        except Exception as exc:
            logger.exception("Could not queue %s task %s", kind, task_id)
            await finish_task(task_id, "FAILURE", error="The upload could not be queued")
            raise HTTPException(503, "The upload could not be queued. Please try again in a minute.") from exc
    except Exception:
        upload.unlink(missing_ok=True)
        raise
    return {"task_id": task_id, "status": "PENDING"}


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
    return await _enqueue_upload(ingest_pdf_task, "pdf", "ingest", file, course_code, user, topic=topic,
                                 topic_id=topic_id)


async def _enqueue_curriculum(file: UploadFile, course_code: str, topic: str, user: dict, replace: bool) -> dict:
    return await _enqueue_upload(ingest_curriculum_task, "curriculum", "curriculum", file, course_code, user,
                                 topic=topic, replace=replace)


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


async def _delete_document(course_code: str, title: str, chunk_tables: tuple[str, ...], type_filter: str,
                           also: str = "") -> None:
    """Delete a document row, its chunks and its file. 404 if the course has no such document.

    ``type_filter`` keeps a material and a curriculum with the same title apart.
    """
    db = await get_db()
    params = {"code": course_code, "title": title}
    docs = await db.query(
        f"SELECT file_path FROM document WHERE course_code = $code AND filename = $title AND {type_filter}", params,
    ) or []
    found = bool(docs)
    for table in chunk_tables:
        found = found or bool(await db.query(
            f"SELECT id FROM {table} WHERE course_code = $code AND source_title = $title LIMIT 1", params))
    if not found:
        raise HTTPException(404, "Document not found")

    chunk_deletes = " ".join(
        f"DELETE {table} WHERE course_code = $code AND source_title = $title;" for table in chunk_tables)
    await run_transaction(
        db,
        f"BEGIN TRANSACTION; {chunk_deletes}"
        f" DELETE document WHERE course_code = $code AND filename = $title AND {type_filter};"
        f" {also} COMMIT TRANSACTION;",
        params,
    )
    invalidate_course_context(course_code)
    for doc in docs:
        await _remove_unreferenced_pdf(db, doc.get("file_path"))


@router.delete("/materials/{course_code}")
async def delete_material(
    course_code: str,
    filename: str = Query(...),
    user=Depends(require_role("faculty", "admin")),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    await _delete_document(course_code, filename, ("text_chunk", "image_chunk"), "doc_type != 'curriculum'")
    return {"status": "success"}


@router.delete("/curriculum/{course_code}")
async def delete_curriculum(
    course_code: str,
    filename: str = Query(...),
    user=Depends(require_role("faculty", "admin")),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    # One curriculum per course: removing it clears the live tree and any draft.
    live_tables = ("course_topic", "topic_prerequisite", "course_module", "course_outcome", "curriculum_draft")
    await _delete_document(
        course_code, filename, ("curriculum_chunk",), "doc_type = 'curriculum'",
        also=" ".join(f"DELETE {table} WHERE course_code = $code;" for table in live_tables),
    )
    return {"status": "success"}
