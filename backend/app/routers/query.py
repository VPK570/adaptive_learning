import asyncio
import base64
import json
import logging
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket
from pydantic import ValidationError

from app import chat_images, ws_limits
from app.auth import get_current_user_from_request
from app.config import settings
from app.courses import ensure_course_access
from app.events import log_event
from app.llm_calls import bind_llm_context
from app.schemas import ChatFeedbackRequest, ChunkItem, QueryRequest
from app.validation import (
    MAX_QUESTION_LENGTH,
    sanitize_id,
    sanitize_student_query,
    sanitize_text,
    validate_course_code,
)

logger = logging.getLogger(__name__)

router = APIRouter()

@router.get("/health")
async def health():
    """Dependency report, always HTTP 200. Use /readyz for routing decisions.

    Provider status comes from a TTL cache (PROVIDER_HEALTH_TTL), so this public
    endpoint cannot drive a provider call per request.
    """
    from app.config import settings
    from app.db import SurrealDBManager
    from app.readiness import provider_health

    surreal_ok = await SurrealDBManager.health_check(timeout=settings.READINESS_TIMEOUT)
    providers = await provider_health.get()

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
            page=int(c.get("page") or 0),
            content_type=c["content_type"],
            # keyword-only hits have no vector distance
            score=round(1 - c["distance"], 3) if c.get("distance") is not None else 0.0,
        )
        for c in chunks
    ]


INTERNAL_ERROR = {"type": "error", "code": "internal", "retryable": True,
                  "content": "Something went wrong answering that. Please try again."}


def _parse_frame(message: dict) -> dict | None:
    """The JSON object in a WebSocket frame, or None if it isn't one."""
    try:
        raw = json.loads(message.get("text") or message.get("bytes") or b"")
    except (ValueError, RecursionError):
        return None
    return raw if isinstance(raw, dict) else None


def _drop_surrogates(text: str) -> str:
    """Replace unpaired UTF-16 surrogates. A browser produces one when it cuts a question in the
    middle of an emoji; neither the database nor the LLM request can encode it."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _query_from_frame(raw: dict) -> dict:
    """Validated query data of a "query" frame. Raises ValueError with a message for the user."""
    body = raw.get("data")
    if isinstance(body, dict) and isinstance(body.get("question"), str):
        body = {**body, "question": _drop_surrogates(body["question"])}
    if isinstance(body, dict) and isinstance(passage := body.get("passage"), dict):
        body = {**body, "passage": {k: _drop_surrogates(v) if isinstance(v, str) else v for k, v in passage.items()}}
    try:
        req = QueryRequest.model_validate(body)
    except ValidationError as e:
        # Not str(e): that names our internal models and echoes the input back.
        err = e.errors()[0]
        name = ".".join(str(p) for p in err["loc"]) or "data"
        if name == "question" and err["type"] == "string_too_long":
            raise ValueError(f"your question is too long (maximum {MAX_QUESTION_LENGTH} characters)") from None
        raise ValueError(f"{name}: {err['msg']}") from None
    data = {
        **req.model_dump(),
        "question": sanitize_text(req.question, MAX_QUESTION_LENGTH),
        "course_code": validate_course_code(req.course_code),
        "session_id": sanitize_id(req.session_id),
        "source_titles": [sanitize_text(t, 200) for t in req.source_titles[:20]],
        "topics": [sanitize_text(t, 200) for t in req.topics[:20]],
    }
    if not sanitize_student_query(data["question"]):  # empty, or nothing but invisible characters
        raise ValueError("Question is required")
    if req.passage and not sanitize_student_query(req.passage.text):
        raise ValueError("the highlighted passage is empty")
    return data


WS_AUTH_SUBPROTOCOL = "bearer"  # browsers can't set headers on a WebSocket; the JWT rides as a subprotocol


def _ws_bearer_token(websocket: WebSocket) -> str | None:
    """Token from ``Sec-WebSocket-Protocol: bearer, <jwt>`` (``new WebSocket(url, ['bearer', jwt])``)."""
    offered = [p.strip() for p in websocket.headers.get("sec-websocket-protocol", "").split(",")]
    if len(offered) == 2 and offered[0] == WS_AUTH_SUBPROTOCOL and 0 < len(offered[1]) <= 4096:
        return offered[1]
    return None


async def _ws_authenticate(websocket: WebSocket) -> tuple[dict, dict] | None:
    """(user, token payload) for the handshake's bearer token, or None."""
    from app.auth import decode_token, get_user_by_email, token_revoked

    token = _ws_bearer_token(websocket)
    if token is None:
        return None
    try:
        payload = decode_token(token)
    except HTTPException:
        return None
    user = await get_user_by_email(str(payload.get("sub") or ""))
    if not user or not user.get("is_active", True) or token_revoked(payload, user):
        return None
    return user, payload


