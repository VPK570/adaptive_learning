import json
import re

from app.db import get_db

# Record ids are generated alphanumerics; anything else can't exist and would only make
# type::record() raise (a 500) instead of a clean "not found".
RECORD_ID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")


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


async def get_answer_sources(course_code: str, session_id: str, user_id: str, history: list[dict]) -> dict[str, list[dict]]:
    """Cited sources per assistant message id, with document links. They are stored on the turn's
    query_log row, which has no message id: rows are paired by the answer's stored preview, newest
    with newest, so a regenerated answer's older row can't take its place."""
    from app.citation import resolve_document_urls

    db = await get_db()
    rows = await db.query(
        "SELECT response_preview, cited_sources, timestamp FROM query_log WHERE user_id = $uid "
        "AND course_code = $code AND session_id = $sid ORDER BY timestamp ASC",
        {"uid": user_id, "code": course_code, "sid": session_id},
    ) or []
    by_preview: dict[str, list[list[dict]]] = {}
    for r in rows:
        by_preview.setdefault(r.get("response_preview") or "", []).append(r.get("cited_sources") or [])
    found: dict[str, list[dict]] = {}
    for m in reversed(history):
        logged = by_preview.get((m.get("content") or "")[:200]) if m.get("role") == "assistant" else None
        if logged and (sources := logged.pop()):
            found[m["id"]] = sources
    urls = await resolve_document_urls([s.get("source_title", "") for ss in found.values() for s in ss], course_code)
    return {mid: [{**s, "file_url": urls.get(s.get("source_title", ""))} for s in ss] for mid, ss in found.items()}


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
    if not RECORD_ID_RE.fullmatch(raw_id):
        return False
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
    """The student's chat sessions in a course, most recently active first.

    Counts and timestamps are aggregated in the database; only user messages (short) are
    fetched, for the titles. Assistant answers, by far the bulk of the table, never leave it."""
    db = await get_db()
    params = {"code": course_code, "uid": user_id}
    stats = await db.query(
        "SELECT session_id, count() AS message_count, time::min(timestamp) AS created_at, "
        "time::max(timestamp) AS updated_at FROM chat_message "
        "WHERE course_code = $code AND user_id = $uid GROUP BY session_id",
        params,
    ) or []
    firsts = await db.query(
        "SELECT session_id, content, timestamp FROM chat_message "
        "WHERE course_code = $code AND user_id = $uid AND message_role = 'user' ORDER BY timestamp ASC",
        params,
    ) or []
    titles: dict[str, str] = {}
    for row in firsts:
        sid = row.get("session_id")
        if sid and sid not in titles:
            titles[sid] = _message_text(row.get("content") or "")[:80]

    sessions = []
    for row in stats:
        sid = row.get("session_id")
        if not sid:
            continue
        sessions.append({
            "session_id": sid,
            "title": titles.get(sid) or "New chat",
            "created_at": str(row["created_at"]) if row.get("created_at") else None,
            "updated_at": str(row["updated_at"]) if row.get("updated_at") else None,
            "message_count": int(row.get("message_count") or 0),
        })
    return sorted(sessions, key=lambda s: s["updated_at"] or "", reverse=True)
