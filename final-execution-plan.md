# Execution Plan — Adaptive Learning Platform Fixes

Based on your design decisions, here is the exact plan for executing all the fixes. You asked me to just provide the plan without implementing it.

---

### Fix 1: Flashcard Mastery Integration
**File:** `backend/app/routers/flashcards.py`
**Plan:** In `record_flashcard_study`, after updating the DB (around line 178), add code to update the global knowledge state for each card using the student's recall ratio to derive correct vs. incorrect signals.
```python
    from app.knowledge_state import KnowledgeStateManager
    ks = KnowledgeStateManager()
    cards = current.get("cards", [])
    course_code = current.get("course_code", "")
    topic = current.get("topic", "")

    for i, card in enumerate(cards):
        is_correct = i < body.known_count
        bloom = card.get("bloom_level", 1)
        await ks.update_state(user["email"], course_code, topic, bloom, is_correct)
```

---

### Fix 2: BAECE102 Hardcoding → Remove Defaults
**Files:**
- `backend/app/routers/analytics.py` (needs `from fastapi import Query` import)
- `backend/app/routers/query.py`
- `backend/app/routers/ingestion.py`
- `backend/app/schemas.py`

**Plan:** 
- Find and replace `course_code: str = "BAECE102"` with `course_code: str = Query(...)`.
- In `ingestion.py`, replace `course_code: Annotated[str, Form()] = "BAECE102"` with `course_code: Annotated[str, Form(...)]`.
- In `schemas.py`, replace `Field("BAECE102", ...)` with `Field(..., ...)`.

---

### Fix 3: Gatekeeper Bypass in Streaming
**File:** `backend/app/query_engine.py` (around line 270)
**Plan:** In `query_stream()`, after calling `gatekeeper.check_and_enrich()`, check if it refused the query. If so, yield the refusal and return immediately.
```python
        if settings.GATEKEEPER_ENABLED and not is_relevant:
            yield {"type": "content", "content": refusal or "This topic is not covered in your course materials."}
            yield {
                "type": "metadata",
                "verified": False,
                "verification_reason": "",
                "cited_sources": [],
                "chunks_retrieved": 0,
                "text_chunks": 0,
                "image_chunks": 0,
            }
            return
```

---

### Fix 4: Citation Enforcement in Streaming (User Decision: Append Warning)
**File:** `backend/app/query_engine.py` (around line 356)
**Plan:** In `query_stream()`, after validating the answer using the verifier, also validate the citations. If citations are missing or invalid, yield an additional warning message chunk before finishing the stream.
```python
        citation_check = validate_citations(full_response, chunks)
        if not citation_check["valid"]:
            yield {"type": "content", "content": "\n\n⚠️ *Note: Some claims in this answer lack citations to the course materials.*"}
```

---

### Fix 5: Rate Limiter → Redis Backend
**File:** `backend/server.py`
**Plan:** Update SlowAPI to use the Redis instance instead of in-memory storage to allow for proper scaling across worker processes.
```python
import os
redis_url = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0").replace("/0", "/1")

limiter = Limiter(
    key_func=get_remote_address, 
    default_limits=["60/minute"],
    storage_uri=redis_url
)
```

---

### Fix 6: Config → Pydantic BaseSettings
**Files:** `backend/app/config.py`, `backend/requirements.txt`
**Plan:** 
- Add `pydantic-settings` to `requirements.txt`.
- Rewrite the `Settings` class to inherit from `BaseSettings`. Pydantic will automatically load `.env` and handle type coercion (preventing runtime type casting crashes).

---

### Fix 7: Celery Async Event Loop
**File:** `backend/app/tasks.py`
**Plan:** Remove the global module-level `_worker_loop`. In `ingest_pdf_task` and `ingest_curriculum_task`, replace `_worker_loop.run_until_complete(...)` with a standard `asyncio.run(...)` to guarantee safety in Celery's forked worker processes.

---

### Fix 8: BM25 Hybrid Retrieval (User Decision: Standard RRF)
**File:** `backend/app/rag.py` (in `retrieve()`)
**Plan:** Add a SurrealDB `FULLTEXT` search query between the vector text search and vector curriculum search.
```python
            # B. BM25 Search
            bm25_query = f"""
                SELECT *, search::score(1) AS bm25_score
                FROM text_chunk
                WHERE course_code = $course
                AND text @1@ $query_text
                ORDER BY bm25_score DESC LIMIT {k}
            """
            bm25_hits = await db.query(bm25_query, {"course": course_code, "query_text": query})
            # Add these hits into the RRF fusion loop just like vector_hits
```

---

### Fix 9: Difficulty Adjustment
*(User Decision: Postponed)*
**Plan:** No action right now. We will leave the difficulty field initialized at `0.5` and implement an adjustment algorithm later.

---

### Fix 10: Learning Path Frontend (User Decision: Improve Sidebar)
**File:** `new_frontend/src/app/student/courses/[code]/page.tsx` (Assuming this is the main chat page with the sidebar).
**Plan:** Enhance the sidebar UI for "Next: [Topic Name]" to fetch and display the *reasoning* (the ZPD gap, or prerequisites cleared) from the `coursesApi.getStudentMap(code)` or learning-path endpoint, making it clearer why that topic is recommended.
