import json

from app.db import get_db


async def get_course_history(
    course_code: str, session_id: str, user_id: str | None = None, limit: int | None = None
) -> list[dict]:
    """Chat history oldest-first. With `limit`, only the most recent `limit` messages
    (the tutor prompt never needs more, and long sessions otherwise grow every request)."""
    db = await get_db()
    query = "SELECT * FROM chat_message WHERE course_code = $code AND session_id = $sid"
    params = {"code": course_code, "sid": session_id}
    if user_id:
        query += " AND user_id = $uid"
        params["uid"] = user_id
    if limit:
        query += f" ORDER BY timestamp DESC LIMIT {int(limit)}"
    else:
        query += " ORDER BY timestamp ASC"
    result = await db.query(query, params)
    rows = result if result else []
    if limit:
        rows = list(reversed(rows))
    return [
        {
            "id": str(r["id"]),
            "course_code": r["course_code"],
            "session_id": r["session_id"],
            "role": r["message_role"],
            "content": r["content"],
            "helpful": r.get("helpful"),
            "topic": r.get("topic"),
            "timestamp": str(r.get("timestamp")) if r.get("timestamp") else None,
        }
        for r in rows
    ]


async def add_message(course_code: str, session_id: str, role: str, content: str, user_id: str = "", topic: str = "general") -> str | None:
    db = await get_db()
    result = await db.query(
        "CREATE chat_message CONTENT { course_code: $code, session_id: $sid, message_role: $role, content: $content, user_id: $uid, topic: $topic } RETURN AFTER",
        {"code": course_code, "sid": session_id, "role": role, "content": content, "uid": user_id, "topic": topic},
    )
    if isinstance(result, list) and result:
        return str(result[0].get("id"))
    return None


async def set_message_feedback(message_id: str, user_id: str, helpful: bool) -> bool:
    db = await get_db()
    raw_id = message_id.split(":", 1)[1] if ":" in message_id else message_id
    result = await db.query(
        "UPDATE type::record('chat_message', $id) MERGE { helpful: $helpful } "
        "WHERE user_id = $uid AND message_role = 'assistant' RETURN AFTER",
        {"id": raw_id, "uid": user_id, "helpful": helpful},
    )
    return bool(result)


async def clear_course_history(course_code: str, session_id: str, user_id: str | None = None):
    db = await get_db()
    query = "DELETE chat_message WHERE course_code = $code AND session_id = $sid"
    params = {"code": course_code, "sid": session_id}
    if user_id:
        query += " AND user_id = $uid"
        params["uid"] = user_id
    await db.query(query, params)


def _message_text(content: str) -> str:
    try:
        parsed = json.loads(content)
        if isinstance(parsed, dict) and isinstance(parsed.get("text"), str):
            return parsed["text"]
    except (TypeError, ValueError):
        pass
    return content


async def list_course_sessions(course_code: str, user_id: str) -> list[dict]:
    db = await get_db()
    rows = await db.query(
        "SELECT session_id, message_role, content, timestamp FROM chat_message "
        "WHERE course_code = $code AND user_id = $uid ORDER BY timestamp ASC",
        {"code": course_code, "uid": user_id},
    ) or []

    sessions: dict[str, dict] = {}
    for row in rows:
        sid = row.get("session_id")
        if not sid:
            continue
        entry = sessions.setdefault(sid, {
            "session_id": sid,
            "title": "New chat",
            "created_at": None,
            "updated_at": None,
            "message_count": 0,
        })
        entry["message_count"] += 1
        timestamp = str(row["timestamp"]) if row.get("timestamp") else None
        if timestamp:
            entry["created_at"] = entry["created_at"] or timestamp
            entry["updated_at"] = timestamp
        if entry["title"] == "New chat" and row.get("message_role") == "user":
            entry["title"] = _message_text(row.get("content") or "")[:80] or "New chat"

    return sorted(sessions.values(), key=lambda s: s["updated_at"] or "", reverse=True)
