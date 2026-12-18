import asyncio
import base64
import json
import logging
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect

from app.auth import get_current_user_from_request
from app.config import settings
from app.courses import ensure_course_access
from app.events import log_event
from app.schemas import ChatFeedbackRequest, ChunkItem, QueryRequest
from app.validation import (
    MAX_QUESTION_LENGTH,
    sanitize_id,
    sanitize_text,
    validate_course_code,
)

logger = logging.getLogger(__name__)

router = APIRouter()

UPLOAD_DIR = Path(settings.UPLOAD_DIR) / "chat"


# /health is public, so provider probes are cached rather than run per request.
PROVIDER_HEALTH_TTL_S = 30.0
_provider_health: dict = {"at": 0.0, "status": None}
# Single-flight: concurrent /health calls on a stale cache share one probe instead of each
# firing their own against the providers.
_provider_health_lock = asyncio.Lock()


def _provider_health_fresh() -> bool:
    return (_provider_health["status"] is not None
            and time.monotonic() - _provider_health["at"] <= PROVIDER_HEALTH_TTL_S)


async def _cached_provider_health() -> dict[str, bool]:
    from app.provider_router import router as llm_router

    if _provider_health_fresh():
        return _provider_health["status"]
    async with _provider_health_lock:
        if not _provider_health_fresh():  # another request may have refreshed while we waited
            _provider_health["status"] = await llm_router.health_status()
            _provider_health["at"] = time.monotonic()
    return _provider_health["status"]


@router.get("/health")
async def health():
    """Dependency report, always HTTP 200. Use /readyz for routing decisions."""
    from app.config import settings
    from app.db import SurrealDBManager

    surreal_ok = await SurrealDBManager.health_check()
    providers = await _cached_provider_health()

    deps_ok = [surreal_ok, providers["llm"], providers["embeddings"]]
    status = "ok" if all(deps_ok) else "degraded"

    return {
        "status": status,
        "version": "1.0.0",
        "dependencies": {
            "surrealdb": "ok" if surreal_ok else "error",
            f"llm ({settings.LLM_PROVIDER})": "ok" if providers["llm"] else "error",
            f"embeddings ({settings.EMBEDDING_PROVIDER})": "ok" if providers["embeddings"] else "error",
        },
    }


