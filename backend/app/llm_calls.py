"""One `llm_call` row per LLM request (#98).

ProviderRouter writes the row for every chat / stream / chat_with_schema call: prompt, response,
provider, model, latency, token usage (and cost when the provider reports it), error. Callers
label the call with `purpose`. Every entrypoint that leads to an LLM call binds the user and course
it is made for, so the many helpers in between need no extra arguments: the tutor websocket, quiz,
flashcards and paper routers call `bind_llm_context`, and the Celery ingestion tasks (topic
classification, syllabus extraction) wrap their run in `llm_context` with the course and the
uploader. A row with no course is not covered by course analytics or the course-delete cascade.
The tutor answer is annotated afterwards with its retrieval, citations and verification
(`annotate_llm_call`).

Writers never raise: a telemetry failure must not break the request that produced it.
"""
import contextlib
import contextvars
import logging
from collections.abc import Iterator
from typing import Any

from app.db import get_db

logger = logging.getLogger(__name__)

# Each request/task gets its own copy (asyncio tasks copy the context when they are created).
_llm_ctx: contextvars.ContextVar[dict | None] = contextvars.ContextVar("llm_ctx", default=None)

FIELDS = (
    "user_id", "course_code", "prompt_id", "prompt_version", "purpose",
    "provider", "model", "temperature", "max_tokens",
    "prompt_messages", "response_text",
    "latency_ms", "prompt_tokens", "completion_tokens", "cost_usd",
    "retrieval", "citations", "out_of_scope", "refused", "verified", "verification", "error",
)
_ANNOTATABLE = ("retrieval", "citations", "out_of_scope", "refused", "verified", "verification")


def bind_llm_context(user_id: str | None = None, course_code: str | None = None) -> contextvars.Token:
    """Bind for the rest of the current request (each request runs in its own context copy)."""
    return _llm_ctx.set({"user_id": user_id or None, "course_code": course_code or None})


@contextlib.contextmanager
def llm_context(user_id: str | None = None, course_code: str | None = None) -> Iterator[None]:
    """Bind for the duration of the block only. For code that shares one context across units of
    work, such as a Celery worker running task after task on one thread."""
    token = bind_llm_context(user_id, course_code)
    try:
        yield
    finally:
        _llm_ctx.reset(token)


def current_llm_context() -> dict:
    return _llm_ctx.get() or {}


def _compact(row: dict) -> dict:
    # SCHEMAFULL option<T> fields accept NONE (absent) but reject NULL.
    return {k: v for k, v in row.items() if v is not None}


def _strip_images(messages: list[dict] | None) -> list[dict]:
    """Drop base64 image payloads from prompt messages before storing them."""
    out = []
    for m in messages or []:
        content = m.get("content")
        if isinstance(content, list):
            content = [
                {"type": "image_url", "image_url": "<omitted>"}
                if isinstance(p, dict) and p.get("type") == "image_url" else p
                for p in content
            ]
        out.append({"role": m.get("role"), "content": content})
    return out


def usage_from(data: dict | None) -> dict:
    """Token counts (and cost, when the provider reports it) from an OpenAI-style response."""
    usage = (data or {}).get("usage") or {}
    cost = usage.get("cost")

    def _int(v):
        return int(v) if isinstance(v, (int, float)) else None

    return {
        "prompt_tokens": _int(usage.get("prompt_tokens")),
        "completion_tokens": _int(usage.get("completion_tokens")),
        "cost_usd": float(cost) if isinstance(cost, (int, float)) else None,
    }


def retrieval_summary(chunks: list[dict] | None) -> list[dict]:
    out = []
    for c in chunks or []:
        score = c.get("score")
        if score is None and c.get("distance") is not None:
            score = 1 - c["distance"]
        out.append(_compact({
            "source_title": c.get("source_title"),
            "page": None if c.get("page") is None else str(c.get("page")),
            "score": score,
            "rerank_score": c.get("rerank_score"),
            "content_type": c.get("content_type"),
        }))
    return out


async def record_llm_call(**fields: Any) -> str | None:
    """Write one llm_call row; unknown keys are ignored, user/course default to the bound context."""
    ctx = current_llm_context()
    row = {k: fields.get(k) for k in FIELDS}
    row["user_id"] = row["user_id"] or ctx.get("user_id")
    row["course_code"] = row["course_code"] or ctx.get("course_code")
    row["purpose"] = row["purpose"] or "unspecified"
    # No prompt registry yet (#100): the purpose doubles as the prompt id.
    row["prompt_id"] = row["prompt_id"] or row["purpose"]
    row["prompt_version"] = row["prompt_version"] or "unversioned"
    row["prompt_messages"] = _strip_images(row["prompt_messages"])
    row["retrieval"] = row["retrieval"] or []
    row["citations"] = row["citations"] or []
    if row["temperature"] is not None:
        row["temperature"] = float(row["temperature"])
    try:
        db = await get_db()
        result = await db.query("CREATE llm_call CONTENT $row RETURN id", {"row": _compact(row)})
        if isinstance(result, list):
            result = result[0] if result else None
        return str(result["id"]) if isinstance(result, dict) and result.get("id") is not None else None
    except Exception as e:
        logger.warning("llm_call write failed (purpose=%s): %s", row["purpose"], e)
        return None


async def annotate_llm_call(call_id: str | None, **fields: Any) -> None:
    """Add what is only known after the call (retrieval, citations, verification) to its row."""
    data = _compact({k: fields.get(k) for k in _ANNOTATABLE})
    if not call_id or not data:
        return
    try:
        db = await get_db()
        await db.query("UPDATE type::record($id) MERGE $data", {"id": call_id, "data": data})
    except Exception as e:
        logger.warning("llm_call %s not annotated: %s", call_id, e)
