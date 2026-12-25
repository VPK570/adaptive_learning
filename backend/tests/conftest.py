"""Pytest configuration — hermetic setup (SurrealDB, mocked embeddings)."""

import asyncio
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
# TEST_SURREAL_DB lets parts of the suite run side by side, each in its own database
os.environ["SURREAL_DB"] = os.environ.get("TEST_SURREAL_DB") or "test_db"
# Tests must be hermetic: fixed embedding dim (no startup provider probe),
# in-memory rate-limit storage (no Redis), regardless of local .env
os.environ["EMBEDDING_DIM"] = "1536"
os.environ["RATE_LIMIT_STORAGE_URI"] = "memory://"
# Apply pending migrations on first connect instead of needing `python -m app.migrate`
os.environ["AUTO_MIGRATE"] = "true"
# CI has no .env, and PyJWT refuses to sign with an empty key
if not os.environ.get("JWT_SECRET"):
    os.environ["JWT_SECRET"] = "tests-only-secret-0123456789-0123456789"

import pytest
import pytest_asyncio

from app.db import SurrealDBManager

_CLEANUP_TABLES = ("enrollment", "course", "text_chunk", "image_chunk", "chat_message", "flashcard_set",
                   "quiz", "query_log", "knowledge_state", "topic_prerequisite",
                   "question_log", "document", "curriculum_chunk", "course_topic", "user", "chat_image",
                   "course_module", "course_outcome", "curriculum_draft", "curriculum_extract_cache",
                   "learning_event", "llm_call", "reward_event", "student_reward", "user_badge", "quiz_draft", "learner_profile",
                   "project", "project_member", "notification", "question_paper",
                   "unit", "exam", "unit_progress", "highlight", "study_time", "study_clock",
                   "unit_content", "unit_item", "unit_cards", "item_report", "unit_personal", "module_test", "test_script", "test_mark",
                   "revision_run", "revision_answer", "revision_notes")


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


@pytest.fixture(autouse=True)
def no_background_content(monkeypatch):
    """Publishing a unit queues a Celery task; tests have no broker and no worker."""
    from unittest.mock import AsyncMock

    queued = AsyncMock()
    monkeypatch.setattr("app.unit_content._enqueue", queued)
    return queued


@pytest.fixture(autouse=True)
def no_background_personal(monkeypatch):
    """The same for opening a unit."""
    from unittest.mock import AsyncMock

    queued = AsyncMock()
    monkeypatch.setattr("app.unit_personal._enqueue", queued)
    return queued


@pytest.fixture(autouse=True)
def no_background_test(monkeypatch):
    """And for making a module test."""
    from unittest.mock import AsyncMock

    queued = AsyncMock()
    monkeypatch.setattr("app.module_test._enqueue", queued)
    return queued


@pytest.fixture(autouse=True)
def no_background_marking(monkeypatch):
    """And for marking one, and for the sweep that a correction starts."""
    from unittest.mock import AsyncMock

    queued = AsyncMock()
    monkeypatch.setattr("app.marking._enqueue", queued)
    monkeypatch.setattr("app.module_test._enqueue_follow_up", AsyncMock())
    return queued


@pytest.fixture(autouse=True)
def no_background_notes(monkeypatch):
    """And for writing revision notes."""
    from unittest.mock import AsyncMock

    queued = AsyncMock()
    monkeypatch.setattr("app.revision_notes._enqueue", queued)
    return queued


@pytest.fixture(autouse=True)
def subject_profiles_in_tmp(monkeypatch, tmp_path_factory):
    """Profile vectors saved by one test (or by a dev server) must not reach the next."""
    folder = tmp_path_factory.mktemp("subject_profiles")
    monkeypatch.setattr("app.subject_gate._profile_file", lambda course_code: folder / f"{course_code}.json")


@pytest.fixture(autouse=True)
def reset_login_throttle():
    """Failed logins in one test must not lock accounts in the next."""
    from app.login_throttle import login_throttle
    login_throttle.reset()
    yield
    login_throttle.reset()


async def _clean(db, statement: str) -> None:
    """A failed cleanup leaks rows into this test, so only a missing table is ignored."""
    for attempt in range(8):
        try:
            await db.query(statement)
            return
        except Exception as e:
            message = str(e).lower()
            if "does not exist" in message:
                return
            # Work the last test left running in the database can still hold these rows.
            if "conflict" not in message or attempt == 7:
                raise
            await asyncio.sleep(0.05 * 2 ** attempt)


@pytest_asyncio.fixture(scope="function")
async def surreal_db():
    SurrealDBManager._instance = None
    db = await SurrealDBManager.get_db()
    for tbl in _CLEANUP_TABLES:
        await _clean(db, f"DELETE {tbl}")
    for tbl in ("knowledge_state", "course_topic", "question_log", "curriculum_chunk"):
        await _clean(db, f"REMOVE TABLE IF EXISTS {tbl}")
    # The REMOVE TABLEs above dropped part of the schema: forget the applied migrations
    # and re-run them (the baseline is idempotent) to rebuild it.
    from app.migrate import migrate
    await db.query("DELETE schema_migration")
    await migrate(db)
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
