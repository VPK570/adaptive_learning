"""Integration tests for versioned, atomic material re-ingestion (#114)."""

import asyncio
import os
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.db import get_db
from app.rag import STAGING_MARK, RAGPipeline, _commit_version, reap_stale_staging, staging_course_code
from tests.test_rag import _make_test_pdf

COURSE = "TEST_REINGEST_114"
TITLE = "Reingest Notes"

TEXT_V1 = (
    "This document covers data structures. Arrays store elements "
    "contiguously in memory. Linked lists use pointers between nodes."
)
TEXT_V2 = (
    "Revised notes on algorithms. Sorting orders elements by key. "
    "Binary search halves the search interval on each step."
)


@pytest_asyncio.fixture(autouse=True)
async def reset_surreal_singleton():
    from app.db import SurrealDBManager
    SurrealDBManager._instance = None
    yield
    await SurrealDBManager.reset()


async def _cleanup(db) -> None:
    for table in ("text_chunk", "image_chunk"):
        await db.query(f"DELETE {table} WHERE string::starts_with(course_code, $code)", {"code": COURSE})
    await db.query("DELETE document WHERE course_code = $code", {"code": COURSE})
    await db.query("DELETE course_topic WHERE course_code = $code", {"code": COURSE})


@pytest_asyncio.fixture
async def db():
    conn = await get_db()
    await _cleanup(conn)
    yield conn
    await _cleanup(conn)


def _write_pdf(directory, name: str, text: str) -> str:
    path = os.path.join(str(directory), name)
    with open(path, "wb") as f:
        f.write(_make_test_pdf(text))
    return path


async def _docs(db) -> list[dict]:
    return await db.query(
        "SELECT id, filename, content_hash, file_path FROM document WHERE course_code = $code",
        {"code": COURSE},
    ) or []


async def _chunks(db, table: str = "text_chunk") -> list[dict]:
    return await db.query(
        f"SELECT id, text, source_title FROM {table} WHERE course_code = $code", {"code": COURSE}
    ) or []


async def _staging_rows(db) -> int:
    total = 0
    for table in ("text_chunk", "image_chunk"):
        rows = await db.query(
            f"SELECT id FROM {table} WHERE string::contains(course_code, $mark) "
            "AND string::starts_with(course_code, $code)",
            {"mark": STAGING_MARK, "code": COURSE},
        ) or []
        total += len(rows)
    return total


@pytest.mark.asyncio
async def test_identical_reupload_is_idempotent(db, tmp_path):
    rag = RAGPipeline()
    path = _write_pdf(tmp_path, "v1.pdf", TEXT_V1)

    first = await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=path)
    assert first.get("status") != "already_ingested"
    chunks_before = await _chunks(db)
    assert chunks_before

    second = await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=path)
    assert second["status"] == "already_ingested"
    assert second["doc_id"] == first["doc_id"]

    assert len(await _docs(db)) == 1
    chunks_after = await _chunks(db)
    assert sorted(str(c["id"]) for c in chunks_after) == sorted(str(c["id"]) for c in chunks_before)
    assert await _staging_rows(db) == 0


@pytest.mark.asyncio
async def test_changed_reupload_replaces_previous_version(db, tmp_path):
    rag = RAGPipeline()
    v1 = _write_pdf(tmp_path, "v1.pdf", TEXT_V1)
    v2 = _write_pdf(tmp_path, "v2.pdf", TEXT_V2)

    await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v1)
    old_ids = {str(c["id"]) for c in await _chunks(db)}
    assert old_ids

    result = await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v2)
    assert result.get("status") != "already_ingested"

    docs = await _docs(db)
    assert len(docs) == 1
    from app.rag import calculate_file_hash
    assert docs[0]["content_hash"] == calculate_file_hash(v2)
    assert str(docs[0]["id"]) == result["doc_id"]

    chunks = await _chunks(db)
    assert chunks
    assert not old_ids & {str(c["id"]) for c in chunks}, "old chunks must be gone"
    assert all("Arrays" not in c["text"] for c in chunks)
    assert await _staging_rows(db) == 0
    assert COURSE in await rag.list_courses()
    assert not any(STAGING_MARK in c for c in await rag.list_courses())


def _inject_image(monkeypatch):
    """Make the extracted PDF carry one image so ingest_images runs."""
    from app import pdf_extractor

    real = pdf_extractor.extract_all_pages

    async def with_image(path):
        pages = await real(path)
        pages[0].images.append(SimpleNamespace(b64_str="A" * 400, mime_type="image/png"))
        return pages

    monkeypatch.setattr(pdf_extractor, "extract_all_pages", with_image)


