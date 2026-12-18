"""#140: a retried or redelivered curriculum ingest replaces rows instead of duplicating them."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.curriculum import CurriculumManager

COURSE = "CS140"
PAGES = [SimpleNamespace(page_num=i, text=f"Unit {i}: syllabus content") for i in range(1, 6)]


def _patches(pages=PAGES):
    return (
        patch("app.pdf_extractor.extract_all_pages", new=AsyncMock(return_value=pages)),
        patch("app.topics.extract_topics_from_syllabus", new=AsyncMock(return_value=[])),
        patch("app.topics.store_course_topics", new=AsyncMock()),
        patch("app.topics.embed_course_topics", new=AsyncMock()),
    )


async def _counts(db):
    chunks = await db.query("SELECT id FROM curriculum_chunk WHERE course_code = $c", {"c": COURSE}) or []
    docs = await db.query("SELECT id, content_hash FROM document WHERE course_code = $c", {"c": COURSE}) or []
    return len(chunks), docs


def _write(tmp_path, name, data: bytes) -> str:
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


@pytest.mark.asyncio
async def test_redelivered_run_past_dedup_check_does_not_duplicate(surreal_db, tmp_path):
    """Simulate a redelivery that passed the 'already ingested' check before the first run committed."""
    pdf = _write(tmp_path, "syl.pdf", b"%PDF-1.4 idempotent-140")
    original = surreal_db.query

    async def skip_dedup(sql, params=None):
        # Only the up-front dedup check; the post-commit confirmation filters on doc_type.
        if "content_hash = $hash" in sql and "doc_type" not in sql:
            return []
        return await original(sql, params)

    p = _patches()
    with p[0], p[1], p[2], p[3], patch.object(surreal_db, "query", side_effect=skip_dedup), \
         patch("app.curriculum.get_db", new=AsyncMock(return_value=surreal_db)):
        first = await CurriculumManager().ingest_curriculum(COURSE, "Syllabus", pdf)
        second = await CurriculumManager().ingest_curriculum(COURSE, "Syllabus", pdf)

    assert first["status"] == "success"
    assert second["status"] == "success", "re-running must not hit the unique index"
    n_chunks, docs = await _counts(surreal_db)
    assert n_chunks == len(PAGES)
    assert len(docs) == 1


@pytest.mark.asyncio
async def test_concurrent_double_run_leaves_one_version(surreal_db, tmp_path):
    pdf = _write(tmp_path, "syl.pdf", b"%PDF-1.4 concurrent-140")
    p = _patches()
    with p[0], p[1], p[2], p[3]:
        results = await asyncio.gather(
            CurriculumManager().ingest_curriculum(COURSE, "Syllabus", pdf),
            CurriculumManager().ingest_curriculum(COURSE, "Syllabus", pdf),
        )
    assert all(r["status"] in ("success", "already_ingested") for r in results)
    n_chunks, docs = await _counts(surreal_db)
    assert n_chunks == len(PAGES)
    assert len(docs) == 1


@pytest.mark.asyncio
async def test_new_version_of_same_title_replaces_old_rows(surreal_db, tmp_path):
    v1 = _write(tmp_path, "v1.pdf", b"%PDF-1.4 version-one-140")
    v2 = _write(tmp_path, "v2.pdf", b"%PDF-1.4 version-two-140")
    p = _patches()
    with p[0], p[1], p[2], p[3]:
        await CurriculumManager().ingest_curriculum(COURSE, "Syllabus", v1)
    p = _patches(PAGES[:2])
    with p[0], p[1], p[2], p[3]:
        await CurriculumManager().ingest_curriculum(COURSE, "Syllabus", v2)
    n_chunks, docs = await _counts(surreal_db)
    assert n_chunks == 2
    assert len(docs) == 1
