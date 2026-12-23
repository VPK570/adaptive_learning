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
    return [_history_row(r) for r in rows]


def _consistent_label(verified, reason, *, redacted: bool, stopped: bool) -> tuple[bool | None, str | None]:
    """The verified/unsupported label as it may be shown for an answer in this state (#165).

    The grounding check runs on the full generated answer, before redaction and before a Stop
    cuts it short, so its "verified" does not describe a redacted or partial answer: neither is
    ever shown as verified. A stopped answer had no check of what it shows, so it carries no
    label. A reason is kept only with an unverified (False) label."""
    if stopped:
        return None, None
    if not isinstance(verified, bool) or (verified and redacted):
        return None, None
    if verified:
        return True, None
    return False, (str(reason) if reason else None)


def _history_row(r: dict) -> dict:
    redacted, stopped = bool(r.get("redacted")), bool(r.get("stopped"))
    verified, reason = _consistent_label(r.get("verified"), r.get("verification_reason"),
                                         redacted=redacted, stopped=stopped)
    return {
        "id": str(r["id"]),
        "course_code": r["course_code"],
        "session_id": r["session_id"],
        "role": r["message_role"],
        "content": r["content"],
        "helpful": r.get("helpful"),
        "topic": r.get("topic"),
        "timestamp": str(r.get("timestamp")) if r.get("timestamp") else None,
        # What the answer showed live (#165); None/absent on questions and older messages.
        # The label is re-checked against the stored flags, so a stale one is never restored.
        "sources": r.get("sources") or [],
        "verified": verified,
        "verification_reason": reason,
        "redacted": redacted,
        "stopped": stopped,
    }


def _stored_source(s: dict) -> dict:
    """One cited source in the shape the chat_message schema declares."""
    out = {
        "source_title": str(s.get("source_title") or ""),
        "page": str(s["page"]) if s.get("page") is not None else "",
        "content_type": str(s.get("content_type") or "text"),
        "has_image": bool(s.get("has_image")),
    }
    if s.get("file_url"):
        out["file_url"] = str(s["file_url"])
    return out


_ANSWER_META_KEYS = ("sources", "verified", "verification_reason", "redacted", "stopped")


def answer_meta(metadata: dict | None, *, stopped: bool = False) -> dict:
    """The parts of a streamed answer's metadata that are stored with the assistant message, so a
    reloaded chat shows the same citations, banners and Stopped label as the live one (#165).

    `metadata` is the engine's final event, written after the output guardrails, so it describes
    the stored (post-redaction) text; the label is still normalised for the redacted/stopped
    state, the same way it is on restore."""
    m = metadata or {}
    out: dict = {}
    sources = m.get("cited_sources")
    if isinstance(sources, list):
        out["sources"] = [_stored_source(s) for s in sources if isinstance(s, dict)]
    redacted = bool((m.get("guard") or {}).get("redacted"))
    verified, reason = _consistent_label(m.get("verified"), m.get("verification_reason"),
                                         redacted=redacted, stopped=stopped)
    if verified is not None:
        out["verified"] = verified
    if reason:
        out["verification_reason"] = reason[:500]
    if redacted:
        out["redacted"] = True
    if stopped:
        out["stopped"] = True
    return out


async def add_message(course_code: str, session_id: str, role: str, content: str, user_id: str = "",
                      topic: str = "general", meta: dict | None = None) -> str | None:
    db = await get_db()
    record = {"course_code": course_code, "session_id": session_id, "message_role": role, "content": content,
              "user_id": user_id, "topic": topic}
    record.update({k: v for k, v in (meta or {}).items() if k in _ANSWER_META_KEYS and v is not None})
    result = await db.query("CREATE chat_message CONTENT $rec RETURN AFTER", {"rec": record})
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
