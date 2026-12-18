# Architecture (MVP)

## Overview

The platform is a multimodal RAG (Retrieval-Augmented Generation) adaptive learning system. It uses SurrealDB as the primary database, and a provider router for AI workloads (Gemini or self-hosted vLLM for chat; OpenRouter or self-hosted llama.cpp for embeddings).

```
┌─────────────────────────────────────────────────────────────────────┐
│                         FRONTENDS                                   │
│  ┌─────────────────────────┐  ┌──────────────────────────────────┐  │
│  │  new_frontend/            │                                     │
│  │  Next.js 16, TypeScript   │                                     │
│  │  & CSS (:3000)            │                                     │
│  └───────────────────────────┘  │
└─────────────────────────────────┘
                 │
                 ▼
        ┌───────────────────────────────────────────┐
        │           BACKEND (FastAPI :8001)          │
        │                                            │
        │  server.py (entry, app, lifespan, middleware, router mounts)│
        │  ├── app/routers/                          │
        │  │   ├── auth.py        (JWT issue/reg)    │
        │  │   ├── query.py       (health, ws,      │
        │  │   │                   feedback, chunks) │
        │  │   ├── ingestion.py   (ingest, curriculum│
        │  │   │                   delete materials) │
        │  │   ├── courses.py     (CRUD, topics, map)│
        │  │   ├── quiz.py        (generate, save)   │
        │  │   ├── flashcards.py  (generate, save)   │
        │  │   ├── analytics.py   (analytics, gaps,  │
        │  │   │                   coverage, report) │
        │  │   ├── chat.py        (sessions, history,│
        │  │   │                   message feedback) │
        │  │   ├── images.py      (chat image upload)│
        │  │   ├── paper.py       (generate, export) │
        │  │   ├── users.py       (profile)          │
        │  │   ├── admin.py       (stats, metrics,   │
        │  │   │                   users CRUD)       │
        │  │   └── tasks.py       (Celery status,    │
        │  │                       revoke, scheduler)│
        │  ├── app/rag.py         (RAG pipeline)     │
        │  ├── app/query_engine.py(Socratic engine)  │
        │  ├── app/planner.py     (scope/intent/topic)│
        │  ├── app/provider_router.py (LLM/embed/rerank)│
        │  ├── app/db.py          (SurrealDB conn)   │
        │  ├── app/curriculum.py  (curriculum mgmt)  │
        │  ├── app/analytics.py   (analytics logic)  │
        │  ├── app/courses.py     (course CRUD)      │
        │  ├── app/chat_history.py(chat persistence) │
        │  ├── app/topics.py      (topic analysis)   │
        │  ├── app/learning_path.py(ZPD recs)        │
        │  ├── app/knowledge_state.py(mastery state) │
        │  ├── app/gap_detection.py(Bloom gaps)      │
        │  ├── app/bloom_classifier.py(Bloom tagging)│
        │  ├── app/scheduler.py   (SRS scheduler)    │
        │  ├── app/tasks.py       (Celery tasks)     │
        │  ├── app/paper_generator.py                │
        │  ├── app/paper_export.py(PDF/LaTeX export) │
        │  ├── app/chunker.py     (text chunking)    │
        │  ├── app/citation.py    (citation enforce) │
        │  ├── app/tutor_policy.py (strategy choice) │
        │  ├── app/guardrails.py  (leakage+grounding)│
        │  ├── app/pdf_extractor.py(PDF text+images) │
        │  ├── app/logging_middleware.py(request IDs)│
        │  ├── app/metrics.py     (HTTP metrics)     │
        │  ├── app/validation.py  (input sanitize)   │
        │  ├── app/auth.py        (JWT helpers)      │
        │  ├── app/config.py      (env config)       │
        │  └── app/schemas.py     (Pydantic models)  │
        └───────────────┬───────────────────────────┘
                        │
                      ▼
               ┌──────────┐
               │ SurrealDB│
               │ (:8000)  │
               │ File-based│
               │ persistent│
               │ Docker   │
               │ service  │
                └──────────┘
                         │
                         ▼
                   ┌──────────┐
                   │Provider  │
                   │Router    │
                   │(Gemini + │
                   │OpenRouter)│
                   └──────────┘
```

## Storage

### SurrealDB (Primary Database)
- **Type**: Document database with HNSW vector index support
- **Mode**: Persistent SurrealKV mode in Docker (`surrealkv:///data/surrealdb.db`)
- **Tables**: `course`, `document`, `text_chunk`, `image_chunk`, `curriculum_chunk`, `curriculum_draft`, `curriculum_extract_cache`, `course_module`, `course_topic`, `course_outcome`, `topic_prerequisite`, `user`, `chat_message`, `query_log`, `question_log`, `quiz`, `flashcard_set`, `knowledge_state`
- **Schema**: Recreated on startup via `_init_schema()` — no migration system
- **Access**: Direct SurrealQL queries (no ORM/abstraction layer)

