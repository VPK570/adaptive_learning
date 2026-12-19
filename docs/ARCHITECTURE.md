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
        │  ├── app/query_enhancer.py(query rewrite)  │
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
        │  ├── app/gatekeeper.py  (relevance filter) │
        │  ├── app/verifier.py    (grounding check)  │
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
- **Tables**: `course`, `document`, `text_chunk`, `image_chunk`, `curriculum_chunk`, `course_topic`, `topic_prerequisite`, `user`, `chat_message`, `query_log`, `question_log`, `quiz`, `flashcard_set`, `knowledge_state`, `learning_event`, `llm_call`, `reward_event`, `student_reward`, `user_badge`
- **Schema**: Recreated on startup via `_init_schema()` — no migration system
- **Access**: Direct SurrealQL queries (no ORM/abstraction layer)

### Learning and LLM-call data (`app/learning_data.py`)
Two append-only tables, written by the server with server timestamps. A failed write is logged and never fails the request.
- **`learning_event`**: one row per student action: `quiz_question_answered`, `quiz_completed`, `flashcard_reviewed`, `chat_question`, `chat_feedback`, `reward_awarded` (one per XP award or badge). Holds the item's stable `item_id` (a hash of its text), `attempt_no` / `retry_of` across attempts, correctness, the answer given and expected, latency, and a free-form `metadata` object.
- **`llm_call`**: one row per LLM request, written by `ProviderRouter.chat/stream/chat_with_schema`. Holds `purpose` (tutor, strategy, gatekeeper, verifier, enhancer, quiz, flashcards, bloom, topics, paper), provider and model, the full prompt (images replaced by a placeholder), the response, latency, and token counts. `cost_usd` is set only when the provider reports it. The user and course come from `bind_llm_context()`, which routers call. The tutor call also stores retrieval scores, citations, verification and the gatekeeper's `out_of_scope` verdict. `prompt_id` / `prompt_version` hold the purpose and `"unversioned"` until a prompt registry exists (#100).
- **Quizzes** are stored when they are generated. Each answer is graded server-side through `POST /quiz/{id}/answer`, so mastery never trusts client-reported correctness.
- `question_log` and `query_log` are still written in parallel so existing readers keep working. `query_log.out_of_scope` now comes from the gatekeeper verdict, not from refusal phrases in the answer.
- Data is kept indefinitely. `llm_call` and `learning_event` link behavior to `user_id`, so they are the tables to target if retention or export rules apply later.

### Rewards (`app/rewards.py`, `app/routers/rewards.py`)

- **`reward_event`**: one row per XP award (`kind`, `points`, `source_type`, `source_id`), unique on `(user_id, source_type, source_id, kind)` so the same action can't pay twice. Capped-to-zero awards write no row.
- **`student_reward`**: per-student, per-course rollup (`xp_total`, `streak_days`, `best_streak`, `last_active_date`, today's XP and chat XP for the caps). Record id is `student_reward:[user_id, course_code]`.
- **`user_badge`**: earned badges, unique on `(user_id, course_code, badge_code)`.
- `award()` reads the rollup, works out the capped grant and the new streak, then writes the `reward_event` and the rollup update in one transaction guarded by the rollup's `rev` counter. A concurrent award makes the transaction fail and retry; a duplicate source aborts it. Rewards never raise into the request that triggered them.
- Only students earn rewards, and the system is always on (no feature flag, no leaderboard opt-out).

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

### RAG Pipeline Stages
1. **Gatekeeper** — LLM checks if query is course-relevant
2. **Enrichment** — Assembles context from retrieved chunks
3. **Retrieval** — Hybrid BM25 + vector search, RRF fusion with late chunking
4. **Generation** — Socratic response via Gemini
5. **Verification** — LLM verifies answer is grounded in context
6. **Citation Enforcement** — Multi-pass citation validation

### Performance
- Single query: ~2-5s (LLM calls: gatekeeper, strategy, answer, optional verification)
- PDF ingestion: Async via Celery (`worker`) with real-time progress reported to `GET /tasks/{task_id}`

## Services (Docker Compose)

| Service | Status | Notes |
|---------|--------|-------|
| `surrealdb` | ✅ Active | Persistent SurrealKV mode, port 8000 |
| `surrealdb-init` | ✅ Active | One-shot init for SurrealDB storage permissions |
| `redis` | ✅ Active | Celery broker & production rate-limit store |
| `backend` | ✅ Active | FastAPI, port 8001 |
| `worker` | ✅ Active | Celery worker for background PDF/curriculum ingestion |
| `beat` | ✅ Active | Celery Beat scheduler (nightly SRS scheduling) |
| `frontend` | ✅ Active | Next.js 16, port 3000 |
| `caddy` | ✅ Active | Reverse proxy |
| `chat` / `embed` / `storage-init` | ⚙️ Optional | Self-hosted GPU stack in `docker-compose.gpu.yml` (vLLM + llama.cpp) |

## Auth

Auth is enforced via middleware in `server.py` that validates Bearer JWT tokens on all routes except `/auth`, `/health`, `/healthz`, `/docs`, `/openapi.json`, `/redoc`, and `GET /chat-images/*`. Role-based access control is available via `require_role()` from `app/auth.py` (used by admin, ingestion, analytics, tasks, and paper routers).

## Key Technical Debt
- No database abstraction layer — direct SurrealQL in every module
- Non-atomic `knowledge_state.update_state()` (`SELECT` → `UPDATE`/`CREATE`) can race under concurrent calls
- Unwired backend module: `gap_detection.should_trigger_diagnostic()`
- `QueryEngine.query_stream()` logs gatekeeper refusal but does not short-circuit on `is_relevant == False`
- Several backend endpoints lack frontend UI wiring (e.g. `GET /admin/metrics`, `GET /analytics/gaps`, `/faculty/generate` is not linked in sidebar)
