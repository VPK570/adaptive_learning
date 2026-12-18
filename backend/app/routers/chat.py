import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import get_current_user_from_request
from app.chat_history import (
    add_message,
    clear_course_history,
    get_course_history,
    list_course_sessions,
    set_message_feedback,
)
from app.courses import ensure_course_access
from app.db import get_db
from app.learning_data import record_event
from app.validation import MAX_QUESTION_LENGTH, sanitize_id, sanitize_text, validate_course_code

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
    return await get_course_history(course_code, session_id, user_id=user_email or None)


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
    raw_id = message_id.split(":", 1)[1] if ":" in message_id else message_id
    db = await get_db()
    rows = await db.query(
        "SELECT course_code, session_id, topic FROM type::record('chat_message', $id)", {"id": raw_id}
    ) or []
    if rows:
        msg = rows[0]
        # Feedback is recorded as data only: it earns no XP and doesn't touch mastery.
        await record_event(
            user_email, msg.get("course_code", ""), "chat_feedback",
            session_id=msg.get("session_id"), topic_id=msg.get("topic"), source="chat",
            metadata={"helpful": body.helpful, "message_id": f"chat_message:{raw_id}"},
        )
    return {"status": "success", "helpful": body.helpful}
