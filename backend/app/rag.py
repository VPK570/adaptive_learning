import asyncio
import hashlib
import logging
import time
import uuid
from typing import Any

from app.chunker import chunk_text, clean_text
from app.config import settings
from app.courses import TransactionError, run_transaction
from app.db import get_db
from app.provider_router import ProviderTransientError
from app.provider_router import router as client
from app.subject_gate import content_words

logger = logging.getLogger(__name__)


def rerank_order(docs: list[dict[str, Any]], results: list[dict[str, Any]], k: int) -> list[dict[str, Any]]:
    scores: dict[int, float] = {}
    for result in results:
        if not isinstance(result, dict) or "index" not in result:
            continue
        try:
            scores[int(result["index"])] = float(result.get("relevance_score", 0.0))
        except (TypeError, ValueError):
            continue
    ranked = sorted(enumerate(docs), key=lambda pair: scores.get(pair[0], -1.0), reverse=True)
    return [doc for _, doc in ranked[:k]]


def rrf_fuse(rankings: list[list[dict[str, Any]]], rrf_k: int = 60) -> list[dict[str, Any]]:
    scores: dict[str, float] = {}
    docs: dict[str, dict[str, Any]] = {}
    for ranking in rankings:
        for rank, doc in enumerate(ranking):
            doc_id = str(doc.get("id") or doc.get("chunk_id") or "")
            if not doc_id:
                continue
            docs.setdefault(doc_id, doc)
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (rrf_k + rank + 1)
    return [docs[doc_id] for doc_id in sorted(scores, key=scores.get, reverse=True)]


def _mentions_most(text: str, words: list[str]) -> bool:
    """At least half of the words occur in the text (compared by their first letters, so that
    inflected forms count)."""
    low = text.lower()
    return 2 * sum(w[:5] in low for w in words) >= len(words)


def diversify_by_source(docs: list[dict[str, Any]], k: int, max_per_source: int = 2) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    overflow: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for doc in docs:
        source = doc.get("source_title") or ""
        if counts.get(source, 0) < max_per_source:
            selected.append(doc)
            counts[source] = counts.get(source, 0) + 1
        else:
            overflow.append(doc)
    for doc in overflow:
        if len(selected) >= k:
            break
        selected.append(doc)
    return selected[:k]


def calculate_file_hash(filepath: str) -> str:
    sha256_hash = hashlib.sha256()
    with open(filepath, "rb") as f:
        for byte_block in iter(lambda: f.read(4096), b""):
            sha256_hash.update(byte_block)
    return sha256_hash.hexdigest()


def _valid_image_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [i for i in items if isinstance(i.get("image_b64"), str) and len(i["image_b64"]) >= 100]


STAGING_MARK = "~staging~"


def staging_course_code(course_code: str) -> str:
    # The creation time is part of the code so the reaper can tell stale stages apart.
    return f"{course_code}{STAGING_MARK}{int(time.time())}-{uuid.uuid4().hex}"


def _parse_staging_code(stage_code: str) -> tuple[str, float]:
    """Return (course_code, created_at) for a staging code; legacy codes report 0."""
    course_code, _, suffix = stage_code.partition(STAGING_MARK)
    stamp, sep, _ = suffix.partition("-")
    try:
        return course_code, float(stamp) if sep else 0.0
    except ValueError:
        return course_code, 0.0


async def reap_stale_staging(
    db=None, *, max_age_s: float | None = None, owner_window_s: float | None = None,
) -> list[str]:
    """Drop staged chunks a dead worker left behind.

    A SIGKILL mid-ingest skips the ``_drop_staging`` cleanup, leaving rows under a
    ``~staging~`` course code that nothing will ever commit. A stage is reaped when
    it is older than ``max_age_s`` and its course has no in-flight ingest task
    (a non-terminal ``ingest_task`` row younger than ``owner_window_s``) that
    could still be writing to it. Returns the reaped staging codes.
    """
    from app.task_registry import TERMINAL_STATES

    db = db or await get_db()
    max_age_s = settings.STAGING_REAP_AGE_S if max_age_s is None else max_age_s
    owner_window_s = settings.STAGING_OWNER_WINDOW_S if owner_window_s is None else owner_window_s
    now = time.time()

    codes: set[str] = set()
    for table in ("text_chunk", "image_chunk"):
        rows = await db.query(
            f"SELECT course_code FROM {table} WHERE string::contains(course_code, $mark) GROUP BY course_code",
            {"mark": STAGING_MARK},
        ) or []
        codes.update(r["course_code"] for r in rows if r.get("course_code"))

    reaped = []
    for code in sorted(codes):
        course_code, created_at = _parse_staging_code(code)
        if now - created_at < max_age_s:
            continue
        in_flight = await db.query(
            "SELECT id FROM ingest_task WHERE course_code = $code AND status NOT IN $terminal"
            " AND created_at > $since LIMIT 1",
            {"code": course_code, "terminal": sorted(TERMINAL_STATES), "since": now - owner_window_s},
        ) or []
        if in_flight:
            continue
        await _drop_staging(db, code)
        reaped.append(code)
    if reaped:
        logger.warning("Reaped %d stale staging version(s): %s", len(reaped), ", ".join(reaped))
    return reaped


