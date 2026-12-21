"""Pytest configuration — hermetic setup (SurrealDB, mocked embeddings)."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Load .env first (may set production values), then override to test namespace
# Must happen BEFORE any app. imports since Settings class reads os.getenv() at class body level
dotenv_path = Path(__file__).resolve().parent.parent / ".env"
if dotenv_path.exists():
    from dotenv import load_dotenv
    load_dotenv(dotenv_path)

os.environ["SURREAL_NS"] = "test_ns"
os.environ["SURREAL_DB"] = "test_db"
# Tests must be hermetic: fixed embedding dim (no startup provider probe),
# in-memory rate-limit storage (no Redis), regardless of local .env
os.environ["EMBEDDING_DIM"] = "1536"
os.environ["RATE_LIMIT_STORAGE_URI"] = "memory://"
# Apply pending migrations on first connect instead of needing `python -m app.migrate`
os.environ["AUTO_MIGRATE"] = "true"

import pytest
import pytest_asyncio

from app.db import SurrealDBManager

_CLEANUP_TABLES = ("enrollment", "course", "text_chunk", "image_chunk", "chat_message", "flashcard_set",
                   "quiz", "query_log", "knowledge_state", "topic_prerequisite",
                   "question_log", "document", "curriculum_chunk", "course_topic", "user", "chat_image",
                   "course_module", "course_outcome", "curriculum_draft", "curriculum_extract_cache",
                   "learning_event", "llm_call", "reward_event", "student_reward", "user_badge", "quiz_draft")


@pytest.fixture(autouse=True)
def stub_embeddings(monkeypatch):
    """Never hit external embedding providers from tests."""
    from unittest.mock import AsyncMock

    from app.provider_router import router

    dim = int(os.environ["EMBEDDING_DIM"])
    monkeypatch.setattr(router, "embed_text", AsyncMock(return_value=[0.1] * dim))
    monkeypatch.setattr(
        router,
        "embed_text_batch",
        AsyncMock(side_effect=lambda texts: [[0.1] * dim for _ in texts]),
    )


@pytest_asyncio.fixture(scope="function")
async def surreal_db():
    SurrealDBManager._instance = None
    db = await SurrealDBManager.get_db()
    for tbl in _CLEANUP_TABLES:
        try:
            await db.query(f"DELETE {tbl}")
        except Exception:
            pass
    for tbl in ("knowledge_state", "course_topic", "question_log", "curriculum_chunk"):
        try:
            await db.query(f"REMOVE TABLE {tbl}")
        except Exception:
            pass
    # The REMOVE TABLEs above dropped part of the schema: forget the applied migrations
    # and re-run them (the baseline is idempotent) to rebuild it.
    from app.migrate import migrate
    await db.query("DELETE schema_migration")
    await migrate(db)
    yield db
    await db.close()
    SurrealDBManager._instance = None