@pytest.mark.asyncio
async def test_image_failure_keeps_old_version_and_retry_succeeds(db, tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from app.provider_router import router

    rag = RAGPipeline()
    v1 = _write_pdf(tmp_path, "v1.pdf", TEXT_V1)
    v2 = _write_pdf(tmp_path, "v2.pdf", TEXT_V2)

    await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v1)
    old_docs = await _docs(db)
    old_ids = {str(c["id"]) for c in await _chunks(db)}

    _inject_image(monkeypatch)
    monkeypatch.setattr(router, "embed_images", AsyncMock(side_effect=RuntimeError("image embed down")))
    with pytest.raises(RuntimeError, match="image embed down"):
        await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v2)

    assert await _docs(db) == old_docs
    assert {str(c["id"]) for c in await _chunks(db)} == old_ids
    assert await _chunks(db, "image_chunk") == []
    assert await _staging_rows(db) == 0

    # Retry once the provider recovers: the new version replaces the old one.
    monkeypatch.setattr(router, "embed_images", AsyncMock(
        side_effect=lambda items, **kw: {"embeddings": [[0.1] * int(os.environ["EMBEDDING_DIM"]) for _ in items],
                                         "skipped": 0},
    ))
    result = await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v2)
    assert result["image_chunks"] == 1
    docs = await _docs(db)
    assert len(docs) == 1 and docs[0]["file_path"] == v2
    assert not old_ids & {str(c["id"]) for c in await _chunks(db)}
    assert len(await _chunks(db, "image_chunk")) == 1
    assert await _staging_rows(db) == 0


@pytest.mark.asyncio
async def test_commit_failure_leaves_nothing_staged(db, tmp_path, monkeypatch):
    from app import rag as rag_module

    rag = RAGPipeline()
    v1 = _write_pdf(tmp_path, "v1.pdf", TEXT_V1)
    v2 = _write_pdf(tmp_path, "v2.pdf", TEXT_V2)
    await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v1)
    old_docs = await _docs(db)
    old_ids = {str(c["id"]) for c in await _chunks(db)}

    async def boom(*args, **kwargs):
        raise RuntimeError("commit failed")

    monkeypatch.setattr(rag_module, "_commit_version", boom)
    with pytest.raises(RuntimeError, match="commit failed"):
        await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v2)

    assert await _docs(db) == old_docs
    assert {str(c["id"]) for c in await _chunks(db)} == old_ids
    assert await _staging_rows(db) == 0


@pytest.mark.asyncio
async def test_failed_transaction_rolls_back(db, tmp_path):
    """A statement failing inside the transaction must leave the old version intact."""
    rag = RAGPipeline()
    v1 = _write_pdf(tmp_path, "v1.pdf", TEXT_V1)
    await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v1)
    old_docs = await _docs(db)
    old_ids = {str(c["id"]) for c in await _chunks(db)}

    # Another title in the same course owns the hash the new version will claim.
    await db.query("CREATE document CONTENT $d", {"d": {
        "course_code": COURSE, "filename": "Other Title", "content_hash": "collide", "doc_type": "material",
    }})
    stage = staging_course_code(COURSE)
    dim = int(os.environ["EMBEDDING_DIM"])
    await db.query("INSERT INTO text_chunk $c", {"c": [{
        "course_code": stage, "source_title": TITLE, "topic": "t", "page": 1,
        "text": "staged text", "embedding": [0.1] * dim, "content_type": "text",
    }]})

    with pytest.raises(RuntimeError, match="not committed"):
        await _commit_version(db, COURSE, stage, TITLE, {
            "course_code": COURSE, "filename": TITLE, "content_hash": "collide", "doc_type": "material",
            "file_path": "", "file_url": "", "file_size": 0,
        })

    docs = await _docs(db)
    assert [d for d in docs if d["filename"] == TITLE] == old_docs
    assert {str(c["id"]) for c in await _chunks(db)} == old_ids
    staged = await db.query("SELECT id FROM text_chunk WHERE course_code = $s", {"s": stage}) or []
    assert len(staged) == 1, "staged rows must not have been moved"


@pytest.mark.asyncio
async def test_concurrent_identical_ingests_leave_one_version(db, tmp_path):
    rag = RAGPipeline()
    path = _write_pdf(tmp_path, "v1.pdf", TEXT_V1)

    single = await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=path)
    expected_chunks = single["text_chunks"]
    await _cleanup(db)

    results = await asyncio.gather(
        rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=path),
        rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=path),
    )
    assert all("doc_id" in r for r in results)
    docs = await _docs(db)
    assert len(docs) == 1
    assert len(await _chunks(db)) == expected_chunks
    assert await _staging_rows(db) == 0