### Vector Search
- Hybrid BM25 + vector similarity search with RRF fusion (all in SurrealDB)
- HNSW indexes on `text_chunk.embedding`, `image_chunk.embedding`, `curriculum_chunk.embedding`
- Dimension probed dynamically at startup via provider_router embedding call

## AI Pipeline

### Models
| Use | Provider | Model / Notes |
|-----|----------|---------------|
| Text embeddings | OpenRouter or self-hosted (`EMBEDDING_PROVIDER`) | Default `openai/text-embedding-3-small`; `docker-compose.gpu.yml` runs llama.cpp (`embed`) |
| Image embeddings | OpenRouter or self-hosted | Same embedding endpoint (multimodal mode when supported) |
| LLM (reasoning) | Gemini or self-hosted (`LLM_PROVIDER`) | Gemini multi-key rotation with backoff, or vLLM (`chat`) in `docker-compose.gpu.yml` |
| Reranking (optional) | Self-hosted (`RERANK_ENABLED`) | Optional cross-encoder reranker via `RERANK_URL` |

### Chat Pipeline (`query_engine.QueryEngine.query_stream`)
1. **Plan** (`planner.py`) — one small structured LLM call (topic names + doc titles only, no chunk text): course-scope gate, intent (`concept`, `problem_help`, `answer_seeking`, `exam_help`, `meta`, `off_topic`), syllabus topic, question Bloom level, standalone search queries (resolves follow-ups from history). Deterministic regex backstop for answer-seeking / live-exam requests that the LLM label cannot override; full heuristic fallback if the LLM fails. Off-topic requests are refused here when `GATEKEEPER_ENABLED` (default true).
2. **Learner snapshot** — forgetting-adjusted topic mastery, evidence count, Bloom frontier, weak prerequisites (`knowledge_state.py`).
3. **Policy** (`tutor_policy.py`) — deterministic strategy: `refuse_exam`, `integrity_scaffold`, `prerequisite_review`, `worked_example`, `scaffolded_explanation`, `socratic`, `challenge`, `explain_then_check`, `conversational`. Emitted as the `thinking` line and stored as a trace on `query_log`.
4. **Retrieval** — one batched embedding call for all search queries, then hybrid BM25 + HNSW vector + curriculum + image search with RRF. Falls back to BM25-only if the embedding server is down.
5. **Generation** — bounded by `TUTOR_MAX_TOKENS` and a prompt char budget sized for the 8k self-hosted model. Concept answers stream; problem-solving / answer-seeking answers are buffered.
6. **Output guardrails** (`guardrails.py`) — deterministic leakage score (final-answer phrases, long code blocks, complete step lists ending in a result, weighted by intent) + one LLM check for grounding and "hands over a full solution". Leaking parts are redacted (final results, long code bodies) keeping the scaffolding; if nothing targeted can be removed, the tail is withheld. Answers with no retrieved material are flagged as general knowledge.
7. **Citations** — cited sources resolved to PDF links.

### Curriculum extraction (`syllabus_parser.py`, `curriculum_extract.py`)
A syllabus becomes **modules -> topics** plus **course outcomes (COs) mapped to modules/topics**, reviewed by faculty before it goes live. Topics carry no Bloom level. The pipeline aims for the same output for the same PDF:

1. **Text** — `pdftotext -layout` (poppler, in the backend image), else pypdf text; normalised (NFKC, dashes/quotes, whitespace).
2. **Cache** — `sha256(extractor version + normalised text)` -> stored draft payload (`curriculum_extract_cache`). Re-uploading the same PDF returns the identical draft. Bump `PARSER_VERSION` / `PROMPT_VERSION` / `COMAP_VERSION` when output changes.
3. **Rules first** — course row, pre-requisite, objectives, outcomes, `Module:N <title> <h> hours` blocks (titles wrapped above/below the row in layout text, or onto the next line in plain text), books, experiments. Module bodies split into topics on the syllabus's own separators: sentences, commas outside parentheses, heading dashes (`BJT Amplifiers- (CE, CB, CC)`, `applications of OP-AMP - summing, scaling, and averaging amplifiers`, `Active Filters-Design ...`) whose parenthesised list or trailing enumeration becomes subtopics; Oxford-comma lists of short modifiers stay one topic. Every topic keeps a verbatim `source_quote`. Guest-lecture / contemporary-issues modules are kept, marked non-assessable, with no topics.
4. **LLM only where rules can't decide** — run-on fragments (>18 words, no separators) are re-split by a temperature-0, fixed-seed (`LLM_SEED`) call whose quotes must be grounded in the fragment. Syllabi with no `Module:N` blocks go to a temperature-0 LLM extraction with the same schema; ungrounded topics are dropped, and the draft is marked `method: "llm_fallback"`. If nothing usable comes back the ingest task fails.
5. **CO mapping** — `score = round(0.5·cos(emb(CO), emb(target)) + 0.5·lexical, 4)`; lexical = share of the CO's content words (stop words and outcome verbs removed) found in the target. Topics are scored as `"<module title>: <topic> (<subtopics>)"`. Each CO gets the top 2 assessable modules with score ≥ 0.40 (else the best if ≥ 0.30, else none plus a warning), then the top 6 topics *inside those modules* with score ≥ 0.40. Ties go to the earlier module/topic. Scores are kept as `evidence` for review. If embeddings fail, lexical only (and the result is not cached).
6. **Validation** (on extraction and on every faculty edit) — unique topic names (case-insensitive), prerequisites must resolve to another topic (dangling dropped and logged), CO links must exist; a CO linked to a topic is linked to its module.
7. **Review** — the ingest stores chunks + a `curriculum_draft` in one transaction. `POST /curriculum/approve` writes `course_module`, `course_topic` (with `module_no`, `source_quote`), `topic_prerequisite` and `course_outcome` in one transaction; reject deletes the draft only.

### Knowledge Tracing (`knowledge_state.py`)
Per (student, course, topic, Bloom level): Bayesian Knowledge Tracing with source-specific slip/guess (quiz, quiz retake, flashcard), plus a forgetting curve `R = 0.9^(Δt / (S·f))` where `S` is per-topic stability (FSRS-style growth on successful recall, shrink on lapse) and `f` is a **per-student forgetting scale** learned from prediction error after gaps (`learner_profile`). `next_review_at` is set at update time; `adaptive.py` builds the due-review queue and adaptive quiz selection. Only server-graded evidence (quiz/flashcards) updates mastery; chat feedback does not.

### Performance / capacity
- LLM calls per chat message: planner (small) + answer + verifier (small). The old pipeline made 5 sequential calls, including a "strategy" call that re-sent the full context.
- `LLM_MAX_CONCURRENCY` caps in-flight LLM calls per API process so overload queues instead of degrading every stream.
- Auth user lookups (30 s) and course context (5 min) are cached in-process; the API must run as a single uvicorn worker per container.
- SurrealDB client is multiplexed over one websocket, with a per-query timeout and automatic reconnect if the socket dies.
- PDF ingestion: Async via Celery (`worker`) with real-time progress reported to `GET /tasks/{task_id}`

## Services (Docker Compose)

| Service | Status | Notes |
|---------|--------|-------|
| `surrealdb` | ✅ Active | Persistent SurrealKV mode, port 8000 |
| `surrealdb-init` | ✅ Active | One-shot init for SurrealDB storage permissions |
| `redis` | ✅ Active | Celery broker & production rate-limit store |
| `backend` | ✅ Active | FastAPI, port 8001 |
| `worker` | ✅ Active | Celery worker for background PDF/curriculum ingestion |
| `beat` | ✅ Active | Celery Beat (nightly cleanup of abandoned quiz drafts) |
| `frontend` | ✅ Active | Next.js 16, port 3000 |
| `caddy` | ✅ Active | Reverse proxy |
| `chat` / `embed` / `storage-init` | ⚙️ Optional | Self-hosted GPU stack in `docker-compose.gpu.yml` (vLLM + llama.cpp) |

## Auth

Auth is enforced via middleware in `server.py` that validates Bearer JWT tokens on all routes except `/auth`, `/health`, `/healthz`, `/docs`, `/openapi.json`, `/redoc`, and `GET /chat-images/*`. Role-based access control is available via `require_role()` from `app/auth.py` (used by admin, ingestion, analytics, tasks, and paper routers).

## Key Technical Debt
- No database abstraction layer — direct SurrealQL in every module
- `knowledge_state.update_state()` is serialized with per-key in-process locks (safe with one API process; needs a DB-level upsert before running multiple API replicas)
- Unwired backend module: `gap_detection.should_trigger_diagnostic()`
- Several backend endpoints lack frontend UI wiring (e.g. `GET /admin/metrics`, `GET /analytics/gaps`, `/faculty/generate` is not linked in sidebar)