async def _drop_staging(db, stage_code: str) -> None:
    for table in ("text_chunk", "image_chunk"):
        try:
            await db.query(f"DELETE {table} WHERE course_code = $stage", {"stage": stage_code})
        except Exception:
            logger.exception("Could not drop staged %s rows for %s", table, stage_code)


async def _commit_version(db, course_code: str, stage_code: str, title: str, doc: dict[str, Any]) -> str | None:
    """Make a staged document version live in one transaction.

    The previous version of the same course + title (chunks and document row) is
    removed and the staged chunks are moved under the real course code together,
    so readers see either the old version or the new one, never a mix. Files of
    superseded versions are deleted afterwards if nothing references them.
    """
    params = {"code": course_code, "stage": stage_code, "title": title}
    old_docs = await db.query(
        "SELECT file_path FROM document WHERE course_code = $code AND filename = $title AND doc_type = 'material'",
        params,
    ) or []
    commit_error: TransactionError | None = None
    try:
        # run_transaction raises when the script rolled back and retries write conflicts.
        await run_transaction(db, """
        BEGIN TRANSACTION;
        DELETE text_chunk WHERE course_code = $code AND source_title = $title;
        DELETE image_chunk WHERE course_code = $code AND source_title = $title;
        DELETE document WHERE course_code = $code AND filename = $title AND doc_type = 'material';
        UPDATE text_chunk SET course_code = $code WHERE course_code = $stage;
        UPDATE image_chunk SET course_code = $code WHERE course_code = $stage;
        CREATE document CONTENT $doc;
        COMMIT TRANSACTION;
        """, {**params, "doc": doc})
    except TransactionError as e:
        commit_error = e
    rows = await db.query(
        "SELECT id FROM document WHERE course_code = $code AND content_hash = $hash AND filename = $title",
        {"code": course_code, "hash": doc["content_hash"], "title": title},
    ) or []
    if not rows:
        raise RuntimeError(
            f"Document version for {course_code}/{title} was not committed: {commit_error}") from commit_error
    # A concurrent ingest of the same bytes can win the unique (course, hash) index: our
    # transaction then rolled back and the row found above is the winner's. Our staged
    # chunks were never moved, so drop them (after a real commit this matches nothing).
    await _drop_staging(db, stage_code)
    if commit_error is not None:
        return str(rows[0]["id"])
    for old in old_docs:
        old_path = old.get("file_path")
        if old_path and old_path != doc.get("file_path"):
            await _remove_unreferenced_file(db, old_path)
    return str(rows[0]["id"])


async def _remove_unreferenced_file(db, file_path: str) -> None:
    from pathlib import Path

    still_used = await db.query("SELECT id FROM document WHERE file_path = $fp LIMIT 1", {"fp": file_path}) or []
    if still_used:
        return
    path = Path(file_path).resolve()
    if path.is_relative_to(Path(settings.STORAGE_DIR).resolve()) and path.is_file():
        path.unlink(missing_ok=True)