async def _ws_still_authorized(payload: dict) -> bool:
    """Re-checked before each query, so an open socket can't outlive its token's expiry, the
    account being disabled, or a password change (user lookups are cached for a few seconds)."""
    from app.auth import get_user_cached, token_revoked

    exp = payload.get("exp")
    if isinstance(exp, (int, float)) and exp <= time.time():
        return False
    user = await get_user_cached(str(payload.get("sub") or ""))
    return bool(user and user.get("is_active", True) and not token_revoked(payload, user))


def _limit_key(user: dict) -> str:
    """Per-account limiter key: the stable user id, else the normalised email, so case variants of
    one address can never count as separate accounts."""
    return str(user.get("id") or user.get("email") or "").strip().lower()


@router.websocket("/query/ws")
async def query_ws(websocket: WebSocket):
    # Authenticate BEFORE accepting: an unauthenticated client never gets an open socket. Closing
    # before accept makes Starlette deny the handshake (close code 1008, policy violation).
    # Course access is checked per query below, since one socket can serve several courses.
    try:
        auth = await _ws_authenticate(websocket)
    except Exception:
        logger.exception("WS auth failed")
        auth = None
    if auth is None:
        await websocket.close(code=1008)
        return
    user, token_payload = auth
    await websocket.accept(subprotocol=WS_AUTH_SUBPROTOCOL)
    await websocket.send_json({"type": "auth_ok"})

    # One pending query slot (latest wins) and at most one generation task at a time. Each
    # generation has its own cancel event, so cancelling one can never touch the consumer loop
    # or a later generation. Every accepted query holds a per-user QueryLease (ws_limits) that is
    # released when its generation finishes or is cancelled, superseded or disconnected.
    limit_key = _limit_key(user)
    limiter = ws_limits.limiter
    query_queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    last_query_data = None
    active: dict = {"task": None, "cancel": None, "lease": None, "stop": None}
    conn: dict = {"replaced": False, "recv_task": None}

    def drop_pending():
        try:
            _, lease = query_queue.get_nowait()
        except asyncio.QueueEmpty:
            return
        lease.release()

    def cancel_active():
        drop_pending()
        if active["cancel"] is not None:
            active["cancel"].set()
        if active["lease"] is not None:
            active["lease"].release()  # free the slot now; the cancelled task can no longer write
        task = active["task"]
        if task is not None and not task.done():
            task.cancel()

    def enqueue_latest(data, lease):
        cancel_active()
        query_queue.put_nowait((data, lease))

    async def start_query(data) -> bool:
        lease, code, retry_after = limiter.try_start_query(limit_key)
        if lease is None:
            if code == "busy":
                msg = {"type": "error", "code": "busy",
                       "content": "Please wait for the current answer to finish (or stop it) first."}
            else:
                secs = max(1, int(retry_after + 0.999))
                msg = {"type": "error", "code": "rate_limited", "retry_after": secs,
                       "content": f"You're sending questions too quickly. Try again in {secs}s."}
            await websocket.send_json(msg)
            return False
        enqueue_latest(data, lease)
        return True

    class _Conn:
        def evict(self):
            # Called synchronously by the limiter when a newer connection of this user arrives:
            # free this socket's query slots at once so the new one is never told "busy".
            conn["replaced"] = True
            cancel_active()
            if conn["recv_task"] is not None:
                conn["recv_task"].cancel()

    handle = _Conn()

    async def handle_frame(raw: dict) -> bool:
        """Act on one client message. False once the socket has been closed."""
        nonlocal last_query_data
        t = raw.get("type")
        if t == "ping":
            await websocket.send_json({"type": "pong"})
        elif t == "cancel":
            # The student pressed Stop: the partial answer is kept (#165). Any other
            # cancel (superseded, disconnect, eviction) discards it.
            if active["stop"] is not None:
                active["stop"]["requested"] = True
            cancel_active()
        elif t in ("query", "regenerate"):
            if not await _ws_still_authorized(token_payload):
                cancel_active()
                await websocket.close(code=1008)
                return False
            try:
                if t == "regenerate":
                    # Access may have ended (unenrolled) since the question was first asked.
                    if last_query_data is None:
                        raise ValueError("there is no question to answer again on this connection")
                    data = last_query_data
                    await ensure_course_access(user, data["course_code"])
                else:
                    data = _query_from_frame(raw)
                    await ensure_course_access(user, data["course_code"])
                    data["image_paths"] = await _owned_image_paths(user, data)
            except ValueError as e:
                await websocket.send_json({"type": "error", "content": f"Invalid query: {e}"})
                return True
            except HTTPException as e:
                await websocket.send_json({"type": "error", "content": str(e.detail)})
                return True
            last_query_data = data
            await start_query(data)
        return True

    async def receiver():
        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                raw = _parse_frame(message)
                if raw is None:
                    await websocket.send_json({"type": "error", "content": "Invalid query: malformed message"})
                    continue
                try:
                    if not await handle_frame(raw):
                        return
                except Exception:
                    # e.g. the database is down during an access check. The query was not started;
                    # say so and keep the socket, instead of leaving the client waiting.
                    logger.exception("WS message handling failed")
                    await websocket.send_json(INTERNAL_ERROR)
        except Exception as e:  # the send above failed: the client is gone
            logger.info("WS receiver ended: %s", e.__class__.__name__)
        finally:
            cancel_active()

    async def generate(data: dict, cancel_event: asyncio.Event, stop: dict):
        from app.chat_history import add_message, get_course_history
        from app.db import get_db
        engine = websocket.app.state.engine
        uid = user.get("email", "")
        bind_llm_context(uid, data.get("course_code", ""))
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
            image_data = await asyncio.to_thread(_load_chat_images, data.get("image_paths") or [])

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
                passage=data.get("passage"),
            ):
                if cancel_event.is_set():
                    break
                if chunk["type"] == "error":
                    # Generation failed: the client shows the error with Retry. Nothing is saved
                    # (no query_log, chat messages, learning event or XP) and no `done` follows.
                    await websocket.send_json(chunk)
                    return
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

            if cancel_event.is_set():
                # A stale generation must not report done; only a Stop keeps its partial answer.
                _save_stopped(stop, data, uid, full_response, metadata, image_ids, add_message, websocket)
                return
            message_id = None
            turn: dict = {}
            stop["saved"] = True  # the full turn is saved below; a late Stop must not add a copy
            if full_response:
                try:
                    # Shielded: a cancel arriving now stops the reply, not the write, so the turn
                    # is never left half-saved (query_log without its chat messages).
                    message_id = await _shielded(
                        _persist_turn(data, uid, full_response, metadata, image_ids, add_message, get_db,
                                      user=user, out=turn))
                except Exception as e:
                    logger.error("Failed to persist query_log for course=%s: %s", data.get("course_code"), e)
            if not cancel_event.is_set():
                await websocket.send_json({"type": "done", "message_id": message_id, "rewards": turn.get("rewards")})
        except asyncio.CancelledError:
            _save_stopped(stop, data, uid, full_response, metadata, image_ids, add_message, websocket)
            raise
        except Exception:
            logger.exception("WS query failed")
            if not cancel_event.is_set():
                try:
                    await websocket.send_json(INTERNAL_ERROR)
                except Exception:
                    pass

    async def runner():
        while True:
            data, lease = await query_queue.get()
            cancel_event = asyncio.Event()
            stop = {"requested": False, "saved": False}
            task = asyncio.create_task(generate(data, cancel_event, stop))
            active["task"], active["cancel"], active["lease"], active["stop"] = task, cancel_event, lease, stop
            # asyncio.wait never raises when the generation is cancelled, so the loop survives it.
            try:
                await asyncio.wait([task])
            finally:
                lease.release()
                if active["task"] is task:
                    active["task"], active["cancel"], active["lease"], active["stop"] = None, None, None, None

    recv_task = asyncio.create_task(receiver())
    run_task = asyncio.create_task(runner())
    conn["recv_task"] = recv_task
    limiter.register_connection(limit_key, handle)
    try:
        # The connection lives as long as the receiver (or until a newer connection of the same
        # user evicts it); the runner only ends by cancellation. asyncio.wait never raises.
        await asyncio.wait([recv_task])
    finally:
        limiter.unregister_connection(limit_key, handle)
        cancel_active()
        generation = active["task"]  # the runner clears active[] once it ends, so keep a ref
        run_task.cancel()
        recv_task.cancel()
        try:
            await _wait_cancel_safe(run_task, recv_task, generation)
        finally:
            drop_pending()
            if active["lease"] is not None:
                active["lease"].release()
        if conn["replaced"]:
            try:
                await websocket.close(code=ws_limits.REPLACED_CLOSE_CODE, reason=ws_limits.REPLACED_CLOSE_REASON)
            except Exception:
                pass


