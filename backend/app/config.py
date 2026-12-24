import logging
import os
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)
_BACKEND_DIR = Path(__file__).resolve().parent.parent


@lru_cache
def get_settings() -> "Settings":
    return Settings()


class Settings:
    ENV: str = os.getenv("ENV", "development").lower()
    # student/faculty/admin@test.com with the password from the README. Off unless asked for: a server
    # whose ENV was never set must not get a public admin account.
    CREATE_DEV_USERS: bool = os.getenv("CREATE_DEV_USERS", "false").lower() == "true"
    ALLOW_SELF_REGISTRATION: bool = os.getenv("ALLOW_SELF_REGISTRATION", "false").lower() == "true"
    # Collaboration features ported from VIT Collab Hub (projects, teams, notifications). Off by default.
    COLLAB_ENABLED: bool = os.getenv("COLLAB_ENABLED", "false").lower() == "true"
    PROJECT_MAX_MEMBERS: int = int(os.getenv("PROJECT_MAX_MEMBERS", "6"))

    STORAGE_DIR: str = os.getenv("STORAGE_DIR", str(_BACKEND_DIR / "storage"))
    # Permanent home of ingested PDFs (one sub-folder per course), served at /pdfs/{course}/{file}.
    PDFS_DIR: str = os.getenv("PDFS_DIR", str(Path(STORAGE_DIR) / "pdfs"))
    UPLOAD_DIR: str = os.getenv("UPLOAD_DIR", str(_BACKEND_DIR / "uploads"))
    # Staged ingest rows older than this, with no in-flight task for the course, are reaped.
    STAGING_REAP_AGE_S: float = float(os.getenv("STAGING_REAP_AGE_S", str(6 * 3600)))
    STAGING_OWNER_WINDOW_S: float = float(os.getenv("STAGING_OWNER_WINDOW_S", str(24 * 3600)))
    REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    RATE_LIMIT_STORAGE_URI: str = os.getenv("RATE_LIMIT_STORAGE_URI", "")

    CORS_ORIGINS: str = os.getenv("CORS_ORIGINS", "http://localhost:3000")
    SURREAL_URL: str = os.getenv("SURREAL_URL", "ws://localhost:8000/rpc")
    SURREAL_NS: str = os.getenv("SURREAL_NS", "adaptive_learning")
    SURREAL_DB: str = os.getenv("SURREAL_DB", "learning_platform")
    SURREAL_USER: str = os.getenv("SURREAL_USER", "root")
    SURREAL_PASS: str = os.getenv("SURREAL_PASS", "root")
    # Bounded set of SurrealDB websocket connections shared by the (single) API worker.
    SURREAL_POOL_SIZE: int = max(1, int(os.getenv("SURREAL_POOL_SIZE", "8")))
    SURREAL_POOL_ACQUIRE_TIMEOUT: float = float(os.getenv("SURREAL_POOL_ACQUIRE_TIMEOUT", "30"))

    # Observability (#123)
    LOG_FORMAT: str = os.getenv("LOG_FORMAT", "text").lower()  # "text" or "json"
    METRICS_TOKEN: str = os.getenv("METRICS_TOKEN", "")
    METRICS_ALLOW_PRIVATE_NETWORKS: bool = os.getenv("METRICS_ALLOW_PRIVATE_NETWORKS", "true").lower() == "true"
    READINESS_TIMEOUT: float = float(os.getenv("READINESS_TIMEOUT", "2"))
    PROVIDER_HEALTH_TTL: float = float(os.getenv("PROVIDER_HEALTH_TTL", "60"))
    BACKUP_STATUS_FILE: str = os.getenv("BACKUP_STATUS_FILE", "")
    BEAT_HEARTBEAT_FILE: str = os.getenv("BEAT_HEARTBEAT_FILE", "/tmp/celerybeat-heartbeat")

    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "gemini").lower()
    EMBEDDING_PROVIDER: str = os.getenv("EMBEDDING_PROVIDER", "openrouter").lower()

    SELF_HOSTED_BASE_URL: str = os.getenv("SELF_HOSTED_BASE_URL", "").rstrip("/")
    SELF_HOSTED_EMBED_URL: str = os.getenv("SELF_HOSTED_EMBED_URL", "").rstrip("/")
    SELF_HOSTED_API_KEY: str = os.getenv("SELF_HOSTED_API_KEY", "")
    SELF_HOSTED_CHAT_MODEL: str = os.getenv("SELF_HOSTED_CHAT_MODEL", "")
    SELF_HOSTED_VISION_MODEL: str = os.getenv("SELF_HOSTED_VISION_MODEL", "")
    SELF_HOSTED_EMBED_MODEL: str = os.getenv("SELF_HOSTED_EMBED_MODEL", "")
    SELF_HOSTED_MULTIMODAL_EMBED: bool = os.getenv("SELF_HOSTED_MULTIMODAL_EMBED", "true").lower() == "true"
    SELF_HOSTED_FALLBACK: bool = os.getenv("SELF_HOSTED_FALLBACK", "false").lower() == "true"
    EMBEDDING_DIM: int = int(os.getenv("EMBEDDING_DIM", "0"))
    # Dev/test convenience: apply pending schema migrations on first DB connect. In compose
    # the one-shot `migrate` service does this and services only verify the schema.
    AUTO_MIGRATE: bool = os.getenv("AUTO_MIGRATE", "false").lower() == "true"

    RERANK_ENABLED: bool = os.getenv("RERANK_ENABLED", "false").lower() == "true"
    RERANK_URL: str = os.getenv("RERANK_URL", "").rstrip("/")
    RERANK_MODEL: str = os.getenv("RERANK_MODEL", "qwen3-vl-reranker-8b")
    RERANK_CANDIDATES: int = int(os.getenv("RERANK_CANDIDATES", "20"))
    RERANK_TIMEOUT: float = float(os.getenv("RERANK_TIMEOUT", "30"))

    OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
    OPENROUTER_BASE_URL: str = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "openai/text-embedding-3-small")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite")
    TOPIC_EXTRACTION_MODEL: str = os.getenv("TOPIC_EXTRACTION_MODEL", "gemini-3.5-flash-lite")
    QUIZ_MODEL: str = os.getenv("QUIZ_MODEL", "gemini-3.5-flash-lite")

    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    GEMINI_VISION_MODEL: str = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
    GEMINI_BASE_URL: str = os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai")

    @property
    def GEMINI_API_KEYS(self) -> list[str]:
        return self._parse_csv("GEMINI_API_KEYS", self.GEMINI_API_KEY)

    @property
    def OPENROUTER_API_KEYS(self) -> list[str]:
        return self._parse_csv("OPENROUTER_API_KEYS", self.OPENROUTER_API_KEY)

    @property
    def SELF_HOSTED_API_KEYS(self) -> list[str]:
        return self._parse_csv("SELF_HOSTED_API_KEYS", self.SELF_HOSTED_API_KEY)

    @staticmethod
    def _parse_csv(env_name: str, fallback: str) -> list[str]:
        val = os.getenv(env_name, "")
        if val:
            return [k.strip() for k in val.split(",") if k.strip()]
        if fallback:
            return [fallback]
        return []

    RAG_TOP_K: int = int(os.getenv("RAG_TOP_K", "5"))
    CHUNK_SIZE: int = int(os.getenv("CHUNK_SIZE", "512"))
    CHUNK_OVERLAP_TOKENS: int = int(os.getenv("CHUNK_OVERLAP_TOKENS", "64"))
    IMAGE_MAX_BATCH_SIZE: int = int(os.getenv("IMAGE_MAX_BATCH_SIZE", "5"))
    IMAGE_MAX_PER_PDF: int = int(os.getenv("IMAGE_MAX_PER_PDF", "50"))
    RRF_K: int = int(os.getenv("RRF_K", "60"))
    HNSW_EF_SEARCH: int = int(os.getenv("HNSW_EF_SEARCH", "40"))
    MAX_HISTORY_TURNS: int = int(os.getenv("MAX_HISTORY_TURNS", "8"))
    JWT_SECRET: str = os.getenv("JWT_SECRET", "")
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256")
    JWT_EXPIRE_MINUTES: int = int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))
    # Login brute-force throttle (app/login_throttle.py): failed attempts per window.
    LOGIN_MAX_FAILURES: int = int(os.getenv("LOGIN_MAX_FAILURES", "8"))
    LOGIN_MAX_FAILURES_PER_IP: int = int(os.getenv("LOGIN_MAX_FAILURES_PER_IP", "200"))
    LOGIN_LOCKOUT_SECONDS: int = int(os.getenv("LOGIN_LOCKOUT_SECONDS", "900"))
    CHAT_IMAGE_URL_TTL_SECONDS: int = int(os.getenv("CHAT_IMAGE_URL_TTL_SECONDS", "600"))

    CURRICULUM_K: int = int(os.getenv("CURRICULUM_K", "3"))
    CURRICULUM_EF: int = int(os.getenv("CURRICULUM_EF", "40"))
    CURRICULUM_THRESHOLD: float = float(os.getenv("CURRICULUM_THRESHOLD", "0.6"))
    RAG_MIN_SIMILARITY: float = float(os.getenv("RAG_MIN_SIMILARITY", "0.4"))
    # L3 gatekeeper LLM call (on by default). When off, the gray zone follows the same policy
    # as a gatekeeper failure (SUBJECT_FALLBACK_FLOOR); L2, the planner gate and L5 still run.
    GATEKEEPER_ENABLED: bool = os.getenv("GATEKEEPER_ENABLED", "true").lower() == "true"
    BLOOM_VALIDATION_ENABLED: bool = os.getenv("BLOOM_VALIDATION_ENABLED", "false").lower() == "true"
    QUERY_ENHANCER_ENABLED: bool = os.getenv("QUERY_ENHANCER_ENABLED", "true").lower() == "true"
    QUERY_ENHANCER_NUM_QUERIES: int = int(os.getenv("QUERY_ENHANCER_NUM_QUERIES", "3"))

    MASTERY_THRESHOLD: float = float(os.getenv("MASTERY_THRESHOLD", "0.7"))
    RATE_LIMIT_DEFAULT: str = os.getenv("RATE_LIMIT_DEFAULT", "120/minute")

    # ── Chat pipeline / guardrails ──
    # Max tokens for a tutor answer (bounds GPU time per request on the self-hosted model).
    TUTOR_MAX_TOKENS: int = int(os.getenv("TUTOR_MAX_TOKENS", "900"))
    # Upper bounds (seconds) on the small LLM calls and query embeddings around an answer. The
    # provider layer retries slow calls, so without these a hanging provider holds a chat for minutes.
    # Past them the documented fallbacks apply: planner heuristics, "unverified", BM25-only search.
    PLANNER_TIMEOUT: float = float(os.getenv("PLANNER_TIMEOUT", "30"))
    VERIFIER_TIMEOUT: float = float(os.getenv("VERIFIER_TIMEOUT", "45"))
    QUERY_EMBED_TIMEOUT: float = float(os.getenv("QUERY_EMBED_TIMEOUT", "15"))
    # Context budget (characters) for retrieved material and history. The self-hosted model
    # runs with an 8k-token window; ~4 chars/token keeps prompt + answer inside it.
    CONTEXT_CHAR_BUDGET: int = int(os.getenv("CONTEXT_CHAR_BUDGET", "12000"))
    HISTORY_CHAR_BUDGET: int = int(os.getenv("HISTORY_CHAR_BUDGET", "3000"))
    # Grounding verification of every answer that used course material.
    VERIFIER_ENABLED: bool = os.getenv("VERIFIER_ENABLED", "true").lower() == "true"
    # Leakage score at/above which a problem-solving answer is redacted.
    LEAKAGE_THRESHOLD: float = float(os.getenv("LEAKAGE_THRESHOLD", "0.6"))
    # Concurrent generations allowed against the LLM backend from this process; extra
    # requests queue here instead of piling onto vLLM and blowing up everyone's latency.
    LLM_MAX_CONCURRENCY: int = int(os.getenv("LLM_MAX_CONCURRENCY", "24"))
    # Send a vLLM `priority` with every self-hosted call, so a full GPU serves chat before background
    # work (provider_router.CALL_PRIORITY). Needs vLLM's `--scheduling-policy priority`: without it
    # vLLM rejects any request whose priority isn't 0.
    LLM_PRIORITY_ENABLED: bool = os.getenv("LLM_PRIORITY_ENABLED", "false").lower() == "true"
    # Per-user chat WebSocket limits (in memory; the API is one worker). 0 disables a limit.
    # Over the connection limit the user's oldest socket is closed (4000 "replaced").
    WS_MAX_CONNECTIONS_PER_USER: int = int(os.getenv("WS_MAX_CONNECTIONS_PER_USER", "1"))
    WS_MAX_RUNNING_QUERIES_PER_USER: int = int(os.getenv("WS_MAX_RUNNING_QUERIES_PER_USER", "1"))
    WS_QUERIES_PER_MINUTE: int = int(os.getenv("WS_QUERIES_PER_MINUTE", "20"))

    # ── Scope guardrails (see app/subject_gate.py, app/gatekeeper.py, docs/ARCHITECTURE.md) ──
    # L2 subject gate: cosine similarity of the question to the course subject profile / chunks.
    # Calibrated on openai/text-embedding-3-small; re-run scripts/calibrate_subject_gate.py
    # after switching the embedding model, since score distributions differ between models.
    SUBJECT_PASS_THRESHOLD: float = float(os.getenv("SUBJECT_PASS_THRESHOLD", "0.50"))
    SUBJECT_FAR_THRESHOLD: float = float(os.getenv("SUBJECT_FAR_THRESHOLD", "0.22"))
    # Gray-zone questions when the gatekeeper is unavailable: answered (labeled as outside the
    # course materials) only at or above this score, refused below it.
    SUBJECT_FALLBACK_FLOOR: float = float(os.getenv("SUBJECT_FALLBACK_FLOOR", "0.27"))
    # L5: a generated answer scoring below this against the subject is replaced by the refusal.
    OUTPUT_SUBJECT_MIN: float = float(os.getenv("OUTPUT_SUBJECT_MIN", "0.20"))
    # Characters of an answer L5 embeds, taken evenly from its start to its end. A CPU embedding server
    # reads about 50 tokens a second, so there the default would take around 10 s per answer.
    OUTPUT_CHECK_CHARS: int = int(os.getenv("OUTPUT_CHECK_CHARS", "2500"))
    # Answers L5 embeds at the same time; the rest wait, so they don't slow down new questions. The
    # timeout includes that wait. The check runs beside the verifier, so allow it as long.
    OUTPUT_CHECK_CONCURRENCY: int = max(1, int(os.getenv("OUTPUT_CHECK_CONCURRENCY", "2")))
    OUTPUT_CHECK_TIMEOUT: float = float(os.getenv("OUTPUT_CHECK_TIMEOUT", "45"))
    # L3 gatekeeper: separate classify-only LLM call for the gray zone and for disagreements.
    GATEKEEPER_TIMEOUT: float = float(os.getenv("GATEKEEPER_TIMEOUT", "6"))
    GATEKEEPER_MAX_TOKENS: int = int(os.getenv("GATEKEEPER_MAX_TOKENS", "32"))


    def __init__(self):
        if self.ENV == "production" and (not self.JWT_SECRET or len(self.JWT_SECRET) < 32):
            raise RuntimeError("JWT_SECRET must be set to at least 32 characters in production")
        if self.ENV == "production":
            origins = [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]
            if "*" in origins:
                # Fail safe, not closed: an existing prod .env with '*' must not take the site down
                # on upgrade. Caddy serves the app and API from one origin, so dropping '*' only
                # stops cross-origin browser access; the explicit origins (if any) keep working.
                explicit = [o for o in origins if o != "*"]
                self.CORS_ORIGINS = ",".join(explicit)
                logger.error(
                    "CORS_ORIGINS contains '*' in production; ignoring it and allowing only %s. "
                    "Set CORS_ORIGINS to explicit origins in backend/.env.",
                    explicit or "same-origin requests",
                )
        if self.ENV == "production" and self.SURREAL_PASS == "root":
            logger.error("SURREAL_PASS is the default 'root' in production. Run scripts/secure_host.sh")
        if not self.JWT_SECRET:
            logger.warning("JWT_SECRET is not set — auth tokens cannot be verified. Set it in .env")
        if self.LLM_PROVIDER == "self_hosted" and not self.SELF_HOSTED_BASE_URL:
            logger.warning("LLM_PROVIDER=self_hosted but SELF_HOSTED_BASE_URL is not set")
        if self.EMBEDDING_PROVIDER == "self_hosted" and not (self.SELF_HOSTED_EMBED_URL or self.SELF_HOSTED_BASE_URL):
            logger.warning("EMBEDDING_PROVIDER=self_hosted but SELF_HOSTED_EMBED_URL / SELF_HOSTED_BASE_URL is not set")
        if self.RERANK_ENABLED and not self.RERANK_URL:
            logger.warning("RERANK_ENABLED=true but RERANK_URL is not set")
        if self.EMBEDDING_PROVIDER == "openrouter" and not self.OPENROUTER_API_KEY and not self.OPENROUTER_API_KEYS:
            logger.warning("No OpenRouter API key set — embeddings will fail. Set OPENROUTER_API_KEY or OPENROUTER_API_KEYS in .env")
        if self.LLM_PROVIDER == "gemini" and not self.GEMINI_API_KEY and not self.GEMINI_API_KEYS:
            logger.warning("No Gemini API key set — LLM calls will fail. Set GEMINI_API_KEY or GEMINI_API_KEYS in .env")


settings = get_settings()
