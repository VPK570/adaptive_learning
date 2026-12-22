"""Uploads (#167): topic analysis is stored per material and served with the materials list,
and each uploaded file carries its own topic tag (by curriculum topic id)."""
import os
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio

import server  # noqa: F401  (import before any event loop exists; it installs the worker loop)
from app.db import get_db
from app.rag import RAGPipeline
from tests.test_rag import _make_test_pdf
from tests.test_topic_ids import COURSE, FACULTY, OTHER, USERS, _headers, _ids, _setup

MAT_COURSE = "TEST_ANALYSIS_167"
TEXT = (
    "This document covers data structures. Arrays store elements "
    "contiguously in memory. Linked lists use pointers between nodes."
)


@pytest_asyncio.fixture(autouse=True)
async def reset_surreal_singleton():
    from app.db import SurrealDBManager
    SurrealDBManager._instance = None
    yield
    await SurrealDBManager.reset()


async def _cleanup(db) -> None:
    for table in ("text_chunk", "image_chunk"):
        await db.query(f"DELETE {table} WHERE string::starts_with(course_code, $code)", {"code": MAT_COURSE})
    await db.query("DELETE document WHERE course_code = $code", {"code": MAT_COURSE})


@pytest_asyncio.fixture
async def db():
    conn = await get_db()
    await _cleanup(conn)
    yield conn
    await _cleanup(conn)


@pytest.mark.asyncio
async def test_analysis_and_tag_stored_and_listed(db, tmp_path):
    path = os.path.join(str(tmp_path), "notes.pdf")
    with open(path, "wb") as f:
        f.write(_make_test_pdf(TEXT))
    rag = RAGPipeline()
    result = await rag.ingest_pdf(course_code=MAT_COURSE, document_title="Week One", filepath=path,
                                  topic="Arrays", topic_id="course_topic:abc")
    assert result["topic_analysis"]["total_chunks"] > 0

    stats = await rag.get_course_stats(MAT_COURSE)
    [doc] = [d for d in stats["documents"] if d["name"] == "Week One"]
    assert doc["topic_analysis"] == result["topic_analysis"]
    assert doc["topic"] == "Arrays"
    assert doc["topic_id"] == "course_topic:abc"
    assert doc["created_at"]


@pytest.fixture
def api():
    from server import app

    with patch("server.get_user_cached", new=AsyncMock(side_effect=lambda email: USERS.get(email))):
        yield lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_each_file_keeps_its_own_topic(surreal_db, api, tmp_path):
    await _setup(surreal_db)
    ids, other = await _ids(COURSE), await _ids(OTHER)
    files = {"file": ("notes.pdf", b"%PDF-1.4 x", "application/pdf")}
    with patch("app.routers.ingestion.validate_pdf_bytes"), \
         patch("app.routers.ingestion.record_task", new=AsyncMock()), \
         patch("app.routers.ingestion.ingest_pdf_task") as task, \
         patch("app.routers.ingestion.settings.STORAGE_DIR", str(tmp_path)):
        async with api() as ac:
            sent = []
            for key in ((2, "Kinematics"), (1, "Units"), None):
                data = {"course_code": COURSE}
                if key:
                    data["topic_id"] = ids[key]
                r = await ac.post("/ingest", data=data, files=files, headers=_headers(FACULTY))
                assert r.status_code == 200, r.text
                kw = task.apply_async.call_args.kwargs["kwargs"]
                sent.append((kw["topic"], kw["topic_id"]))
            assert sent == [("Kinematics", ids[(2, "Kinematics")]), ("Units", ids[(1, "Units")]), ("", "")]

            # A topic id from another course is refused and nothing is queued.
            task.apply_async.reset_mock()
            r = await ac.post("/ingest", data={"course_code": COURSE, "topic_id": other[(1, "Units")]},
                              files=files, headers=_headers(FACULTY))
            assert r.status_code == 400
            task.apply_async.assert_not_called()
