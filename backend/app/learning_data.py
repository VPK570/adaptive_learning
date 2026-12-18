"""Append-only learning and LLM-call records (issue #98).

`learning_event` holds one row per student action (quiz answer, flashcard review,
chat question, feedback, ...). `llm_call` holds one row per LLM request. Both are
written server-side with server timestamps; writers never raise, so a telemetry
failure can't break the request that produced it.
"""

import contextvars
import hashlib
import logging
from typing import Any

from app.db import get_db

logger = logging.getLogger(__name__)

EVENT_TYPES = {
    "quiz_question_answered",
    "quiz_completed",
    "flashcard_reviewed",
    "chat_question",
    "chat_feedback",
    "reward_awarded",
}

MAX_ANSWER_CHARS = 500

# Who an LLM call is made for. Routers bind it; ProviderRouter reads it when it
# writes the llm_call row. Each request/task gets its own copy of the context.
_llm_ctx: contextvars.ContextVar[dict | None] = contextvars.ContextVar("llm_ctx", default=None)


def bind_llm_context(user_id: str | None = None, course_code: str | None = None) -> None:
    _llm_ctx.set({"user_id": user_id or None, "course_code": course_code or None})


def current_llm_context() -> dict:
    return _llm_ctx.get() or {}


def item_key(text: str) -> str:
    """Stable id for a question/card, derived from its normalized text."""
    norm = " ".join((text or "").lower().split())
    return hashlib.sha1(norm.encode()).hexdigest()[:16]


def _clip(value: Any) -> Any:
    if isinstance(value, str):
        return value[:MAX_ANSWER_CHARS]
    return value


def _compact(row: dict) -> dict:
    # SCHEMAFULL option<T> fields accept NONE (absent) but reject NULL.
    return {k: v for k, v in row.items() if v is not None}


def _record_id(row: Any) -> str | None:
    if isinstance(row, list):
        row = row[0] if row else None
    if isinstance(row, dict) and row.get("id") is not None:
        return str(row["id"])
    return None


async def previous_attempt(user_id: str, item_id: str, event_type: str) -> tuple[int, str | None]:
    """Return (attempt_no for the next event, id of the previous event or None)."""
    db = await get_db()
    rows = await db.query(
        "SELECT id, created_at FROM learning_event WHERE user_id = $uid AND item_id = $iid "
        "AND event_type = $et ORDER BY created_at DESC",
        {"uid": user_id, "iid": item_id, "et": event_type},
    ) or []
    return len(rows) + 1, (str(rows[0]["id"]) if rows else None)


async def record_event(
    user_id: str,
    course_code: str,
    event_type: str,
    *,
    session_id: str | None = None,
    topic_id: str | None = None,
    bloom_level: int | None = None,
    item_id: str | None = None,
    attempt_no: int | None = None,
    retry_of: str | None = None,
    is_correct: bool | None = None,
    answer_given: Any = None,
    answer_expected: Any = None,
    latency_ms: int | None = None,
    source: str | None = None,
    metadata: dict | None = None,
) -> str | None:
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown learning_event type: {event_type}")
    try:
        db = await get_db()
        result = await db.query(
            "CREATE learning_event CONTENT $row",
            {
                "row": _compact({
                    "user_id": user_id,
                    "course_code": course_code,
                    "event_type": event_type,
                    "session_id": session_id,
                    "topic_id": topic_id,
                    "bloom_level": bloom_level,
                    "item_id": item_id,
                    "attempt_no": attempt_no,
                    "retry_of": retry_of,
                    "is_correct": is_correct,
                    "answer_given": None if answer_given is None else str(_clip(answer_given)),
                    "answer_expected": None if answer_expected is None else str(_clip(answer_expected)),
                    "latency_ms": latency_ms,
                    "source": source,
                    "metadata": metadata or {},
                })
            },
        )
        return _record_id(result)
    except Exception as e:
        logger.error("learning_event write failed (%s, user=%s): %s", event_type, user_id, e)
        return None


def _strip_images(messages: list[dict]) -> list[dict]:
    """Drop base64 image payloads from prompt messages before storing them."""
    out = []
    for m in messages or []:
        content = m.get("content")
        if isinstance(content, list):
            parts = []
            for p in content:
                if isinstance(p, dict) and p.get("type") == "image_url":
                    parts.append({"type": "image_url", "image_url": "<omitted>"})
                else:
                    parts.append(p)
            content = parts
        out.append({"role": m.get("role"), "content": content})
    return out


LLM_CALL_FIELDS = (
    "user_id", "course_code", "prompt_id", "prompt_version", "purpose",
    "provider", "model", "temperature", "max_tokens",
    "prompt_messages", "response_text",
    "latency_ms", "prompt_tokens", "completion_tokens", "cost_usd",
    "retrieval", "citations", "out_of_scope", "refused", "verified", "verification", "error",
)


async def record_llm_call(**fields: Any) -> str | None:
    """Write one llm_call row. Unknown keys are ignored; missing user/course come from the bound context."""
    ctx = current_llm_context()
    row = {k: fields.get(k) for k in LLM_CALL_FIELDS}
    row["user_id"] = row["user_id"] or ctx.get("user_id")
    row["course_code"] = row["course_code"] or ctx.get("course_code")
    row["purpose"] = row["purpose"] or "unspecified"
    # No prompt registry yet (#100): the purpose doubles as the prompt id.
    row["prompt_id"] = row["prompt_id"] or row["purpose"]
    row["prompt_version"] = row["prompt_version"] or "unversioned"
    row["prompt_messages"] = _strip_images(row["prompt_messages"] or [])
    row["retrieval"] = row["retrieval"] or []
    row["citations"] = row["citations"] or []
    try:
        db = await get_db()
        result = await db.query("CREATE llm_call CONTENT $row", {"row": _compact(row)})
        return _record_id(result)
    except Exception as e:
        logger.error("llm_call write failed (purpose=%s): %s", row["purpose"], e)
        return None


def usage_from(data: dict | None) -> dict:
    """Pull token counts (and cost, when the provider reports it) from an OpenAI-style response."""
    usage = (data or {}).get("usage") or {}
    cost = usage.get("cost")
    return {
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "cost_usd": float(cost) if isinstance(cost, (int, float)) else None,
    }


def retrieval_summary(chunks: list[dict]) -> list[dict]:
    out = []
    for c in chunks or []:
        score = c.get("score")
        if score is None and c.get("distance") is not None:
            score = 1 - c["distance"]
        out.append({
            "source_title": c.get("source_title"),
            "page": c.get("page"),
            "score": score,
            "rerank_score": c.get("rerank_score"),
            "content_type": c.get("content_type"),
        })
    return out
