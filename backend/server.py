import asyncio
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from surrealdb.errors import ConnectionUnavailableError
from websockets.exceptions import WebSocketException

load_dotenv()

sys.path.insert(0, str(Path(__file__).parent))

from app.logging_middleware import configure_logging, new_request_id, request_id_var  # noqa: E402
from app.metrics import metrics  # noqa: E402

# Every log record carries request_id; LOG_FORMAT=json gives one JSON object per line.
configure_logging(os.getenv("LOG_FORMAT", "text").lower())

from app.auth import decode_token, get_user_cached, token_revoked  # noqa: E402
from app.config import settings  # noqa: E402
from app.curriculum import CurriculumManager  # noqa: E402
from app.knowledge_state import KnowledgeStateManager  # noqa: E402
from app.observability import HTTP_LATENCY, HTTP_REQUESTS, metrics_access_allowed  # noqa: E402
from app.provider_router import ProviderTransientError  # noqa: E402
from app.query_engine import QueryEngine  # noqa: E402
from app.rag import RAGPipeline  # noqa: E402
from app.routers import admin as admin_routes  # noqa: E402
from app.routers import (  # noqa: E402
    analytics,
    chat,
    courses,
    flashcards,
    images,
    ingestion,
    module_test,
    paper,
    query,
    quiz,
    reader,
    revision,
    rewards,
    roadmap,
)
from app.routers import auth as auth_routes
from app.routers import collab as collab_routes
from app.routers import tasks as tasks_routes
from app.routers import users as users_routes
from app.validation import MAX_FILE_SIZE  # noqa: E402

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.auth import _create_user, get_user_by_email, hash_password
    from app.db import SurrealDBManager
    await SurrealDBManager.get_db()

    if settings.ENV == "development":
        defaults = [
            ("student@test.com", "password123", "student"),
            ("faculty@test.com", "password123", "faculty"),
            ("admin@test.com", "password123", "admin"),
        ]
        for email, pw, role in defaults:
            existing = await get_user_by_email(email)
            if not existing:
                await _create_user(email, hash_password(pw), role)
                logger.info("Created default dev user: %s (%s)", email, role)

    app.state.rag = RAGPipeline()
    app.state.engine = QueryEngine()
    app.state.curriculum = CurriculumManager()
    app.state.knowledge_state = KnowledgeStateManager()
    logger.info("Starting up RAG pipeline API (env=%s)...", settings.ENV)
    yield
    logger.info("Shutting down...")
    from app.provider_router import router as llm_router
    try:
        await llm_router.aclose()
    except Exception:
        logger.exception("Could not close the LLM HTTP client")
    finally:
        await SurrealDBManager.reset()


_is_prod = settings.ENV == "production"
app = FastAPI(
    title="Adaptive Learning RAG API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if _is_prod else "/docs",
    redoc_url=None if _is_prod else "/redoc",
    openapi_url=None if _is_prod else "/openapi.json",
)

_rate_limit_uri = settings.RATE_LIMIT_STORAGE_URI or (
    settings.REDIS_URL if settings.ENV == "production" else "memory://"
)
def _rate_limit_key(request: Request) -> str:
    """Per-user when authenticated: on campus, hundreds of students share one NAT IP,
    and a per-IP bucket would throttle a whole lab as if it were one person."""
    user = getattr(request.state, "user", None)
    if user and user.get("email"):
        return "u:" + user["email"]
    return "ip:" + get_remote_address(request)


def _build_limiter(storage_uri: str) -> Limiter:
    """Without the in-memory fallback, slowapi turns a Redis outage into a 500 on every request.
    Its Redis calls are synchronous, so short socket timeouts keep a hung Redis from stalling
    the event loop."""
    options = {"socket_connect_timeout": 1, "socket_timeout": 1} if storage_uri.startswith("redis") else {}
    return Limiter(
        key_func=_rate_limit_key, default_limits=[settings.RATE_LIMIT_DEFAULT], storage_uri=storage_uri,
        storage_options=options, in_memory_fallback_enabled=True,
    )


limiter = _build_limiter(_rate_limit_uri)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Modules whose plain ValueErrors are written for the person making the request.
_USER_FACING_MODULES = ("app.auth", "app.collab", "app.courses", "app.validation")


def _raising_module(exc: BaseException) -> str:
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    return tb.tb_frame.f_globals.get("__name__", "") if tb is not None else ""


