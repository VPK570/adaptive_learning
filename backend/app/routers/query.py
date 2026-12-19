import asyncio
import base64
import json
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect

from app.analytics import get_course_mastery
from app.auth import get_current_user_from_request
from app.config import settings
from app.courses import ensure_course_access
from app.learning_data import bind_llm_context, record_event
from app.rewards import CHAT_XP, award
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


@router.get("/health")
async def health():
    from app.config import settings
    from app.db import SurrealDBManager
    from app.provider_router import router as llm_router

    surreal_ok = await SurrealDBManager.health_check()
    providers = await llm_router.health_status()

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
    ks = request.app.state.knowledge_state
    user_email = user.get("email", "")
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    # ponytail: bloom-level classification skipped — add heuristic classifier here if needed
    await ks.update_state(user_email, course_code, "general", 0, body.helpful)
    await record_event(
        user_email, course_code, "chat_feedback", source="chat",
        metadata={"helpful": body.helpful, "question": body.question[:500]},
    )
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
        while True:
            data = await query_queue.get()
            cancel_event.clear()
            gen_task = asyncio.current_task()
            bind_llm_context(user.get("email", ""), data.get("course_code", ""))

            full_response = ""
            metadata = {}

            mastery = await get_course_mastery(user.get("email", ""), data.get("course_code", ""))

            try:
                history = await get_course_history(
                    data.get("course_code", ""),
                    data.get("session_id", "default"),
                    user_id=user.get("email", "") or None,
                )
                image_data = None
                image_ids = data.get("image_ids") or []
                if image_ids:
                    loaded = []
                    for img_id in image_ids:
                        img_path = (UPLOAD_DIR / img_id).resolve()
                        if not str(img_path).startswith(str(UPLOAD_DIR.resolve())):
                            continue
                        if not img_path.is_file():
                            continue
                        raw_bytes = img_path.read_bytes()
                        ext = img_path.suffix.lower()
                        mime = "image/jpeg" if ext == ".jpg" else "image/png"
                        loaded.append({"b64": base64.b64encode(raw_bytes).decode(), "mime": mime})
                    if loaded:
                        image_data = loaded

                async for chunk in engine.query_stream(
                    query=data.get("question", ""),
                    course_code=data.get("course_code", ""),
                    course_name=data.get("course_code", ""),
                    language=data.get("language", "English"),
                    mastery=mastery,
                    bloom_level=data.get("bloom_level"),
                    history=history,
                    top_k=data.get("top_k", 5),
                    images=image_data,
                    source_titles=data.get("source_titles", []),
                    topics=data.get("topics", []),
                ):
                    if cancel_event.is_set():
                        break
                    if chunk["type"] == "metadata":
                        metadata = chunk
                        chunk = {k: v for k, v in chunk.items() if k != "llm_call_id"}
                    await websocket.send_json(chunk)
                    if chunk["type"] == "content":
                        full_response += chunk["content"]

                if not cancel_event.is_set():
                    message_id = None
                    reward = None
                    if full_response:
                        try:
                            cc = data.get("course_code", "")
                            sid = data.get("session_id", "default")
                            uid = user.get("email", "")
                            q = data.get("question", "")
                            topic = (data.get("topics") or [metadata.get("topic") or "general"])[0]
                            db = await get_db()
                            log_row = {
                                "course_code": cc, "question": q, "response_preview": full_response[:200],
                                "cited_sources": metadata.get("cited_sources", []), "user_id": uid,
                            }
                            if metadata.get("out_of_scope") is not None:
                                log_row["out_of_scope"] = metadata["out_of_scope"]
                            await db.query("CREATE query_log CONTENT $row", {"row": log_row})
                            event_id = await record_event(
                                uid, cc, "chat_question", session_id=sid, topic_id=str(topic)[:200],
                                bloom_level=data.get("bloom_level"), source="chat",
                                metadata={
                                    "question": q[:500],
                                    "llm_call_id": metadata.get("llm_call_id"),
                                    "out_of_scope": metadata.get("out_of_scope"),
                                    "refused": metadata.get("refused"),
                                    "verified": metadata.get("verified"),
                                    "generation_error": metadata.get("generation_error"),
                                },
                            )
                            # XP only for answered, on-syllabus questions (capped per day in rewards.award).
                            if event_id and not (
                                metadata.get("out_of_scope") is True
                                or metadata.get("refused")
                                or metadata.get("generation_error")
                            ):
                                reward = await award(user, cc, "chat_question", CHAT_XP, "chat_event", event_id)
                            user_content = json.dumps({"text": q, "images": image_ids})
                            await add_message(cc, sid, "user", user_content, user_id=uid, topic=str(topic)[:200])
                            message_id = await add_message(cc, sid, "assistant", full_response, user_id=uid, topic=str(topic)[:200])
                        except Exception as e:
                            logger.error("Failed to persist query_log for course=%s: %s", data.get("course_code"), e)
                    await websocket.send_json({"type": "done", "message_id": message_id, "rewards": reward})
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.exception("WS query failed")
                try:
                    await websocket.send_json({"type": "error", "content": str(e)})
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

