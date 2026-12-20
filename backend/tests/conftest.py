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

import pytest
import pytest_asyncio

from app.db import SurrealDBManager

_CLEANUP_TABLES = ("enrollment", "course", "text_chunk", "image_chunk", "chat_message", "flashcard_set",
                   "quiz", "query_log", "knowledge_state", "topic_prerequisite",
                   "question_log", "document", "curriculum_chunk", "course_topic", "user",
                   "project", "project_member", "notification")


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
    from app.db import SurrealDBManager as dbm
    await dbm._init_schema(db)
    yield db
    await db.close()
    SurrealDBManager._instance = None


# --------------------------------------------------------------------------- collab fixtures

@pytest.fixture
def collab_enabled(monkeypatch):
    """Turn COLLAB_ENABLED on for one test."""
    from app.config import settings
    monkeypatch.setattr(settings, "COLLAB_ENABLED", True)


@pytest_asyncio.fixture
async def make_user(surreal_db):
    """Factory: `await make_user("s1@test.com", "student")` -> user dict as auth sees it."""
    from app.auth import _create_user, get_user_by_email, hash_password

    async def _make(email: str, role: str = "student", name: str | None = None) -> dict:
        await _create_user(email, hash_password("password123"), role, name=name)
        return await get_user_by_email(email)

    return _make


@pytest_asyncio.fixture
async def seed_project(make_user):
    """A student project owned by owner@test.com with one extra member, member@test.com."""
    from app.collab import add_member, create_project

    owner = await make_user("owner@test.com", "student", "Owner")
    member = await make_user("member@test.com", "student", "Member")
    row = await create_project(owner, "Seed Project", "seeded for tests", required_skills=["Python"])
    await add_member(row["project_id"], member["email"])
    return {"project": row, "owner": owner, "member": member}


def auth_headers(user: dict) -> dict:
    from app.auth import create_access_token
    return {"Authorization": f"Bearer {create_access_token({'sub': user['email'], 'role': user['role']})}"}
