import logging
from collections.abc import Callable
from typing import Any

from surrealdb.errors import InternalError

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
    ) -> dict[str, Any]:
        """Ingest a syllabus PDF.

        ``progress_cb(stage, done, total, message=..., percent=...)`` reports stages
        with these overall weights: extracting 0-10%, embedding 10-70%,
        storing 70-75%, topics 75-95%, finalizing 95-100%.
        """
        def report(stage: str, done: int, total: int, message: str, lo: int, hi: int) -> None:
            if progress_cb:
                frac = done / total if total else 1.0
                progress_cb(stage, done, total, message=message, percent=lo + int((hi - lo) * frac))

        course_code = validate_course_code(course_code)
        db = await get_db()
        content_hash = calculate_file_hash(filepath)

        # Check if already ingested
        existing = await db.query(
            "SELECT id FROM document WHERE course_code = $course AND content_hash = $hash",
            {"course": course_code, "hash": content_hash}
        )
        if existing:
            return {"status": "already_ingested", "chunks_ingested": 0}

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

        if chunks_to_insert:
            embeddings: list[list[float]] = []
            n_docs = len(documents)
            report("embedding", 0, n_docs, f"Embedding syllabus 0/{n_docs} pages…", 10, 70)
            for start in range(0, n_docs, EMBED_BATCH):
                embeddings.extend(await client.embed_text_batch(documents[start:start + EMBED_BATCH]))
                done = min(start + EMBED_BATCH, n_docs)
                report("embedding", done, n_docs, f"Embedding syllabus {done}/{n_docs} pages…", 10, 70)
            for i, chunk in enumerate(chunks_to_insert):
                chunk["embedding"] = embeddings[i]

            report("storing", 0, 1, "Saving syllabus…", 70, 75)

            # Chunks and the document row are written in one transaction that first
            # drops any earlier version of this syllabus (same course + title). A
            # retried or redelivered task therefore replaces rows instead of adding
            # a second copy, and a re-run of an already-committed ingest cannot
            # collide with the unique (course_code, content_hash) index.
            from datetime import datetime
            scan = scan_chunks(chunks_to_insert)  # guardrail L6: flag instruction-like text
            store_sql = """
                BEGIN TRANSACTION;
                DELETE curriculum_chunk WHERE course_code = $course AND source_title = $file;
                DELETE document WHERE course_code = $course AND filename = $file AND doc_type = 'curriculum';
                INSERT INTO curriculum_chunk $chunks;
                CREATE document CONTENT {
                    course_code: $course, filename: $file, content_hash: $hash,
                    doc_type: 'curriculum', created_at: $time,
                    flagged: $flagged, flag_reasons: $reasons
                };
                COMMIT TRANSACTION;
            """
            store_params = {
                "chunks": chunks_to_insert,
                "course": course_code,
                "file": document_title,
                "hash": content_hash,
                "time": datetime.now().isoformat(),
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

            # Extract structured topics from syllabus text
            report("topics", 0, 1, "Extracting topics from the syllabus…", 75, 95)
            try:
                from app.topics import embed_course_topics, extract_topics_from_syllabus, store_course_topics
                full_syllabus = "\n\n".join(documents)
                topics = await extract_topics_from_syllabus(full_syllabus)
                await store_course_topics(course_code, topics)
                await embed_course_topics(course_code)
                # Back-fill topic tags on existing untagged chunks that mention the topic name
                for topic_item in topics:
                    name = topic_item.get("topic_name", "")
                    if name:
                        await db.query(
                            "UPDATE text_chunk SET topic = $name WHERE course_code = $code AND topic = '' AND text CONTAINS $name",
                            {"code": course_code, "name": name},
                        )
                        await db.query(
                            "UPDATE image_chunk SET topic = $name WHERE course_code = $code AND topic = '' AND text CONTAINS $name",
                            {"code": course_code, "name": name},
                        )
            except Exception as e:
                logger.warning("Topic extraction failed (non-fatal): %s", e)

        report("finalizing", 1, 1, "Finalizing…", 95, 100)
        return {"status": "success", "chunks_ingested": len(chunks_to_insert)}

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