@router.post("/chat/feedback")
async def chat_feedback(
    body: ChatFeedbackRequest,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    """Helpfulness rating of an answer. This is satisfaction data, not evidence of what the
    student knows, so it is logged for the study and deliberately does NOT touch mastery."""
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    await log_event(user.get("email", ""), course_code, "answer_feedback",
                    {"helpful": body.helpful, "question": sanitize_text(body.question, MAX_QUESTION_LENGTH)})
    return {"status": "updated"}


@router.get("/stats")
async def get_stats(
    request: Request,
    course_code: str = "BAECE102",
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    stats = await request.app.state.rag.get_course_stats(course_code)
    return stats


@router.get("/chunks")
async def get_chunks(
    request: Request,
    course_code: str = "BAECE102",
    query: str = "",
    top_k: int = Query(5, ge=1, le=20),
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    q = sanitize_text(query, MAX_QUESTION_LENGTH)

    chunks = await request.app.state.rag.retrieve(query=q, course_code=course_code, top_k=top_k)
    return [
        ChunkItem(
            chunk_id=c["chunk_id"],
            text=c["text"],
            source_title=c["source_title"],
            page=c["page"],
            content_type=c["content_type"],
            score=round(1 - c["distance"], 3),
        )
        for c in chunks
    ]


@router.websocket("/query/ws")
async def query_ws(websocket: WebSocket):
    from app.auth import decode_token, get_user_by_email

    await websocket.accept()
    try:
        first = await asyncio.wait_for(websocket.receive_json(), timeout=10.0)
        token = first.get("token") if first.get("type") == "auth" else None
        payload = decode_token(token) if isinstance(token, str) and len(token) <= 4096 else None
        user = await get_user_by_email(payload.get("sub", "")) if payload else None
        if not user or not user.get("is_active", True):
            await websocket.close(code=4001)
            return
        await websocket.send_json({"type": "auth_ok"})
    except Exception:
        try:
            await websocket.close(code=4001)
        except Exception:
            pass
        return

    cancel_event = asyncio.Event()
    query_queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    last_query_data = None
    gen_task = None

    async def receiver():
        nonlocal last_query_data, gen_task
        try:
            async for raw in websocket.iter_json():
                t = raw.get("type")
                if t == "ping":
                    await websocket.send_json({"type": "pong"})
                elif t == "cancel":
                    cancel_event.set()
                elif t == "regenerate":
                    if last_query_data is not None:
                        cancel_event.set()
                        if gen_task is not None and not gen_task.done():
                            gen_task.cancel()
                        await query_queue.put(last_query_data)
                elif t == "query":
                    try:
                        req = QueryRequest.model_validate(raw.get("data", {}))
                        data = {
                            **req.model_dump(),
                            "question": sanitize_text(req.question, MAX_QUESTION_LENGTH),
                            "course_code": validate_course_code(req.course_code),
                            "session_id": sanitize_id(req.session_id),
                            "source_titles": [sanitize_text(t, 200) for t in req.source_titles[:20]],
                            "topics": [sanitize_text(t, 200) for t in req.topics[:20]],
                        }
                        if not data["question"]:
                            raise ValueError("Question is required")
                        await ensure_course_access(user, data["course_code"])
                    except (ValueError, TypeError) as e:
                        await websocket.send_json({"type": "error", "content": f"Invalid query: {e}"})
                        continue
                    except HTTPException as e:
                        await websocket.send_json({"type": "error", "content": str(e.detail)})
                        continue
                    last_query_data = data
                    cancel_event.set()
                    if gen_task is not None and not gen_task.done():
                        gen_task.cancel()
                    await query_queue.put(data)
        except WebSocketDisconnect:
            cancel_event.set()
            if gen_task is not None and not gen_task.done():
                gen_task.cancel()

    async def runner():
        nonlocal gen_task
        from app.chat_history import add_message, get_course_history
        from app.db import get_db
        engine = websocket.app.state.engine
        uid = user.get("email", "")
        while True:
            data = await query_queue.get()
            cancel_event.clear()
            gen_task = asyncio.current_task()

            full_response = ""
            metadata = {}

            try:
                history = await get_course_history(
                    data.get("course_code", ""),
                    data.get("session_id", "default"),
                    user_id=uid or None,
                    limit=settings.MAX_HISTORY_TURNS * 2,
                )
                image_ids = data.get("image_ids") or []
                image_data = await asyncio.to_thread(_load_chat_images, image_ids)

                async for chunk in engine.query_stream(
                    query=data.get("question", ""),
                    course_code=data.get("course_code", ""),
                    language=data.get("language", "English"),
                    bloom_level=data.get("bloom_level"),
                    history=history,
                    top_k=data.get("top_k", 5),
                    images=image_data,
                    source_titles=data.get("source_titles", []),
                    topics=data.get("topics", []),
                    student_id=uid,
                ):
                    if cancel_event.is_set():
                        break
                    if chunk["type"] == "metadata":
                        metadata = chunk
                        final_text = chunk.pop("final_text", None)
                        if final_text is not None:
                            full_response = final_text
                        await websocket.send_json(_public_metadata(chunk))
                        continue
                    await websocket.send_json(chunk)
                    if chunk["type"] == "content":
                        full_response += chunk["content"]
                    elif chunk["type"] == "replace":
                        full_response = chunk["content"]

                if not cancel_event.is_set():
                    message_id = None
                    if full_response:
                        try:
                            message_id = await _persist_turn(data, uid, full_response, metadata, image_ids,
                                                             add_message, get_db)
                        except Exception as e:
                            logger.error("Failed to persist query_log for course=%s: %s", data.get("course_code"), e)
                    await websocket.send_json({"type": "done", "message_id": message_id})
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("WS query failed")
                try:
                    await websocket.send_json({"type": "error", "content": "Something went wrong answering that. Please try again."})
                except Exception:
                    pass

    try:
        await asyncio.gather(receiver(), runner())
    except WebSocketDisconnect:
        pass
    finally:
        cancel_event.set()
        if gen_task is not None and not gen_task.done():
            gen_task.cancel()



def _load_chat_images(image_ids: list[str]) -> list[dict] | None:
    loaded = []
    root = UPLOAD_DIR.resolve()
    for img_id in image_ids:
        img_path = (UPLOAD_DIR / img_id).resolve()
        if not str(img_path).startswith(str(root)) or not img_path.is_file():
            continue
        ext = img_path.suffix.lower()
        mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
        loaded.append({"b64": base64.b64encode(img_path.read_bytes()).decode(), "mime": mime})
    return loaded or None


_PUBLIC_META_KEYS = (
    "type", "verified", "verification_reason", "out_of_scope", "cited_sources", "topic", "intent",
    "strategy", "question_bloom", "chunks_retrieved", "text_chunks", "image_chunks",
)


def _public_metadata(meta: dict) -> dict:
    """What the student's browser gets. The full trace and guard detail go to query_log."""
    out = {k: meta[k] for k in _PUBLIC_META_KEYS if k in meta}
    guard = meta.get("guard") or {}
    out["redacted"] = bool(guard.get("redacted"))
    return out


async def _persist_turn(data: dict, uid: str, full_response: str, metadata: dict, image_ids: list,
                        add_message, get_db) -> str | None:
    cc = data.get("course_code", "")
    sid = data.get("session_id", "default")
    q = data.get("question", "")
    topic = str(metadata.get("topic") or "general")[:200]
    db = await get_db()
    await db.query(
        "CREATE query_log CONTENT { course_code: $cc, question: $q, response_preview: $r, cited_sources: $s, "
        "user_id: $uid, session_id: $sid, out_of_scope: $oos, topic: $topic, intent: $intent, "
        "question_bloom: $qb, strategy: $strategy, mastery: $mastery, trace: $trace, guard: $guard, "
        "verified: $verified, latency_ms: $lat, timestamp: time::now() }",
        {
            "cc": cc, "q": q, "r": full_response[:200], "s": metadata.get("cited_sources", []), "uid": uid,
            "sid": sid, "oos": bool(metadata.get("out_of_scope")), "topic": topic,
            "intent": metadata.get("intent"), "qb": metadata.get("question_bloom"),
            "strategy": metadata.get("strategy"), "mastery": metadata.get("mastery"),
            "trace": metadata.get("trace"), "guard": metadata.get("guard"),
            "verified": metadata.get("verified"), "lat": metadata.get("latency_ms"),
        },
    )
    if (metadata.get("guard") or {}).get("error"):
        return None  # don't put a failed generation into the conversation history
    user_content = json.dumps({"text": q, "images": image_ids})
    await add_message(cc, sid, "user", user_content, user_id=uid, topic=topic)
    return await add_message(cc, sid, "assistant", full_response, user_id=uid, topic=topic)
