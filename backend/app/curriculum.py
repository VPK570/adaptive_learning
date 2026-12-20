import logging
import uuid
from collections.abc import Callable
from typing import Any

from surrealdb.errors import InternalError

from app.curriculum_extract import CurriculumExtractionError, validate_payload
from app.db import get_db
from app.provider_router import router as client
from app.rag import calculate_file_hash
from app.validation import validate_course_code

logger = logging.getLogger(__name__)

# Pages embedded per call, so progress advances during long syllabi.
EMBED_BATCH = 16

class CurriculumManager:
    async def ingest_curriculum(
        self,
        course_code: str,
        document_title: str,
        filepath: str,
        topic: str = "",
        progress_cb: Callable[..., None] | None = None,
        replace: bool = False,
    ) -> dict[str, Any]:
        """Ingest a syllabus PDF: store its chunks and a curriculum draft for review.

        A course holds one curriculum: the store transaction drops any earlier
        curriculum document, its chunks and any pending draft. Topics are *not*
        changed here; they go live only when faculty approve the draft
        (``approve_draft``). Extraction failures raise, so the task fails visibly.

        ``progress_cb(stage, done, total, message=..., percent=...)`` reports stages
        with these overall weights: extracting 0-10%, structuring 10-30%,
        embedding 30-85%, storing 85-95%, finalizing 95-100%.
        """
        def report(stage: str, done: int, total: int, message: str, lo: int, hi: int) -> None:
            if progress_cb:
                frac = done / total if total else 1.0
                progress_cb(stage, done, total, message=message, percent=lo + int((hi - lo) * frac))

        course_code = validate_course_code(course_code)
        db = await get_db()
        content_hash = calculate_file_hash(filepath)

        # A retried/redelivered upload that already committed is done. An explicit
        # replace (PUT /curriculum) of the same file re-runs, which is idempotent.
        if not replace:
            existing = await db.query(
                "SELECT id FROM document WHERE course_code = $course AND content_hash = $hash",
                {"course": course_code, "hash": content_hash},
            )
            if existing:
                return {"status": "already_ingested", "chunks_ingested": 0}

        from app.curriculum_extract import build_draft, syllabus_text
        from app.ingest_scan import clean_extracted_text, scan_chunks
        from app.pdf_extractor import extract_all_pages
        report("extracting", 0, 1, "Extracting syllabus pages…", 0, 10)
        pages_content = await extract_all_pages(filepath)
        for page in pages_content:
            page.text = clean_extracted_text(page.text)  # guardrail L6

        chunks_to_insert = []
        documents = []
        for page in pages_content:
            if page.text.strip():
                documents.append(page.text)
                chunks_to_insert.append({
                    "course_code": course_code,
                    "source_title": document_title,
                    "page": page.page_num,
                    "text": page.text,
                    "topic": topic,
                    "content_type": "curriculum_text"
                })
        if not chunks_to_insert:
            raise CurriculumExtractionError("Syllabus PDF has no extractable text")

        report("structuring", 0, 1, "Extracting modules, topics and outcomes…", 10, 30)
        draft = await build_draft(await syllabus_text(filepath, documents))

        embeddings: list[list[float]] = []
        n_docs = len(documents)
        report("embedding", 0, n_docs, f"Embedding syllabus 0/{n_docs} pages…", 30, 85)
        for start in range(0, n_docs, EMBED_BATCH):
            embeddings.extend(await client.embed_text_batch(documents[start:start + EMBED_BATCH]))
            done = min(start + EMBED_BATCH, n_docs)
            report("embedding", done, n_docs, f"Embedding syllabus {done}/{n_docs} pages…", 30, 85)
        for i, chunk in enumerate(chunks_to_insert):
            chunk["embedding"] = embeddings[i]

        report("storing", 0, 1, "Saving syllabus…", 85, 95)

        # One transaction replaces the course's curriculum document, chunks and
        # pending draft. A retried or redelivered task therefore replaces rows
        # instead of adding a second copy, and a re-run of an already-committed
        # ingest cannot collide with the unique (course_code, content_hash) index.
        from datetime import datetime
        draft_id = uuid.uuid4().hex
        scan = scan_chunks(chunks_to_insert)  # guardrail L6: flag instruction-like text
        store_sql = """
            BEGIN TRANSACTION;
            DELETE curriculum_chunk WHERE course_code = $course;
            DELETE document WHERE course_code = $course AND doc_type = 'curriculum';
            DELETE curriculum_draft WHERE course_code = $course AND status = 'pending';
            INSERT INTO curriculum_chunk $chunks;
            CREATE document CONTENT {
                course_code: $course, filename: $file, content_hash: $hash,
                doc_type: 'curriculum', created_at: $time,
                flagged: $flagged, flag_reasons: $reasons
            };
            CREATE curriculum_draft CONTENT {
                draft_id: $draft_id, course_code: $course, doc_title: $file, content_hash: $hash,
                status: 'pending', method: $method, payload: $payload, created_at: $time
            };
            COMMIT TRANSACTION;
        """
        store_params = {
            "chunks": chunks_to_insert,
            "course": course_code,
            "file": document_title,
            "hash": content_hash,
            "time": datetime.now().isoformat(),
            "draft_id": draft_id,
            "method": draft["method"],
            "payload": draft,
            "flagged": scan.flagged,
            "reasons": scan.reasons,
        }
        try:
            await self._store(db, store_sql, store_params)
        except Exception:
            # A concurrent run of the same upload committed first.
            if await self._committed(db, course_code, content_hash):
                return {"status": "already_ingested", "chunks_ingested": 0}
            raise
        # The SDK may report a failed transaction without raising, so confirm it.
        if not await self._committed(db, course_code, content_hash):
            raise RuntimeError(f"Curriculum {course_code}/{document_title} was not committed")

        report("finalizing", 1, 1, "Draft ready for review", 95, 100)
        return {
            "status": "success",
            "chunks_ingested": len(chunks_to_insert),
            "draft_id": draft_id,
            "method": draft["method"],
            "modules": len(draft["modules"]),
            "topics": sum(len(m["topics"]) for m in draft["modules"]),
            "outcomes": len(draft["outcomes"]),
        }

    @staticmethod
    async def _store(db, store_sql: str, store_params: dict[str, Any]) -> None:
        try:
            await db.query(store_sql, store_params)
        except InternalError as e:
            # If the error is about missing fields, we alter the table to add the missing field
            if "Found field" in str(e) and "but no such field exists" in str(e):
                import re
                match = re.search(r"Found field '([^']+)'", str(e))
                if not match:
                    raise
                missing_field = match.group(1)
                await db.query(f"DEFINE FIELD {missing_field} ON TABLE curriculum_chunk TYPE option<string>;")
                # Retry the write (idempotent: it replaces any earlier version)
                await db.query(store_sql, store_params)
            else:
                raise

    @staticmethod
    async def _committed(db, course_code: str, content_hash: str) -> bool:
        rows = await db.query(
            "SELECT id FROM document WHERE course_code = $course AND content_hash = $hash AND doc_type = 'curriculum'",
            {"course": course_code, "hash": content_hash},
        ) or []
        return bool(rows)

    # ── Drafts ──────────────────────────────────────────────────────────────

    async def get_draft(self, course_code: str, draft_id: str | None = None) -> dict[str, Any] | None:
        """The pending draft for a course (optionally a specific one)."""
        course_code = validate_course_code(course_code)
        db = await get_db()
        sql = ("SELECT * FROM curriculum_draft WHERE course_code = $code AND status = 'pending'"
               + (" AND draft_id = $id" if draft_id else "") + " ORDER BY created_at DESC LIMIT 1")
        rows = await db.query(sql, {"code": course_code, "id": draft_id}) or []
        if not rows:
            return None
        r = rows[0]
        return {k: r.get(k) for k in ("draft_id", "course_code", "doc_title", "status", "method", "created_at", "payload")}

    async def find_draft(self, draft_id: str) -> dict[str, Any] | None:
        db = await get_db()
        rows = await db.query(
            "SELECT draft_id, course_code, status FROM curriculum_draft WHERE draft_id = $id LIMIT 1", {"id": draft_id}
        ) or []
        return rows[0] if rows else None

    async def save_draft(self, course_code: str, draft_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Store faculty edits to a pending draft (validated, not yet live)."""
        payload, issues = validate_payload(payload)
        db = await get_db()
        await db.query(
            "UPDATE curriculum_draft SET payload = $p, edited = true "
            "WHERE course_code = $code AND draft_id = $id AND status = 'pending'",
            {"p": payload, "code": course_code, "id": draft_id},
        )
        return {"payload": payload, "issues": issues}

    async def approve_draft(
        self, course_code: str, draft_id: str, payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Make a pending draft (with optional faculty edits) the live curriculum."""
        from app.courses import invalidate_course_context
        from app.topics import embed_course_topics, store_curriculum

        draft = await self.get_draft(course_code, draft_id)
        if not draft:
            raise LookupError("No pending draft with that id for this course")
        payload, issues = validate_payload(payload if payload is not None else draft["payload"])
        await store_curriculum(course_code, payload)
        await embed_course_topics(course_code)

        db = await get_db()
        # Back-fill topic tags on existing untagged chunks that mention the topic name
        for m in payload["modules"]:
            for t in m["topics"]:
                for table in ("text_chunk", "image_chunk"):
                    await db.query(
                        f"UPDATE {table} SET topic = $name WHERE course_code = $code AND topic = '' AND text CONTAINS $name",
                        {"code": course_code, "name": t["topic_name"]},
                    )
        await db.query(
            """BEGIN TRANSACTION;
            DELETE curriculum_draft WHERE course_code = $code AND status = 'approved';
            UPDATE curriculum_draft SET status = 'approved', payload = $p, approved_at = time::now()
                WHERE course_code = $code AND draft_id = $id;
            COMMIT TRANSACTION;""",
            {"code": course_code, "id": draft_id, "p": payload},
        )
        invalidate_course_context(course_code)
        return {
            "status": "approved",
            "modules": len(payload["modules"]),
            "topics": sum(len(m["topics"]) for m in payload["modules"]),
            "outcomes": len(payload["outcomes"]),
            "issues": issues,
        }

    async def reject_draft(self, course_code: str, draft_id: str) -> bool:
        """Discard a pending draft. The live curriculum is untouched."""
        db = await get_db()
        if not await self.get_draft(course_code, draft_id):
            return False
        await db.query(
            "DELETE curriculum_draft WHERE course_code = $code AND draft_id = $id AND status = 'pending'",
            {"code": course_code, "id": draft_id},
        )
        return True

    async def has_curriculum(self, course_code: str) -> bool:
        db = await get_db()
        rows = await db.query(
            "SELECT id FROM document WHERE course_code = $code AND doc_type = 'curriculum' LIMIT 1",
            {"code": course_code},
        ) or []
        if rows:
            return True
        rows = await db.query("SELECT id FROM curriculum_chunk WHERE course_code = $code LIMIT 1",
                              {"code": course_code}) or []
        return bool(rows)

    async def list_curriculum(self, course_code: str) -> list[str]:
        course_code = validate_course_code(course_code)
        db = await get_db()
        res = await db.query("SELECT source_title FROM curriculum_chunk WHERE course_code = $code GROUP BY source_title", {"code": course_code})
        if res:
            return sorted([r["source_title"] for r in res])
        return []

    async def get_curriculum_topics(self, course_code: str) -> list[str]:
        course_code = validate_course_code(course_code)
        db = await get_db()
        res = await db.query("SELECT text FROM curriculum_chunk WHERE course_code = $code", {"code": course_code})

        topics = set()
        if res:
            for row in res:
                doc = row["text"]
                lines = [line.strip() for line in doc.split('\n') if 3 < len(line.strip()) < 50]
                for line in lines:
                    topics.add(line)
        return sorted(list(topics))

    async def check_topic_in_curriculum(self, course_code: str, query: str) -> bool:
        from app.config import settings
        course_code = validate_course_code(course_code)
        query_embedding = await client.embed_text(query)
        db = await get_db()

        # 1. Search Curriculum
        curr_query = f"""
            SELECT vector::similarity::cosine(embedding, $query_vec) AS similarity 
            FROM curriculum_chunk 
            WHERE course_code = $course 
            AND embedding <|{settings.CURRICULUM_K}, {settings.CURRICULUM_EF}|> $query_vec
        """
        res = await db.query(curr_query, {"query_vec": query_embedding, "course": course_code})

        if res:
            similarities = [r["similarity"] for r in res]
            if max(similarities) > settings.CURRICULUM_THRESHOLD:
                return True

        # 2. Fallback: Search Course Notes
        notes_query = f"""
            SELECT vector::similarity::cosine(embedding, $query_vec) AS similarity 
            FROM text_chunk 
            WHERE course_code = $course 
            AND embedding <|{settings.CURRICULUM_K}, {settings.CURRICULUM_EF}|> $query_vec
        """
        res_notes = await db.query(notes_query, {"query_vec": query_embedding, "course": course_code})
        if res_notes:
            similarities = [r["similarity"] for r in res_notes]
            if max(similarities) > settings.CURRICULUM_THRESHOLD:
                return True

        return False
