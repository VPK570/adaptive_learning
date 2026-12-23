import json
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import chat_images
from app.auth import get_current_user_from_request
from app.chat_history import (
    RECORD_ID_RE,
    add_message,
    clear_course_history,
    get_answer_sources,
    get_course_history,
    list_course_sessions,
    set_message_feedback,
)
from app.courses import ensure_course_access
from app.db import get_db
from app.events import log_event
from app.validation import MAX_QUESTION_LENGTH, sanitize_id, sanitize_text, validate_course_code

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/chat-sessions")
async def get_sessions(
    course_code: str,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    user_email = user.get("email", "")
    if not user_email:
        return []
    return await list_course_sessions(course_code, user_email)


@router.post("/chat-sessions", status_code=201)
async def create_session(
    course_code: str,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return {"session_id": uuid.uuid4().hex, "course_code": course_code}


@router.delete("/chat-sessions/{session_id}")
async def delete_session(
    session_id: str,
    course_code: str,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    session_id = sanitize_id(session_id)
    user_email = user.get("email", "")
    await ensure_course_access(user, course_code)
    await clear_course_history(course_code, session_id, user_id=user_email or None)
    await chat_images.delete_session_images(user_email, course_code, session_id)
    return {"status": "success"}


@router.get("/chat-history")
async def get_history(
    course_code: str,
    session_id: str,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    session_id = sanitize_id(session_id)
    user_email = user.get("email", "")
    await ensure_course_access(user, course_code)
    history = await get_course_history(course_code, session_id, user_id=user_email or None)
    if user_email and history:
        try:
            sources = await get_answer_sources(course_code, session_id, user_email, history)
        except Exception as e:  # the conversation matters more than its source links
            logger.warning("chat history sources failed: %s", e)
            sources = {}
        for m in history:
            if m["role"] == "assistant":
                m["sources"] = sources.get(m["id"], [])
    return await _attach_image_urls(history, user_email, course_code)


def _message_image_ids(content: str) -> list[str]:
    try:
        parsed = json.loads(content or "")
    except (TypeError, ValueError):
        return []
    images = parsed.get("images") if isinstance(parsed, dict) else None
    return [i for i in images if isinstance(i, str)] if isinstance(images, list) else []


async def _attach_image_urls(history: list[dict], user_email: str, course_code: str) -> list[dict]:
    """Give each user message freshly signed URLs for its images. Images without a chat_image
    record (uploaded before #116) or owned by someone else get no URL and are not shown."""
    wanted = {m["id"]: _message_image_ids(m.get("content", "")) for m in history if m.get("role") == "user"}
    all_ids = [i for ids in wanted.values() for i in ids]
    records = await chat_images.owned_records(user_email, course_code, all_ids) if all_ids else []
    urls = {r["image_id"]: chat_images.signed_url(r) for r in records}
    for m in history:
        if m["id"] in wanted:
            m["image_urls"] = [urls[i] for i in wanted[m["id"]] if urls.get(i)]
    return history


@router.post("/chat-history")
async def save_chat_message(
    course_code: str,
    session_id: str,
    role: str,
    content: str,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    session_id = sanitize_id(session_id)
    role = sanitize_text(role, 20)
    if role != "user":
        # assistant turns are written only by the server after generation + guardrails
        raise HTTPException(400, "Only user messages can be saved")
    content = sanitize_text(content, MAX_QUESTION_LENGTH * 2)
    user_email = user.get("email", "")
    await ensure_course_access(user, course_code)
    await add_message(course_code, session_id, role, content, user_id=user_email)
    return {"status": "success"}


@router.delete("/chat-history")
async def clear_history(
    course_code: str,
    session_id: str,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    session_id = sanitize_id(session_id)
    user_email = user.get("email", "")
    await ensure_course_access(user, course_code)
    await clear_course_history(course_code, session_id, user_id=user_email or None)
    await chat_images.delete_session_images(user_email, course_code, session_id)
    return {"status": "success"}


async def delete_exchange(message_id: str, user_email: str) -> bool:
    """Delete an assistant message and the user question that produced it.

    Used by "Regenerate": the client removes the old answer before re-asking, so
    the history (and the LLM context built from it) doesn't hold duplicate Q&A.
    """
    raw_id = message_id.split(":", 1)[1] if ":" in message_id else message_id
    if not RECORD_ID_RE.fullmatch(raw_id):
        return False
    db = await get_db()
    rows = await db.query(
        "SELECT course_code, session_id, timestamp FROM type::record('chat_message', $id) "
        "WHERE user_id = $uid AND message_role = 'assistant'",
        {"id": raw_id, "uid": user_email},
    ) or []
    if not rows:
        return False
    msg = rows[0]
    scope = {"code": msg.get("course_code"), "sid": msg.get("session_id"), "uid": user_email,
             "ts": msg.get("timestamp")}
    # The question belongs to this answer only if it comes after the previous answer in the
    # session; otherwise (a missing row) we'd delete an older, unrelated question.
    before = await db.query(
        "SELECT timestamp FROM chat_message WHERE course_code = $code AND session_id = $sid "
        "AND user_id = $uid AND message_role = 'assistant' AND timestamp < $ts "
        "ORDER BY timestamp DESC LIMIT 1",
        scope,
    ) or []
    floor = " AND timestamp > $floor" if before else ""
    prev = await db.query(
        "SELECT id, timestamp FROM chat_message WHERE course_code = $code AND session_id = $sid "
        f"AND user_id = $uid AND message_role = 'user' AND timestamp <= $ts{floor} "
        "ORDER BY timestamp DESC LIMIT 1",
        {**scope, "floor": before[0]["timestamp"]} if before else scope,
    ) or []
    await db.query("DELETE type::record('chat_message', $id)", {"id": raw_id})
    if prev:
        prev_id = str(prev[0]["id"])
        prev_raw = prev_id.split(":", 1)[1] if ":" in prev_id else prev_id
        await db.query("DELETE type::record('chat_message', $id)", {"id": prev_raw})
    return True


@router.delete("/chat/message/{message_id}")
async def delete_message(
    message_id: str,
    user: dict = Depends(get_current_user_from_request),
):
    user_email = user.get("email", "")
    if not user_email:
        raise HTTPException(401, "Not authenticated")
    if not await delete_exchange(message_id, user_email):
        raise HTTPException(404, "Message not found")
    return {"status": "success"}


class MessageFeedbackRequest(BaseModel):
    helpful: bool


@router.post("/chat/message/{message_id}/feedback")
async def message_feedback(
    message_id: str,
    body: MessageFeedbackRequest,
    user: dict = Depends(get_current_user_from_request),
):
    user_email = user.get("email", "")
    if not user_email:
        raise HTTPException(401, "Not authenticated")
    if not await set_message_feedback(message_id, user_email, body.helpful):
        raise HTTPException(404, "Message not found")
    # Data only (#98): feedback earns no XP and doesn't touch mastery.
    raw_id = message_id.split(":", 1)[1] if ":" in message_id else message_id
    db = await get_db()
    rows = await db.query(
        "SELECT course_code, session_id, topic FROM type::record('chat_message', $id)", {"id": raw_id}
    ) or []
    msg = rows[0] if rows else {}
    await log_event(user_email, msg.get("course_code"), "answer_feedback", {
        "helpful": body.helpful, "message_id": f"chat_message:{raw_id}",
        "session_id": msg.get("session_id"), "topic": msg.get("topic"),
    })
    return {"status": "success", "helpful": body.helpful}