def _error_response(exc: Exception) -> JSONResponse:
    """The response for an exception no handler dealt with. Details go to the log, not the client."""
    if isinstance(exc, (ConnectionError, TimeoutError, ConnectionUnavailableError, WebSocketException)):
        logger.error("Dependency unavailable: %s: %s", type(exc).__name__, exc, exc_info=exc)
        return _unavailable()
    if isinstance(exc, ProviderTransientError) or _raising_module(exc) == "app.provider_router":
        logger.error("AI provider error: %s: %s", type(exc).__name__, exc, exc_info=exc)
        return JSONResponse(status_code=502, content={
            "detail": "The AI service could not complete this request. Please try again."})
    logger.error("Unhandled exception: %s: %s", type(exc).__name__, exc, exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


def _unavailable() -> JSONResponse:
    return JSONResponse(status_code=503, headers={"Retry-After": "5"}, content={
        "detail": "The service is temporarily unavailable. Please try again in a moment."})


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    """Only our own validation messages reach the client. Subclasses (pydantic's ValidationError,
    JSONDecodeError, UnicodeError) and ValueErrors from anywhere else, such as a provider response
    quoted in the message, are server errors."""
    module = _raising_module(exc)
    if type(exc) is ValueError and (module in _USER_FACING_MODULES or module.startswith("app.routers.")):
        return JSONResponse(status_code=400, content={"detail": str(exc)})
    return _error_response(exc)


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError):
    """FastAPI's own 422 body repeats what was submitted (`input`, `ctx`), passwords included."""
    return JSONResponse(status_code=422, content={
        "detail": [{"type": e["type"], "loc": e["loc"], "msg": e["msg"]} for e in exc.errors()],
    })


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    # Last resort, for a crash in the middleware itself; metrics_middleware handles the rest.
    return _error_response(exc)


# ---------------------------------------------------------------- middleware
# Starlette runs the last one registered first. A request passes through:
#   request ID -> CORS -> metrics/errors -> auth -> rate limit -> body limit -> route
# CORS wraps everything that can answer early, so the browser can read 401, 429 and 500 responses.

# Anything that isn't a file upload: JSON, login forms.
MAX_BODY_SIZE = 2 * 1024 * 1024