class RAGPipeline:
    def __init__(self):
        self.top_k = settings.RAG_TOP_K
        self.chunk_size = settings.CHUNK_SIZE
        self.overlap = settings.CHUNK_OVERLAP_TOKENS
        self.image_max_batch = getattr(settings, "IMAGE_MAX_BATCH_SIZE", 5)
        self.image_max_per_pdf = getattr(settings, "IMAGE_MAX_PER_PDF", 50)
        self.rrf_k = settings.RRF_K
        self.ef_search = settings.HNSW_EF_SEARCH

    async def ingest(
        self,
        course_code: str,
        document_title: str,
        text: str,
        topic: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from app.ingest_scan import clean_extracted_text
        cleaned = clean_text(clean_extracted_text(text))
        raw_chunks = chunk_text(cleaned, self.chunk_size, self.overlap)

        if not raw_chunks:
            return {"chunks_ingested": 0, "error": "No content to chunk"}

        valid_chunks = [(ct, s, e) for ct, s, e in raw_chunks if ct.strip()]

        if not valid_chunks:
            return {"chunks_ingested": 0, "error": "No non-empty chunks to embed"}

        chunk_texts = [ct for ct, _, _ in valid_chunks]
        embeddings = await client.embed_text_batch(chunk_texts)
        db = await get_db()

        import re

        from app.chunker import extract_page_for_chunk

        chunks_to_insert = []
        for (text_chunk, start, end), emb in zip(valid_chunks, embeddings):
            page_num = extract_page_for_chunk(text_chunk, cleaned, start)

            # Clean markers from the chunk text before storing
            text_chunk_clean = re.sub(r"\[Page \d+\]", "", text_chunk).strip()
            if not text_chunk_clean:
                continue

            chunk_data = {
                "course_code": course_code,
                "source_title": document_title,
                "topic": topic,
                "page": page_num,
                "text": text_chunk_clean,
                "embedding": emb,
                "content_type": "text",
                **(metadata or {}),
            }
            chunks_to_insert.append(chunk_data)

        if chunks_to_insert:
            await db.query("INSERT INTO text_chunk $chunks", {"chunks": chunks_to_insert})

        return {
            "chunks_ingested": len(chunks_to_insert),
            "course_code": course_code,
            "document_title": document_title,
        }

    async def ingest_images(
        self,
        course_code: str,
        document_title: str,
        image_items: list[dict[str, Any]],
        topic: str = "",
        metadata: dict[str, Any] | None = None,
        progress_cb: Any = None,
    ) -> dict[str, Any]:
        if not image_items:
            return {"chunks_ingested": 0, "skipped": 0}

        valid_items = _valid_image_items(image_items)

        if not valid_items:
            return {"chunks_ingested": 0, "skipped": len(image_items)}

        if len(valid_items) > self.image_max_per_pdf:
            valid_items = valid_items[:self.image_max_per_pdf]

        result = await client.embed_images(
            valid_items,
            max_batch_size=self.image_max_batch,
            on_progress=progress_cb,
        )
        embeddings = result["embeddings"]
        skipped = len(image_items) - len(valid_items) + result["skipped"]

        db = await get_db()
        chunks_to_insert = []
        if len(embeddings) != len(valid_items):
            # Contract violation: a shortened list cannot be aligned to its images safely.
            raise ValueError(
                f"embed_images returned {len(embeddings)} embeddings for {len(valid_items)} images"
            )
        for item, embedding in zip(valid_items, embeddings):
            if embedding is None:
                continue  # this image's batch failed; already counted in result["skipped"]
            text_desc = item.get("text", f"Image from {document_title}")
            chunk_data = {
                "course_code": course_code,
                "source_title": document_title,
                "topic": topic,
                "page": item.get("page", 1),
                "text": text_desc,
                "embedding": embedding,
                "content_type": "image",
                "mime_type": item.get("mime_type", "image/png"),
                "image_size_kb": len(item["image_b64"]) // 1024,
                **(metadata or {}),
            }
            chunks_to_insert.append(chunk_data)

        if chunks_to_insert:
            await db.query("INSERT INTO image_chunk $chunks", {"chunks": chunks_to_insert})

        return {
            "chunks_ingested": len(chunks_to_insert),
            "skipped": skipped,
            "course_code": course_code,
            "document_title": document_title,
        }

    async def ingest_pdf(
        self,
        course_code: str,
        document_title: str,
        filepath: str,
        topic: str = "",
        metadata: dict[str, Any] | None = None,
        file_size: int = 0,
        topic_id: str = "",
        file_url: str = "",
        progress_cb: Any = None,
    ) -> dict[str, Any]:
        db = await get_db()
        content_hash = calculate_file_hash(filepath)

        # Check if already ingested
        existing = await db.query(
            "SELECT id, file_path FROM document WHERE course_code = $course AND content_hash = $hash",
            {"course": course_code, "hash": content_hash}
        )
        if existing:
            existing_id = existing[0]["id"]
            old_path = existing[0].get("file_path")
            await db.query(
                "UPDATE $id SET file_path = $fp, file_url = $fu, file_size = $fs",
                {"id": existing_id, "fp": filepath, "fu": file_url, "fs": file_size}
            )
            # The row now points at the new copy; drop the old file if nothing else uses it.
            if old_path and old_path != filepath:
                await _remove_unreferenced_file(db, old_path)
            return {
                "text_chunks": 0, "image_chunks": 0, "total_chunks": 0,
                "course_code": course_code, "document_title": document_title,
                "status": "already_ingested", "doc_id": str(existing_id),
            }

        from app.chunker import chunk_by_topic_regions
        from app.ingest_scan import clean_extracted_text
        from app.pdf_extractor import detect_sections, extract_all_pages
        from app.topics import (
            classify_sections_embedding,
            classify_sections_fallback,
            classify_sections_llm,
            resolve_topic_boundaries,
        )

        pages_content = await extract_all_pages(filepath)
        # Guardrail L6: strip zero-width / control characters before anything else sees the text.
        for page in pages_content:
            page.text = clean_extracted_text(page.text)

        # Collect image items separately (unchanged path)
        all_image_items = []
        for page in pages_content:
            for img in page.images:
                all_image_items.append({
                    "image_b64": img.b64_str, "mime_type": img.mime_type,
                    "page": page.page_num,
                    "text": f"Diagram from {document_title}, Page {page.page_num}",
                })

        # ── Late chunking pipeline: detect sections → classify → chunk within topics ──
        sections = detect_sections(pages_content) if pages_content else []

        if progress_cb:
            progress_cb("classifying", 0, 1, message="Classifying sections into topics…")

        classifications = None
        if sections:
            try:
                classifications = await classify_sections_llm(sections, course_code)
            except Exception:
                logger.warning("classify_sections_llm failed", exc_info=True)
            if classifications is None:
                try:
                    classifications = await classify_sections_embedding(sections, course_code)
                except Exception:
                    logger.warning("classify_sections_embedding failed", exc_info=True)
            if classifications is None:
                try:
                    classifications = await classify_sections_fallback(sections, course_code)
                except Exception:
                    logger.warning("classify_sections_fallback failed", exc_info=True)

        if classifications:
            topic_regions = resolve_topic_boundaries(sections, classifications)
        elif sections:
            topic_regions = [{
                "topic": "uncategorized", "heading": document_title,
                "page_start": sections[0].page_start,
                "page_end": sections[-1].page_end,
                "text": "\n\n".join(s.text for s in sections),
            }]
        else:
            topic_regions = []

        all_chunks = chunk_by_topic_regions(topic_regions, self.chunk_size, self.overlap)

        n_text = sum(1 for c in all_chunks if c.text.strip())
        n_images = min(len(_valid_image_items(all_image_items)), self.image_max_per_pdf)
        total_units = n_text + 20 * n_images

        def _emit(stage: str, done: int, message: str, **extra) -> None:
            if progress_cb:
                progress_cb(stage, done, total_units, message=message, **extra)

        # New chunks are written under a private staging course code, so retrieval
        # (which always filters on course_code) never sees a half-ingested version.
        # _commit_version swaps them in and drops the previous version atomically.
        stage_code = staging_course_code(course_code)
        try:
            return await self._ingest_staged(
                db, course_code, stage_code, document_title, filepath, topic, metadata,
                file_size, file_url, content_hash, all_chunks, all_image_items, _emit,
                n_text, total_units, topic_id=topic_id,
            )
        except Exception:
            await _drop_staging(db, stage_code)
            # A concurrent ingest of the same bytes won the unique (course, hash) index.
            existing = await db.query(
                "SELECT id FROM document WHERE course_code = $course AND content_hash = $hash",
                {"course": course_code, "hash": content_hash},
            )
            if existing:
                return {
                    "text_chunks": 0, "image_chunks": 0, "total_chunks": 0,
                    "course_code": course_code, "document_title": document_title,
                    "status": "already_ingested", "doc_id": str(existing[0]["id"]),
                }
            raise

    async def _ingest_staged(
        self, db, course_code, stage_code, document_title, filepath, topic, metadata,
        file_size, file_url, content_hash, all_chunks, all_image_items, _emit, n_text, total_units,
        topic_id: str = "",
    ) -> dict[str, Any]:
        from app.topics import extract_extra_topics_llm, get_course_topics

        text_done = 0

        # Embed and store text chunks (grouped by topic for batch embedding)
        text_chunks_ingested = 0
        chunks_to_insert = []
        embed_error: Exception | None = None
        if all_chunks:
            topic_groups = {}
            for chunk in all_chunks:
                topic_groups.setdefault(chunk.topic, []).append(chunk)

            for topic_name, chunk_group in topic_groups.items():
                valid_chunks = [c for c in chunk_group if c.text.strip()]
                texts = [c.text for c in valid_chunks]
                if not texts:
                    continue
                try:
                    embeddings = await client.embed_text_batch(texts)
                except ProviderTransientError:
                    raise  # provider down: fail (the task may retry) and keep the live version
                except Exception:
                    logger.warning("embed_text_batch failed — per-chunk fallback", exc_info=True)
                    embeddings = []
                    for t in texts:
                        try:
                            embeddings.append(await client.embed_text(t))
                        except ProviderTransientError:
                            raise
                        except Exception as e:
                            embed_error = e
                            embeddings.append(None)

                text_done += len(texts)
                _emit("text", text_done, f"Embedding text {text_done}/{n_text} chunks…")

                for chunk, emb in zip(valid_chunks, embeddings):
                    if emb is None:
                        continue
                    chunks_to_insert.append({
                        "course_code": stage_code,
                        "source_title": document_title,
                        "topic": chunk.topic,
                        "page": chunk.page,
                        "section_heading": chunk.section_heading,
                        "text": chunk.text,
                        "embedding": emb,
                        "content_type": "text",
                    })

            if embed_error is not None:
                logger.warning("%s/%s: %d of %d text chunks could not be embedded and were skipped",
                               course_code, document_title, n_text - len(chunks_to_insert), n_text)
                if not chunks_to_insert:
                    # Committing now would replace the live version with an empty document, and its
                    # content hash would make every re-upload "already ingested".
                    raise RuntimeError(f"No text of {document_title} could be embedded") from embed_error
            if chunks_to_insert:
                await db.query("INSERT INTO text_chunk $chunks", {"chunks": chunks_to_insert})
                text_chunks_ingested = len(chunks_to_insert)

        # Images (unchanged)
        def _image_progress(done_images: int, images_total: int) -> None:
            _emit("images", text_done + 20 * done_images, f"Embedding images {done_images}/{images_total}…",
                  images_done=done_images, images_total=images_total)

        image_result = {"chunks_ingested": 0, "skipped": 0}
        if all_image_items:
            image_result = await self.ingest_images(
                stage_code, document_title, all_image_items, topic, metadata,
                progress_cb=_image_progress,
            )

        _emit("finalizing", total_units, "Finalizing…")

        # ── Coverage calculation ──
        total_chunks = len(chunks_to_insert)
        course_topics = await get_course_topics(course_code)

        topic_data = {}
        for chunk in chunks_to_insert:
            t = chunk["topic"]
            topic_data.setdefault(t, {"count": 0, "pages": set()})
            topic_data[t]["count"] += 1
            topic_data[t]["pages"].add(chunk["page"])

        topics_coverage = []
        for t in course_topics:
            name = t["topic_name"]
            data = topic_data.get(name, {"count": 0, "pages": set()})
            pct = (data["count"] / total_chunks * 100) if total_chunks > 0 else 0
            pages = sorted(data["pages"])
            topics_coverage.append({
                "topic_name": name, "chunk_count": data["count"],
                "coverage_pct": round(pct, 1),
                "page_min": pages[0] if pages else None,
                "page_max": pages[-1] if pages else None,
                "depth": "mention" if pct < 15 else "moderate" if pct < 40 else "comprehensive",
            })

        # Module-level coverage (gap-based grouping by order_index)
        modules = []
        current_module = {"topics": []}
        last_idx = None
        for t in sorted(course_topics, key=lambda x: x.get("order_index", 0)):
            idx = t.get("order_index", 0)
            if last_idx is not None and idx - last_idx > 2:
                modules.append(current_module)
                current_module = {"topics": []}
            current_module["topics"].append(t["topic_name"])
            last_idx = idx
        if current_module["topics"]:
            modules.append(current_module)

        module_coverage = []
        for i, m in enumerate(modules, 1):
            covered = sum(1 for t in m["topics"] if topic_data.get(t, {}).get("count", 0) > 0)
            module_coverage.append({
                "module": f"Module {i}", "topics_total": len(m["topics"]),
                "topics_covered": covered,
                "coverage_pct": round(covered / len(m["topics"]) * 100, 1) if m["topics"] else 0,
            })

        # Extra topics from uncategorized chunks
        uncategorized_chunks = [
            {"text": c.text, "page_start": c.page, "page_end": c.page}
            for c in all_chunks if c.topic == "uncategorized"
        ] if all_chunks else []
        extra_topics = []
        if uncategorized_chunks:
            try:
                extra_topics = await extract_extra_topics_llm(uncategorized_chunks[:10], course_code)
            except Exception:
                logger.warning("extract_extra_topics_llm failed", exc_info=True)

        topic_analysis = {
            "topics": topics_coverage,
            "module_coverage": module_coverage,
            "extra_topics": extra_topics,
            "total_chunks": total_chunks,
            "uncategorized_chunks": len(uncategorized_chunks),
        }

        # Guardrail L6: flag instruction-like text (warn faculty, still ingest).
        from app.ingest_scan import scan_chunks
        scan = scan_chunks([{"text": c["text"], "page": c["page"]} for c in chunks_to_insert])
        if scan.flagged:
            logger.warning("INGEST_FLAGGED course=%s doc=%s reasons=%s", course_code, document_title, scan.reasons[:3])

        from datetime import datetime
        doc_id = await _commit_version(db, course_code, stage_code, document_title, {
            "course_code": course_code, "filename": document_title,
            "content_hash": content_hash, "doc_type": "material",
            "created_at": datetime.now().isoformat(),
            "file_path": filepath, "file_url": file_url,
            "file_size": file_size, "topic_analysis": topic_analysis,
            # The faculty's tag for this file ('' = auto-detected), shown with the analysis.
            "topic": topic or "", "topic_id": topic_id or "",
            "flagged": scan.flagged, "flag_reasons": scan.reasons,
        })

        return {
            "text_chunks": text_chunks_ingested,
            "image_chunks": image_result["chunks_ingested"],
            # Not searchable because embedding them failed (or, for images, too small / over the cap).
            "skipped_text_chunks": n_text - text_chunks_ingested,
            "skipped_images": image_result["skipped"],
            "total_chunks": text_chunks_ingested + image_result["chunks_ingested"],
            "course_code": course_code, "document_title": document_title,
            "topic_analysis": topic_analysis, "doc_id": doc_id,
            "flagged": scan.flagged, "flag_reasons": scan.reasons,
        }

    async def retrieve(
        self,
        query: str,
        course_code: str,
        top_k: int | None = None,
        topic: str | None = None,
        content_type: str | None = None,
        source_titles: list[str] | None = None,
        topics: list[str] | None = None,
        query_embedding: list[float] | None = None,
        keyword_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Hybrid search in one course. ``keyword_only`` skips embedding the query (the caller
        already knows the embedding server is down)."""
        if not query.strip():
            return []
        k = top_k or self.top_k
        fetch_k = max(k, settings.RERANK_CANDIDATES) if settings.RERANK_ENABLED else k
        db = await get_db()
        if query_embedding is None and not keyword_only:
            try:
                query_embedding = await asyncio.wait_for(client.embed_text(query), settings.QUERY_EMBED_TIMEOUT)
            except Exception as e:
                # Embedding server down/overloaded: degrade to keyword (BM25) search
                # rather than failing the student's question.
                logger.warning("Query embedding failed (%s: %s); falling back to BM25-only retrieval",
                               e.__class__.__name__, e)
                query_embedding = None

        # 1. Hybrid Search (Text + Images). Vectors stay in the database (OMIT embedding): nothing
        # reads them here, and they are ~95% of a row.
        vector_sql = bm25_sql = curr_sql = image_sql = None
        vector_params: dict[str, Any] = {"query_vec": query_embedding, "course": course_code}
        bm25_params: dict[str, Any] = {"course": course_code, "qtext": query}
        curr_params: dict[str, Any] = {"query_vec": query_embedding, "course": course_code}
        image_params: dict[str, Any] = {"query_vec": query_embedding, "course": course_code}

        if content_type in (None, "text"):
            vector_sql = f"""
                SELECT *, vector::similarity::cosine(embedding, $query_vec) AS similarity OMIT embedding
                FROM text_chunk
                WHERE course_code = $course
                AND embedding <|{fetch_k}, {self.ef_search}|> $query_vec
            """
            bm25_sql = """
                SELECT *, search::score(1) AS bm25_score OMIT embedding
                FROM text_chunk
                WHERE course_code = $course AND text @1@ $qtext
            """
            if topic:
                vector_sql += " AND topic = $topic"
                vector_params["topic"] = topic
                bm25_sql += " AND topic = $topic"
                bm25_params["topic"] = topic
            if source_titles:
                vector_sql += " AND source_title IN $sources"
                vector_params["sources"] = source_titles
                bm25_sql += " AND source_title IN $sources"
                bm25_params["sources"] = source_titles
            if topics:
                vector_sql += " AND topic IN $topics_list"
                vector_params["topics_list"] = topics
                bm25_sql += " AND topic IN $topics_list"
                bm25_params["topics_list"] = topics
            bm25_sql += f" ORDER BY bm25_score DESC LIMIT {fetch_k}"

        if content_type is None:
            curr_sql = f"""
                SELECT *, vector::similarity::cosine(embedding, $query_vec) AS similarity OMIT embedding
                FROM curriculum_chunk
                WHERE course_code = $course
                AND embedding <|{fetch_k}, {self.ef_search}|> $query_vec
            """
            if topic:
                curr_sql += " AND topic = $topic"
                curr_params["topic"] = topic
            if source_titles:
                curr_sql += " AND source_title IN $sources"
                curr_params["sources"] = source_titles
            if topics:
                curr_sql += " AND topic IN $topics_list"
                curr_params["topics_list"] = topics

        if content_type in (None, "image"):
            image_sql = f"""
                SELECT *, vector::similarity::cosine(embedding, $query_vec) AS similarity OMIT embedding
                FROM image_chunk
                WHERE course_code = $course
                AND embedding <|{fetch_k}, {self.ef_search}|> $query_vec
            """
            if topic:
                image_sql += " AND topic = $topic"
                image_params["topic"] = topic
            if source_titles:
                image_sql += " AND source_title IN $sources"
                image_params["sources"] = source_titles
            if topics:
                image_sql += " AND topic IN $topics_list"
                image_params["topics_list"] = topics

        if query_embedding is None:
            vector_sql = curr_sql = image_sql = None

        async def run(sql: str | None, params: dict[str, Any]) -> list[dict[str, Any]]:
            if sql is None:
                return []
            rows = await db.query(sql, params)
            return rows if isinstance(rows, list) else []

        vector_hits, bm25_hits, curr_hits, image_hits = await asyncio.gather(
            run(vector_sql, vector_params),
            run(bm25_sql, bm25_params),
            run(curr_sql, curr_params),
            run(image_sql, image_params),
        )
        if query_embedding is None and bm25_sql and not bm25_hits:
            # `@1@` needs every word of the question in one chunk, which a full sentence almost
            # never has. With vectors that is fine (BM25 only adds exact hits); without them, look
            # for the question's content words and keep the chunks that have most of them.
            words = list(dict.fromkeys(content_words(query)))
            if words:
                hits = await run(bm25_sql.replace("@1@", "@1,OR@"), {**bm25_params, "qtext": " ".join(words)})
                bm25_hits = [h for h in hits if isinstance(h, dict) and _mentions_most(h.get("text") or "", words)]
        # Defence in depth (guardrail L4): every query above is already filtered by course, but
        # a chunk from another course must never reach the prompt even if a query is edited.
        vector_hits, bm25_hits, curr_hits, image_hits = (
            [h for h in hits if isinstance(h, dict) and h.get("course_code") == course_code]
            for hits in (vector_hits, bm25_hits, curr_hits, image_hits)
        )

        vector_hits = [h for h in vector_hits if h.get("similarity", 0) >= settings.RAG_MIN_SIMILARITY]
        for hit in vector_hits:
            hit["distance"] = 1.0 - hit.get("similarity", 0.0)

        curr_hits = [h for h in curr_hits if h.get("similarity", 0) >= settings.RAG_MIN_SIMILARITY]
        for hit in curr_hits:
            hit["distance"] = 1.0 - hit.get("similarity", 0.0)
            hit["source_type"] = "curriculum"

        image_hits = [h for h in image_hits if h.get("similarity", 0) >= settings.RAG_MIN_SIMILARITY]
        for hit in image_hits:
            hit["distance"] = 1.0 - hit.get("similarity", 0.0)
            hit["has_image"] = True

        # 2. Reciprocal Rank Fusion (RRF)
        rankings = []
        if content_type in (None, "text"):
            rankings += [vector_hits, bm25_hits]
        if content_type is None:
            rankings.append(curr_hits)
        if content_type in (None, "image"):
            rankings.append(image_hits)

        text_results = rrf_fuse(rankings, self.rrf_k)[:fetch_k]
        for doc in text_results:
            doc["chunk_id"] = str(doc["id"])

        if settings.RERANK_ENABLED and len(text_results) > 1:
            try:
                documents = [(doc.get("text") or "")[:6000] for doc in text_results]
                results = await client.rerank(query, documents, top_n=fetch_k)
                if results:
                    text_results = rerank_order(text_results, results, fetch_k)
            except Exception as e:
                logger.warning("Rerank failed (%s) — keeping RRF order", e)

        return diversify_by_source(text_results, k)

    async def retrieve_many(
        self,
        queries: list[str],
        course_code: str,
        top_k: int | None = None,
        topic: str | None = None,
        content_type: str | None = None,
        source_titles: list[str] | None = None,
        topics: list[str] | None = None,
        precomputed: dict[str, list[float]] | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve for several queries concurrently, fused by rank (RRF) and deduped by chunk id:
        callers keep only the first N, so every query's best hits must come before any one query's
        weaker ones.

        ``precomputed`` maps query text -> embedding already computed upstream (the subject
        gate embeds the student's question), so it is not embedded twice."""
        queries = [q for q in dict.fromkeys(queries) if q.strip()]
        if not queries:
            return []
        known = precomputed or {}
        missing = [q for q in queries if q not in known]
        # One batched embedding request instead of one per query: on the self-hosted
        # embed server this is the difference between N queued requests and one.
        fresh: dict[str, list[float] | None] = {}
        embedder_down = False
        if len(missing) > 1:
            try:
                fresh = dict(zip(missing, await asyncio.wait_for(client.embed_text_batch(list(missing)),
                                                                 settings.QUERY_EMBED_TIMEOUT)))
            except (ProviderTransientError, asyncio.TimeoutError) as e:
                # Already retried: asking again per query would only keep the student waiting.
                logger.warning("Query embedding unavailable (%s: %s); using keyword search", e.__class__.__name__, e)
                embedder_down = True
            except Exception as e:
                logger.warning("Batch query embedding failed (%s); embedding individually", e)
        vectors = [known.get(q) or fresh.get(q) for q in queries]
        batches = await asyncio.gather(*(
            self.retrieve(
                query=q,
                course_code=course_code,
                top_k=top_k,
                topic=topic,
                content_type=content_type,
                source_titles=source_titles,
                topics=topics,
                query_embedding=vec,
                keyword_only=embedder_down,
            )
            for q, vec in zip(queries, vectors)
        ))
        return rrf_fuse(list(batches), self.rrf_k)

    async def get_course_stats(self, course_code: str) -> dict[str, Any]:
        db = await get_db()

        text_count_res = await db.query("SELECT count() FROM text_chunk WHERE course_code = $code GROUP ALL", {"code": course_code})
        img_count_res = await db.query("SELECT count() FROM image_chunk WHERE course_code = $code GROUP ALL", {"code": course_code})

        text_chunks = text_count_res[0]["count"] if isinstance(text_count_res, list) and len(text_count_res) > 0 else 0
        image_chunks = img_count_res[0]["count"] if isinstance(img_count_res, list) and len(img_count_res) > 0 else 0

        topics_res = await db.query("SELECT topic, count() as count FROM (SELECT topic FROM text_chunk WHERE course_code = $code) GROUP BY topic", {"code": course_code})

        docs_text = await db.query("SELECT source_title FROM text_chunk WHERE course_code = $code GROUP BY source_title", {"code": course_code})
        docs_img = await db.query("SELECT source_title FROM image_chunk WHERE course_code = $code GROUP BY source_title", {"code": course_code})
        docs_curr = await db.query("SELECT source_title FROM curriculum_chunk WHERE course_code = $code GROUP BY source_title", {"code": course_code})

        all_doc_names = set()
        if isinstance(docs_text, list):
            for r in docs_text:
                all_doc_names.add(r["source_title"])
        if isinstance(docs_img, list):
            for r in docs_img:
                all_doc_names.add(r["source_title"])

        curr_doc_names = set()
        if isinstance(docs_curr, list):
            for r in docs_curr:
                curr_doc_names.add(r["source_title"])

        doc_rows = await db.query(
            "SELECT filename, file_url, file_size, doc_type, topic_analysis, topic, topic_id, created_at, "
            "flagged, flag_reasons FROM document WHERE course_code = $code ORDER BY created_at",
            {"code": course_code},
        ) or []
        documents = [{
            "name": r["filename"],
            "file_url": r.get("file_url"),
            "file_size": r.get("file_size"),
            "doc_type": r.get("doc_type"),
            "topic_analysis": r.get("topic_analysis"),
            "topic": r.get("topic") or "",
            "topic_id": r.get("topic_id") or "",
            "created_at": str(r["created_at"]) if r.get("created_at") else None,
            "flagged": bool(r.get("flagged")),
            "flag_reasons": r.get("flag_reasons") or [],
        } for r in doc_rows if r.get("filename")]
        if not documents:
            documents = [{"name": name} for name in sorted(all_doc_names)]

        return {
            "course_code": course_code,
            "total_chunks": text_chunks + image_chunks,
            "text_chunks": text_chunks,
            "image_chunks": image_chunks,
            "topics": [{"topic": r["topic"], "chunks": r["count"]} for r in (topics_res if isinstance(topics_res, list) else []) if r.get("topic")],
            "documents": documents,
            "curriculum_docs": [
                {"name": name, "flagged": any(d["name"] == name and d["flagged"] for d in documents)}
                for name in sorted(curr_doc_names)
            ],
        }

    async def get_batch_stats(self, course_codes: list[str]) -> dict[str, dict[str, Any]]:
        if not course_codes:
            return {}
        db = await get_db()
        # One query per table, however many courses the dashboard lists.
        counts: dict[str, dict[str, int]] = {}
        for table in ("text_chunk", "image_chunk", "document", "enrollment", "query_log"):
            rows = await db.query(
                f"SELECT course_code, count() AS total FROM {table} WHERE course_code IN $codes GROUP BY course_code",
                {"codes": course_codes},
            ) or []
            counts[table] = {r["course_code"]: r["total"] for r in rows}
        result = {}
        for cc in course_codes:
            chunks = counts["text_chunk"].get(cc, 0) + counts["image_chunk"].get(cc, 0)
            result[cc] = {"total_chunks": chunks, "chunk_count": chunks,
                          "doc_count": counts["document"].get(cc, 0),
                          "student_count": counts["enrollment"].get(cc, 0),
                          "total_queries": counts["query_log"].get(cc, 0)}
        return result

    async def delete_course(self, course_code: str) -> int:
        db = await get_db()
        res1 = await db.query("DELETE text_chunk WHERE course_code = $code", {"code": course_code})
        res2 = await db.query("DELETE image_chunk WHERE course_code = $code", {"code": course_code})
        return len(res1 if res1 else []) + len(res2 if res2 else [])

    async def count_chunks(self, course_code: str) -> int:
        stats = await self.get_course_stats(course_code)
        return stats["total_chunks"]

    async def list_courses(self) -> list[str]:
        db = await get_db()
        res_text = await db.query("SELECT course_code FROM text_chunk GROUP BY course_code")
        res_img = await db.query("SELECT course_code FROM image_chunk GROUP BY course_code")

        all_courses = set()
        if isinstance(res_text, list):
            for r in res_text:
                all_courses.add(r["course_code"])
        if isinstance(res_img, list):
            for r in res_img:
                all_courses.add(r["course_code"])

        return sorted(c for c in all_courses if STAGING_MARK not in c)
