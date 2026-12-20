import asyncio
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address

load_dotenv()

sys.path.insert(0, str(Path(__file__).parent))

from app.logging_middleware import configure_logging, new_request_id, request_id_var  # noqa: E402
from app.metrics import metrics  # noqa: E402

# Every log record carries request_id; LOG_FORMAT=json gives one JSON object per line.
configure_logging(os.getenv("LOG_FORMAT", "text").lower())

from app.auth import decode_token, get_user_cached  # noqa: E402
from app.config import settings  # noqa: E402
from app.curriculum import CurriculumManager  # noqa: E402
from app.knowledge_state import KnowledgeStateManager  # noqa: E402
from app.observability import HTTP_LATENCY, HTTP_REQUESTS, metrics_access_allowed  # noqa: E402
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
    paper,
    query,
    quiz,
    rewards,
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
    await llm_router.aclose()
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


limiter = Limiter(key_func=_rate_limit_key, default_limits=[settings.RATE_LIMIT_DEFAULT], storage_uri=_rate_limit_uri)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled exception: %s", exc)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.middleware("http")
async def limit_upload_size(request: Request, call_next):
    if request.method in ["POST", "PUT"]:
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                too_big = int(content_length) > MAX_FILE_SIZE
            except ValueError:
                return Response(content="Invalid Content-Length", status_code=400)
            if too_big:
                return Response(content="File size exceeds limit", status_code=413)
    return await call_next(request)


# Skip JWT auth for these. /metrics is not public: it does its own check
# (internal network without a proxy hop, or METRICS_TOKEN) in the handler.
PUBLIC_PREFIXES = ("/auth", "/health", "/healthz", "/readyz", "/metrics", "/docs", "/openapi.json", "/redoc")


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    # GET /chat-images/... carries no bearer token (it is an <img src>); the route itself
    # requires a valid, unexpired signed URL instead (app/chat_images.py, #116).
    if path.startswith(PUBLIC_PREFIXES) or request.method == "OPTIONS" or \
       (request.method == "GET" and path.startswith("/chat-images/")):
        return await call_next(request)

    auth = request.headers.get("Authorization")
    if not auth or not auth.startswith("Bearer "):
        return JSONResponse(status_code=401, content={"detail": "Not authenticated"})

    try:
        payload = decode_token(auth[len("Bearer "):])
        user = await get_user_cached(payload.get("sub", ""))
        if not user or not user.get("is_active", True):
            return JSONResponse(status_code=401, content={"detail": "Not authenticated"})
        request.state.user = user
    except Exception:
        return JSONResponse(status_code=401, content={"detail": "Not authenticated"})

    return await call_next(request)


_NO_ACCESS_LOG = ("/healthz", "/readyz", "/metrics")


def _route_label(request: Request) -> str:
    """Route template (e.g. /courses/{course_code}) so metric labels stay low-cardinality."""
    route = request.scope.get("route")
    return getattr(route, "path", None) or "unmatched"


def _observe(request: Request, status: int, duration_s: float) -> None:
    rid = request_id_var.get()
    metrics.record(request.method, request.url.path, status, duration_s * 1000, rid)
    route = _route_label(request)
    HTTP_REQUESTS.labels(method=request.method, route=route, status=str(status)).inc()
    HTTP_LATENCY.labels(method=request.method, route=route).observe(duration_s)
    if request.url.path not in _NO_ACCESS_LOG or status >= 400:
        logger.info(
            "%s %s %s %.1fms", request.method, request.url.path, status, duration_s * 1000,
            extra={"method": request.method, "path": request.url.path, "status": status,
                   "duration_ms": round(duration_s * 1000, 1)},
        )


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        _observe(request, 500, time.perf_counter() - start)
        raise
    _observe(request, response.status_code, time.perf_counter() - start)
    return response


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
