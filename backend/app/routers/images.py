import asyncio
import logging
import time
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app import chat_images, pictures
from app.auth import get_current_user_from_request
from app.courses import ensure_course_access
from app.validation import MAX_IMAGE_SIZE, sanitize_id, validate_course_code

logger = logging.getLogger(__name__)

router = APIRouter()

JPEG_HEADER = b"\xff\xd8\xff"
PNG_HEADER = b"\x89PNG"


def _validate_image_magic(head: bytes) -> str:
    if head[:3] == JPEG_HEADER:
        return "image/jpeg"
    if head[:4] == PNG_HEADER:
        return "image/png"
    raise HTTPException(status_code=400, detail="Only JPEG and PNG images are supported")


@router.post("/chat-images")
async def upload_image(
    file: UploadFile = File(...),
    session_id: str = Form(...),
    course_code: str = Form(...),
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    safe_session = sanitize_id(session_id)
    user_id = user.get("email", "")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await ensure_course_access(user, course_code)
    if not await chat_images.session_belongs_to(user_id, course_code, safe_session):
        raise HTTPException(status_code=403, detail="This chat session belongs to someone else")

    head = await file.read(4)
    mime = _validate_image_magic(head)
    upload_dir = chat_images.UPLOAD_DIR
    session_dir = upload_dir / safe_session
    session_dir.mkdir(parents=True, exist_ok=True)
    ext = ".jpg" if mime == "image/jpeg" else ".png"
    image_id = f"{safe_session}/{uuid.uuid4().hex}{ext}"
    dest = upload_dir / image_id
    total = len(head)
    try:
        with open(dest, "wb") as f:
            f.write(head)
            while chunk := await file.read(64 * 1024):
                total += len(chunk)
                if total > MAX_IMAGE_SIZE:
                    raise HTTPException(status_code=413, detail="File exceeds 5MB limit")
                f.write(chunk)
        try:
            await asyncio.to_thread(pictures.check_readable, dest)
        except pictures.UnreadablePictureError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        record = await chat_images.create_record(image_id, user_id, course_code, safe_session, str(dest))
    except BaseException:  # too large, disk full, DB down or client gone: keep no orphan file
        dest.unlink(missing_ok=True)
        raise
    logger.info("Uploaded image %s (%d bytes, %s)", image_id, total, mime)
    return {"image_id": image_id, "url": chat_images.signed_url(record)}


@router.get("/chat/images/{session_id}/{file_name}/url")
async def refresh_image_url(
    session_id: str,
    file_name: str,
    user: dict = Depends(get_current_user_from_request),
):
    """A fresh signed URL for one of the caller's images: the old one expires while a chat stays open.

    Not under /chat-images/, whose GETs skip the bearer-token check.
    """
    record = await chat_images.get_record(f"{session_id}/{file_name}")
    if not record or not user.get("email") or record["user_id"] != user["email"]:
        raise HTTPException(status_code=404, detail="Image not found")
    await ensure_course_access(user, record["course_code"])
    return {"url": chat_images.signed_url(record)}


@router.get("/chat-images/{session_id}/{file_name}")
async def get_image(
    session_id: str,
    file_name: str,
    exp: str | None = Query(None),
    sig: str | None = Query(None),
):
    """Public route (no bearer token: <img> can't send one). The signed URL is the credential."""
    if not exp or not sig:
        raise HTTPException(status_code=401, detail="Signed URL required")
    record = await chat_images.get_record(f"{session_id}/{file_name}")
    if not record or not chat_images.verify_signature(record, exp, sig):
        raise HTTPException(status_code=403, detail="Invalid or expired image link")
    path = chat_images.resolve_path(record)
    if path is None:
        raise HTTPException(status_code=404, detail="Image not found")
    max_age = max(0, min(int(exp) - int(time.time()), 600))
    return FileResponse(str(path), headers={"Cache-Control": f"private, max-age={max_age}"})