async def _wait_cancel_safe(*tasks: asyncio.Task | None) -> None:
    """Wait until every task has finished, even if the calling task is cancelled meanwhile.

    The handler's cleanup must not be cut short when the handler itself is cancelled (server
    shutdown, or a test client tearing the connection down): that would orphan the generation
    task. Unlike ``asyncio.gather``, this re-raises the caller's OWN CancelledError once the tasks
    are done. gather would raise a child's CancelledError instead, dropping the cancel message the
    canceller (e.g. an AnyIO cancel scope) uses to recognise and absorb its own cancellation (#156).
    """
    pending = [t for t in tasks if t is not None]
    cancelled: asyncio.CancelledError | None = None
    while not all(t.done() for t in pending):
        try:
            await asyncio.wait(pending)
        except asyncio.CancelledError as e:
            cancelled = cancelled or e
    if cancelled is not None:
        raise cancelled


# Strong refs to shielded writes that outlive a cancelled generation (asyncio keeps only weak refs).
_background_writes: set[asyncio.Task] = set()


def _log_orphaned_write(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error("Background turn persistence failed: %s", task.exception())


async def _shielded(coro):
    """Run ``coro`` to completion even if the awaiting task is cancelled. The caller still sees
    the CancelledError; the write finishes in the background."""
    task = asyncio.ensure_future(coro)
    _background_writes.add(task)
    task.add_done_callback(_background_writes.discard)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        task.add_done_callback(_log_orphaned_write)  # nobody is left to see its result
        raise


def _save_stopped(stop: dict, data: dict, uid: str, partial: str, metadata: dict, image_ids: list,
                  add_message, websocket: WebSocket | None = None) -> None:
    """Keep a stopped answer (#165): the question and the partial answer, flagged `stopped`.

    Runs in the background (the generation is being cancelled) and at most once per generation.
    No query_log, learning event or XP: the turn was not completed. Once saved, the client gets
    ``{"type": "stopped", "message_id": ...}`` (if the socket is still open) so Regenerate can
    remove the saved copy."""
    if not stop.get("requested") or stop.get("saved") or not partial.strip():
        return
    stop["saved"] = True
    async def save_and_notify():
        message_id = await _persist_stopped_turn(data, uid, partial, metadata, image_ids, add_message)
        if websocket is not None and message_id:
            try:
                await websocket.send_json({"type": "stopped", "message_id": message_id})
            except Exception:
                pass  # the socket is gone; the answer is saved all the same

    task = asyncio.ensure_future(save_and_notify())
    _background_writes.add(task)
    task.add_done_callback(_background_writes.discard)
    task.add_done_callback(_log_orphaned_write)


def _user_content(data: dict, image_ids: list) -> str:
    """A student's turn as stored in chat_message."""
    content = {"text": data.get("question", ""), "images": image_ids}
    if data.get("passage"):
        content["passage"] = data["passage"]
    return json.dumps(content)


async def _persist_stopped_turn(data: dict, uid: str, partial: str, metadata: dict, image_ids: list,
                                add_message) -> str | None:
    from app.chat_history import answer_meta

    cc = data.get("course_code", "")
    sid = data.get("session_id", "default")
    topic = str(metadata.get("topic") or "general")[:200]
    await add_message(cc, sid, "user", _user_content(data, image_ids), user_id=uid, topic=topic)
    return await add_message(cc, sid, "assistant", partial, user_id=uid, topic=topic,
                             meta=answer_meta(metadata, stopped=True))


async def _owned_image_paths(user: dict, data: dict) -> list[str]:
    """Paths of the query's image_ids, which must all be the user's uploads in this course and
    session (#116). Raises ValueError on any unknown or foreign id."""
    image_ids = data.get("image_ids") or []
    if not image_ids:
        return []
    records = await chat_images.owned_records(
        user.get("email", ""), data["course_code"], image_ids, session_id=data["session_id"],
    )
    if len(records) != len(set(image_ids)):
        raise ValueError("unknown image")
    return [str(chat_images.UPLOAD_DIR / r["image_id"]) for r in records]


def _load_chat_images(paths: list[str]) -> list[dict] | None:
    loaded = []
    root = chat_images.UPLOAD_DIR.resolve()
    for p in paths:
        img_path = Path(p).resolve()
        if not img_path.is_relative_to(root) or not img_path.is_file():
            continue
        ext = img_path.suffix.lower()
        mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
        loaded.append({"b64": base64.b64encode(img_path.read_bytes()).decode(), "mime": mime})
    return loaded or None


_PUBLIC_META_KEYS = (
    "type", "verified", "verification_reason", "out_of_scope", "cited_sources", "topic", "intent",
    "strategy", "question_bloom", "chunks_retrieved", "text_chunks", "image_chunks", "scope",
)


def _public_metadata(meta: dict) -> dict:
    """What the student's browser gets. The full trace and guard detail go to query_log."""
    out = {k: meta[k] for k in _PUBLIC_META_KEYS if k in meta}
    guard = meta.get("guard") or {}
    out["redacted"] = bool(guard.get("redacted"))
    return out


def _chat_xp_eligible(metadata: dict) -> bool:
    """Tutor XP only for an answered, on-subject question: not for refusals (off-subject, exam
    questions), not for failed generations. Feedback (thumbs up/down) never earns XP."""
    guard = metadata.get("guard") or {}
    return not (
        metadata.get("out_of_scope")
        or metadata.get("scope") == "off_subject"
        or metadata.get("strategy") in ("refuse_off_topic", "refuse_exam")
        or guard.get("error") or guard.get("refused")
    )


async def _record_chat_question(user: dict | None, uid: str, data: dict, metadata: dict, topic: str) -> dict | None:
    """chat_question learning event (#98) and its XP (#99). XP is keyed by the question's text and
    the UTC day, so regenerating or re-asking the same question earns nothing new."""
    from app.rewards import CHAT_XP, award, item_key, today_utc

    cc = data.get("course_code", "")
    q = data.get("question", "")
    passage = data.get("passage")
    # "Explain this" about another passage is another question.
    qk = item_key(f"{q} {passage['text']}" if passage else q)
    eligible = _chat_xp_eligible(metadata)
    await log_event(uid, cc, "chat_question", {
        "session_id": data.get("session_id", "default"), "question": q[:500], "question_key": qk, "topic": topic,
        "scope": metadata.get("scope"), "out_of_scope": bool(metadata.get("out_of_scope")),
        "strategy": metadata.get("strategy"), "verified": metadata.get("verified"),
        "llm_call_id": (metadata.get("trace") or {}).get("llm_call_id"), "eligible": eligible,
        **({"passage": {"document": passage["document"], "page": passage["page"]}} if passage else {}),
    })
    if not eligible or not user:
        return None
    return await award(user, cc, "chat_question", CHAT_XP, "chat_question", f"{today_utc().isoformat()}:{qk}")


async def _persist_turn(data: dict, uid: str, full_response: str, metadata: dict, image_ids: list,
                        add_message, get_db, *, user: dict | None = None, out: dict | None = None) -> str | None:
    """Write the turn: query_log, the chat_question event (+ XP when `user` is given, reported in
    `out["rewards"]`) and the two chat messages. Returns the assistant message id."""
    cc = data.get("course_code", "")
    sid = data.get("session_id", "default")
    q = data.get("question", "")
    topic = str(metadata.get("topic") or "general")[:200]
    db = await get_db()
    await db.query(
        "CREATE query_log CONTENT { course_code: $cc, question: $q, response_preview: $r, cited_sources: $s, "
        "user_id: $uid, session_id: $sid, out_of_scope: $oos, topic: $topic, intent: $intent, "
        "question_bloom: $qb, strategy: $strategy, mastery: $mastery, trace: $trace, guard: $guard, "
        "verified: $verified, latency_ms: $lat, scope: $scope, scope_layer: $scope_layer, timestamp: time::now() }",
        {
            "cc": cc, "q": q, "r": full_response[:200], "s": metadata.get("cited_sources", []), "uid": uid,
            "sid": sid, "oos": bool(metadata.get("out_of_scope")), "topic": topic,
            "intent": metadata.get("intent"), "qb": metadata.get("question_bloom"),
            "strategy": metadata.get("strategy"), "mastery": metadata.get("mastery"),
            "trace": {**(metadata.get("trace") or {}), "passage": data["passage"]} if data.get("passage")
            else metadata.get("trace"),
            "guard": metadata.get("guard"),
            "verified": metadata.get("verified"), "lat": metadata.get("latency_ms"),
            "scope": metadata.get("scope"), "scope_layer": metadata.get("scope_layer"),
        },
    )
    try:
        rewards = await _record_chat_question(user, uid, data, metadata, topic)
    except Exception as e:  # rewards/telemetry must never lose the turn
        logger.warning("chat_question event/XP failed: %s", e)
        rewards = None
    if out is not None:
        out["rewards"] = rewards
    if (metadata.get("guard") or {}).get("error"):
        return None  # don't put a failed generation into the conversation history
    await add_message(cc, sid, "user", _user_content(data, image_ids), user_id=uid, topic=topic)
    from app.chat_history import answer_meta
    return await add_message(cc, sid, "assistant", full_response, user_id=uid, topic=topic,
                             meta=answer_meta(metadata))