@pytest.mark.asyncio
async def test_superseded_file_removed_only_inside_storage(db, tmp_path, monkeypatch):
    from app.config import settings

    storage = tmp_path / "storage"
    outside = tmp_path / "outside"
    storage.mkdir()
    outside.mkdir()
    monkeypatch.setattr(settings, "STORAGE_DIR", str(storage))
    rag = RAGPipeline()

    # Inside STORAGE_DIR: the superseded file is deleted.
    v1 = _write_pdf(storage, "v1.pdf", TEXT_V1)
    v2 = _write_pdf(storage, "v2.pdf", TEXT_V2)
    await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v1)
    await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=v2)
    assert not os.path.exists(v1)
    assert os.path.exists(v2)

    # Outside STORAGE_DIR: never touched.
    o1 = _write_pdf(outside, "o1.pdf", TEXT_V1 + " Outside copy.")
    o2 = _write_pdf(outside, "o2.pdf", TEXT_V2 + " Outside copy.")
    await rag.ingest_pdf(course_code=COURSE, document_title="Outside Title", filepath=o1)
    await rag.ingest_pdf(course_code=COURSE, document_title="Outside Title", filepath=o2)
    assert os.path.exists(o1)
    assert os.path.exists(o2)


@pytest.mark.asyncio
async def test_identical_reupload_at_new_path_removes_old_file(db, tmp_path, monkeypatch):
    from app.config import settings

    storage = tmp_path / "storage"
    storage.mkdir()
    monkeypatch.setattr(settings, "STORAGE_DIR", str(storage))
    rag = RAGPipeline()

    first = _write_pdf(storage, "first.pdf", TEXT_V1)
    second = _write_pdf(storage, "second.pdf", TEXT_V1)
    await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=first)
    result = await rag.ingest_pdf(course_code=COURSE, document_title=TITLE, filepath=second)

    assert result["status"] == "already_ingested"
    assert not os.path.exists(first)
    assert os.path.exists(second)
    docs = await _docs(db)
    assert len(docs) == 1 and docs[0]["file_path"] == second


async def _stage_row(db, stage: str) -> None:
    dim = int(os.environ["EMBEDDING_DIM"])
    await db.query("INSERT INTO text_chunk $c", {"c": [{
        "course_code": stage, "source_title": TITLE, "topic": "t", "page": 1,
        "text": "orphaned staged text", "embedding": [0.1] * dim, "content_type": "text",
    }]})


async def _rows_for(db, stage: str) -> int:
    return len(await db.query("SELECT id FROM text_chunk WHERE course_code = $s", {"s": stage}) or [])


@pytest.mark.asyncio
async def test_reaper_drops_stale_orphaned_staging(db):
    """#135: a SIGKILLed ingest leaves staged rows; the reaper removes old, unowned ones."""
    import time

    await db.query("DELETE ingest_task WHERE course_code = $c", {"c": COURSE})
    stale = f"{COURSE}{STAGING_MARK}{int(time.time()) - 7 * 3600}-deadbeef"
    legacy = f"{COURSE}{STAGING_MARK}0123456789abcdef"  # pre-timestamp format
    fresh = staging_course_code(COURSE)
    for stage in (stale, legacy, fresh):
        await _stage_row(db, stage)

    reaped = await reap_stale_staging(db, max_age_s=6 * 3600)

    assert stale in reaped and legacy in reaped and fresh not in reaped
    assert await _rows_for(db, stale) == 0
    assert await _rows_for(db, legacy) == 0
    assert await _rows_for(db, fresh) == 1, "an in-progress stage must not be reaped"


@pytest.mark.asyncio
async def test_reaper_skips_course_with_running_task(db):
    import time

    from app import task_registry

    await db.query("DELETE ingest_task WHERE course_code = $c", {"c": COURSE})
    stale = f"{COURSE}{STAGING_MARK}{int(time.time()) - 7 * 3600}-cafef00d"
    await _stage_row(db, stale)
    await task_registry.record_task("reap-owner", owner_email="a@b.c", course_code=COURSE, kind="pdf")

    assert await reap_stale_staging(db, max_age_s=6 * 3600) == []
    assert await _rows_for(db, stale) == 1

    await task_registry.finish_task("reap-owner", "FAILURE", error="killed")
    assert await reap_stale_staging(db, max_age_s=6 * 3600) == [stale]
    assert await _rows_for(db, stale) == 0
    await db.query("DELETE ingest_task WHERE course_code = $c", {"c": COURSE})