class BodyLimitMiddleware:
    """413 for oversized bodies. Content-Length is only a claim, and a chunked request has none,
    so the bytes are also counted as they arrive and reading stops at the limit."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        upload = headers.get("content-type", "").lower().startswith("multipart/form-data")
        limit = MAX_FILE_SIZE if upload else MAX_BODY_SIZE
        detail = (f"File size exceeds limit ({MAX_FILE_SIZE // (1024 * 1024)}MB)" if upload
                  else "Request body is too large")
        close = {"Connection": "close"}  # don't keep reading what's left of the body

        declared = headers.get("content-length")
        if declared is not None:
            if not (declared.isascii() and declared.isdigit()):
                await JSONResponse({"detail": "Invalid Content-Length"}, 400, close)(scope, receive, send)
                return
            if int(declared) > limit:
                await JSONResponse({"detail": detail}, 413, close)(scope, receive, send)
                return

        received = 0

        async def counted_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # FastAPI re-raises an HTTPException from the body reader as is.
                    raise HTTPException(status_code=413, detail=detail, headers=close)
            return message

        await self.app(scope, counted_receive, send)


app.add_middleware(BodyLimitMiddleware)
app.add_middleware(SlowAPIMiddleware)

# Skip JWT auth for these. /metrics is not public: it does its own check
# (internal network without a proxy hop, or METRICS_TOKEN) in the handler.
PUBLIC_PREFIXES = ("/auth", "/health", "/healthz", "/readyz", "/metrics", "/docs", "/openapi.json", "/redoc")


def _is_public(path: str) -> bool:
    # Whole path segments only: "/auth" must not also open a future "/authors".
    return any(path == p or path.startswith(p + "/") for p in PUBLIC_PREFIXES)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    # GET /chat-images/... carries no bearer token (it is an <img src>); the route itself
    # requires a valid, unexpired signed URL instead (app/chat_images.py, #116).
    if _is_public(path) or request.method == "OPTIONS" or \
       (request.method == "GET" and path.startswith("/chat-images/")):
        return await call_next(request)

    auth = request.headers.get("Authorization")
    if not auth or not auth.startswith("Bearer "):
        return JSONResponse(status_code=401, content={"detail": "Not authenticated"})

    try:
        payload = decode_token(auth[len("Bearer "):])
    except Exception:
        return JSONResponse(status_code=401, content={"detail": "Not authenticated"})
    try:
        user = await get_user_cached(payload.get("sub", ""))
    except Exception:
        # Not a 401: the frontend signs the user out on those, so a database blip would
        # end every open session.
        logger.exception("Could not look up the user for an authenticated request")
        return _unavailable()
    if not user or not user.get("is_active", True) or token_revoked(payload, user):
        return JSONResponse(status_code=401, content={"detail": "Not authenticated"})
    request.state.user = user

    return await call_next(request)


_NO_ACCESS_LOG = ("/healthz", "/readyz", "/metrics")


def _route_label(request: Request) -> str:
    """Route template (e.g. /courses/{course_code}) so metric labels stay low-cardinality."""
    route = request.scope.get("route")
    return getattr(route, "path", None) or "unmatched"


def _observe(request: Request, status: int, duration_s: float) -> None:
    rid = request_id_var.get()
    # The path arrives percent-decoded: escape control characters so it can't forge log lines.
    path = request.url.path.encode("unicode_escape").decode("ascii")
    metrics.record(request.method, path, status, duration_s * 1000, rid)
    route = _route_label(request)
    HTTP_REQUESTS.labels(method=request.method, route=route, status=str(status)).inc()
    HTTP_LATENCY.labels(method=request.method, route=route).observe(duration_s)
    if request.url.path not in _NO_ACCESS_LOG or status >= 400:
        logger.info(
            "%s %s %s %.1fms", request.method, path, status, duration_s * 1000,
            extra={"method": request.method, "path": path, "status": status,
                   "duration_ms": round(duration_s * 1000, 1)},
        )


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:
        # Answered here rather than by Starlette's outermost error handler, so that the
        # response still gets its CORS headers and X-Request-ID.
        response = _error_response(exc)
    _observe(request, response.status_code, time.perf_counter() - start)
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Registered last so it is the outermost middleware: every log line and metric
# recorded further in (auth, metrics, handlers) sees the request ID.
@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    rid = new_request_id(request.headers.get("X-Request-ID"))
    request.state.request_id = rid
    token = request_id_var.set(rid)
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response
    finally:
        request_id_var.reset(token)


@app.get("/healthz")
@limiter.exempt
async def healthz():
    """Liveness: the process is up and serving. No dependency calls."""
    return {"status": "ok"}


@app.get("/readyz")
@limiter.exempt
async def readyz():
    """Readiness: 503 unless SurrealDB and the Redis broker answer within READINESS_TIMEOUT.

    Provider (LLM/embedding) health is reported from a TTL cache and never gates readiness.
    """
    from app.readiness import provider_health, readiness

    checks = await readiness()
    ready = all(checks.values())
    providers = provider_health.peek()
    body = {
        "status": "ready" if ready else "not_ready",
        "checks": {name: "ok" if ok else "error" for name, ok in checks.items()},
        "providers": {name: "ok" if ok else "error" for name, ok in providers.items()} if providers else "unknown",
    }
    return JSONResponse(status_code=200 if ready else 503, content=body)


@app.get("/metrics", include_in_schema=False)
@limiter.exempt
async def prometheus_metrics(request: Request):
    """Prometheus scrape endpoint. Internal network (no proxy hop) or METRICS_TOKEN only."""
    if not metrics_access_allowed(
        request.client.host if request.client else None,
        request.headers,
        settings.METRICS_TOKEN,
        settings.METRICS_ALLOW_PRIVATE_NETWORKS,
    ):
        return JSONResponse(status_code=403, content={"detail": "Forbidden"})

    from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest

    from app.observability import refresh_celery_stats
    from app.readiness import provider_health, readiness, redis_client

    await readiness()
    provider_health.peek()
    try:
        await asyncio.wait_for(refresh_celery_stats(redis_client()), timeout=settings.READINESS_TIMEOUT)
    except asyncio.TimeoutError:
        pass
    return Response(content=generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


app.include_router(query.router)
app.include_router(courses.router)
app.include_router(chat.router)
app.include_router(ingestion.router)
app.include_router(flashcards.router)
app.include_router(quiz.router)
app.include_router(rewards.router)
app.include_router(paper.router)
app.include_router(images.router)
app.include_router(auth_routes.router)
app.include_router(analytics.router)
app.include_router(reader.router)
app.include_router(roadmap.router)
app.include_router(module_test.router)
app.include_router(revision.router)
app.include_router(users_routes.router)
app.include_router(admin_routes.router)
app.include_router(tasks_routes.router)
app.include_router(collab_routes.status_router)
app.include_router(collab_routes.router)

from app.courses import ensure_course_access  # noqa: E402
from app.validation import validate_course_code, validate_filename

_pdfs_dir = Path(settings.PDFS_DIR).resolve()
_pdfs_dir.mkdir(parents=True, exist_ok=True)


@app.get("/pdfs/{course_code}/{filename}")
async def serve_pdf(course_code: str, filename: str, request: Request):
    safe_course = validate_course_code(course_code)
    safe_file = validate_filename(filename)
    # Authenticated is not enough: the caller must own, teach or be enrolled in the course.
    await ensure_course_access(request.state.user, safe_course)
    target = (_pdfs_dir / safe_course / safe_file).resolve()
    if not target.is_relative_to(_pdfs_dir.resolve()) or not target.is_file():
        raise HTTPException(status_code=404, detail="PDF not found")
    return FileResponse(str(target), media_type="application/pdf")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
