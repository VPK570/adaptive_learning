# Backend Brief — VBOOKLM Adaptive Learning Platform

> Detailed walkthrough of the FastAPI backend: topology, request lifecycles, data model, and an honest completeness assessment. Companion to `docs/RESEARCH_BRIEF.md`.

## 0. Snapshot

- **~7,345 lines** across 45 Python modules; **13 routers**; ~60 REST endpoints + 1 WebSocket; 16 test files.
- FastAPI 0.165, SurrealDB v3.1.5 (`surrealkv`), Redis 7, Celery 5 (worker concurrency 4 + beat), Caddy, Next.js frontend.
- Providers: Gemini (default chat), OpenRouter (default embeddings), self-hosted vLLM/llama.cpp optional, optional Qwen3-VL reranker.
- No migrations: schema is redefined idempotently at startup; embedding dimension is probed live at startup.

## 1. Deployment topology

```mermaid
graph TB
    B["Browser (Next.js 16)"] --> C["Caddy :80/:443"]
    C --> F["frontend :3000"]
    C --> A["backend FastAPI :8000"]
    F -- "Next rewrites /api/*" --> A
    A --> S[("SurrealDB v3.1.5")]
    A --> R[("Redis 7")]
    A --> G["Gemini API (multi-key)"]
    A --> O["OpenRouter (embeddings)"]
    A --> SH["Self-hosted vLLM / llama.cpp (optional)"]
    A --> RR["Qwen3-VL reranker (optional)"]
    W["Celery worker (concurrency 4)"] --> S
    W --> R
    W --> G
    W --> O
    BE["Celery beat (nightly 02:00)"] --> R
    BE --> S
    V[("Volume: storage/pdfs, uploads/chat")] --- A
    V --- W
```

Backend and worker share one image (`ghcr.io/vpk570/adaptive_learning-backend:${TAG:-latest}`); deploy is pull + `up -d --no-build`, rollback by `TAG=sha-<short>`.

## 2. Startup and process model

```mermaid
flowchart TD
    S["uvicorn server:app"] --> LS["lifespan startup"]
    LS --> DB["SurrealDBManager.get_db()"]
    DB --> R1["connect + signin + use (5 retries, 2s apart, 30s timeout)"]
    R1 --> DIM["probe embedding dimension (or EMBEDDING_DIM)"]
    DIM --> SCH["DEFINE TABLE/FIELD/INDEX IF NOT EXISTS (idempotent)"]
    SCH --> USR{"ENV=development?"}
    USR -- yes --> SEED["seed student/faculty/admin@test.com"]
    USR -- no --> SVC
    SEED --> SVC["build app.state: RAGPipeline, QueryEngine, CurriculumManager, KnowledgeStateManager"]
    SVC --> READY["serve"]
```

- Single shared `AsyncSurreal` connection per process (`app/db.py:18`), guarded by a lock; no pool.
- Schema includes HNSW indexes (dimension from probe), a BM25 fulltext index on `text_chunk.text`, unique indexes (email, course code, enrollment pair, document hash, topic pair, knowledge-state key), and a SurrealDB `EVENT` that cascades course deletion to chunks, topics, mastery, logs, prereqs, and enrollments (`app/db.py:245`).
- `document` is declared `SCHEMAFULL` then `ALTER ... SCHEMALESS` — the deliberate escape hatch for evolving metadata (`app/db.py:178`).

## 3. HTTP middleware chain

```mermaid
flowchart LR
    REQ["request"] --> SE["ServerErrorMiddleware"]
    SE --> RL["slowapi: 60/min per IP (global default)"]
    RL --> CORS["CORS"]
    CORS --> UP["upload size guard: 15MB"]
    UP --> RID["request-id (X-Request-ID or uuid)"]
    RID --> AUTH{"public path or OPTIONS?"}
    AUTH -- yes --> ROUTE["route"]
    AUTH -- no --> JWT{"Bearer JWT + active user?"}
    JWT -- no --> E401["401"]
    JWT -- yes --> MET["metrics + access log"]
    MET --> ROUTE
```

- Public: `/auth/*`, `/health`, `/healthz`, `/docs`, `/openapi.json`, `/redoc`, `GET /chat-images/*` (`server.py:123`).
- WebSocket `/query/ws` bypasses HTTP middleware entirely — it does its own in-band token auth.
- Rate limiting storage: `RATE_LIMIT_STORAGE_URI`, else Redis in production, else `memory://`; per-IP, global only (no per-route limits).
- Metrics: process-local counters, latency deque (1000), error ring (20), exposed at `GET /admin/metrics` (`app/metrics.py`).

## 4. Module inventory

| Area | Modules (lines) | Responsibility |
|---|---|---|
| Entry | `server.py` (220) | app, middleware, lifespan, static PDF serving |
| Config | `config.py` (123) | env parsing, provider selection, feature flags |
| Data | `db.py` (308) | singleton client, retries, schema, health |
| RAG | `rag.py` (738) | ingest (text/images), hybrid retrieval, stats, delete |
| Ingest helpers | `pdf_extractor.py` (250), `chunker.py` (139), `topics.py` (500), `curriculum.py` (165) | PDF text/images, token chunking, topic classification, syllabus topics |
| Query | `query_engine.py` (335), `query_enhancer.py` (91), `gatekeeper.py` (82), `verifier.py` (68), `citation.py` (122) | prompt assembly, multi-query, scope check, grounding check, citations |
| Providers | `provider_router.py` (596) | keyring rotation, chat/stream/schema/embeddings/rerank |
| Learning | `knowledge_state.py` (131), `scheduler.py` (65), `learning_path.py` (75), `gap_detection.py` (73), `bloom_classifier.py` (80) | mastery, SM-2 fallback, ZPD, Bloom gaps, classification |
| Content | `paper_generator.py` (191), `paper_export.py` (132) | blueprint paper generation, LaTeX/PDF export |
| Analytics | `analytics.py` (330), `courses.py` (209), `chat_history.py` (101) | mastery/streak/reporting, course context/access, sessions |
| Auth | `auth.py` (155) | bcrypt, JWT, role dependencies |
| Infra | `tasks.py` (121), `validation.py` (103), `metrics.py` (57), `llm_json.py` (21), `logging_middleware.py` (10) | Celery, sanitization, metrics, JSON repair, request IDs |
| Routers | 13 files (~1,900) | HTTP surface |

## 5. Data model

```mermaid
erDiagram
    USER ||--o{ ENROLLMENT : "enrolled in"
    COURSE ||--o{ ENROLLMENT : "has"
    COURSE ||--o{ TEXT_CHUNK : "material chunks"
    COURSE ||--o{ IMAGE_CHUNK : "image chunks"
    COURSE ||--o{ CURRICULUM_CHUNK : "syllabus chunks"
    COURSE ||--o{ COURSE_TOPIC : "topics"
    COURSE ||--o{ TOPIC_PREREQUISITE : "prereq edges"
    COURSE ||--o{ DOCUMENT : "documents"
    COURSE ||--o{ QUERY_LOG : "queries"
    USER ||--o{ KNOWLEDGE_STATE : "mastery"
    USER ||--o{ QUESTION_LOG : "attempts"
    USER ||--o{ QUIZ : "saved quizzes"
    USER ||--o{ FLASHCARD_SET : "saved sets"
    USER ||--o{ CHAT_MESSAGE : "messages"
```

Notes:
- `knowledge_state` is keyed by `(student_id, course_code, topic_id, bloom_level)` — unique index `ks_student_course`.
- `question_log` is the raw audit trail (source `quiz` or `chat`); `query_log` is the chat/query log.
- There is **no** `chat_session` table; sessions are derived by grouping `chat_message` rows by `session_id`.
- Course delete cascades via a DB event; explicit deletes in `courses.py` also clear chunks/enrollments.

## 6. Ingestion pipeline

```mermaid
flowchart TD
    U["Faculty/admin uploads PDF"] --> VAL["Validate: .pdf name, %PDF magic, not encrypted, has pages, ≤15MB"]
    VAL --> TMP["Write temp file, enqueue Celery task"]
    TMP --> HASH{"(course, SHA-256) already in document?"}
    HASH -- yes --> SKIP["Refresh file_path/url, return already_ingested"]
    HASH -- no --> MOVE["Move to storage/pdfs/{course}/{hash16}.pdf"]
    MOVE --> EXT["pypdf: per-page text + images (magic-validated JPEG/PNG/GIF/BMP/WebP)"]
    EXT --> SEC["Detect sections from headings"]
    SEC --> CLS{"Topic classification cascade"}
    CLS --> L1["1. LLM section classification"]
    L1 -- fail --> L2["2. Embedding similarity to course topics"]
    L2 -- fail --> L3["3. Keyword/Levenshtein fallback"]
    L1 --> BOUND["Resolve topic page boundaries"]
    L2 --> BOUND
    L3 --> BOUND
    BOUND --> CH["Chunk per topic: tiktoken 512, sentence-aware, up to 3-sentence overlap"]
    CH --> EMB["Batch embeddings per topic; per-chunk fallback"]
    EMB --> INS["INSERT text_chunk"]
    EXT --> IMG["Image path: caption text + multimodal embedding (5/batch, ≤50/PDF)"]
    IMG --> INSI["INSERT image_chunk"]
    INS --> COV["Coverage: per-topic %, depth label, module grouping, extra topics"]
    INSI --> COV
    COV --> DOC["INSERT document with topic_analysis"]
    DOC --> DONE["Celery PROGRESS events: extracting → classifying → text → images → finalizing"]
    DOC -. insert fails .-> CLEAN["Delete orphan text/image chunks, re-raise"]
```

- The form `topic` field is used only for image chunks; text topics come from classification.
- Coverage depth: `<15%` mention, `<40%` moderate, else comprehensive; modules group topics where `order_index` gaps exceed 2.
- Curriculum uploads are simpler: page-level chunks into `curriculum_chunk`, syllabus topic extraction into `course_topic` + embeddings, then backfill of empty `topic` tags by substring match. Deleting curriculum clears topics and prerequisites (`routers/ingestion.py:150`).
- Validation limits: 15MB PDF, 5MB image, 5 images per chat message (`app/validation.py`).

## 7. Chat pipeline (the main path)

```mermaid
sequenceDiagram
    participant FE as Frontend
    participant WS as "/query/ws"
    participant QE as QueryEngine
    participant GK as Gatekeeper
    participant QX as QueryEnhancer
    participant RAG as RAGPipeline
    participant LLM as ProviderRouter
    participant DB as SurrealDB

    FE->>WS: {"type":"auth","token":...}
    WS->>DB: decode JWT, load active user
    WS-->>FE: {"type":"auth_ok"}
    FE->>WS: {"type":"query","data":{...}}
    WS->>WS: sanitize, validate course, ensure access
    WS->>DB: course-wide mastery + last 8 turns
    WS->>QE: query_stream(...)
    QE->>GK: check_and_enrich
    Note over GK: decision logged but never enforced
    QE->>QX: generate 3 search queries
    QX->>LLM: chat_with_schema
    QE->>RAG: retrieve_many(queries, top_k)
    RAG->>DB: 4 parallel searches
    RAG-->>QE: fused, diversified chunks
    QE->>LLM: strategy call (max 150 tokens)
    QE-->>WS: {"type":"thinking"}
    QE->>LLM: stream answer (temp 0.3)
    LLM-->>QE: SSE deltas
    QE-->>WS: {"type":"content"}
    QE->>LLM: verify(answer, chunks[:4000])
    QE-->>WS: warning chunk if invalid
    QE->>DB: resolve cited document URLs
    QE-->>WS: {"type":"metadata"}
    WS->>DB: query_log + user/assistant chat_message
    WS-->>FE: {"type":"done","message_id":...}
```

Details:
- WS protocol: JWT offered in the handshake as subprotocols `bearer, <jwt>` and checked before accept (close 1008 on failure); supports `query`, `cancel`, `regenerate`, `ping`. One query slot; a new query or regenerate cancels the in-flight one.
- Mastery passed to the tutor is the **course-wide average** across all `knowledge_state` buckets; Bloom level is client-supplied per query.
- Prompt: tutor persona + mastery band + Bloom prompt + safety rules; context in `<Text>/<Curriculum>/<Image>` tags; explicit valid-citation allowlist; 8 history turns.
- The "thinking" frame is a separate LLM strategy call, not model reasoning traces (Gemini thought deltas are also separated in `provider_router.stream`).
- Persistence: `query_log` (question, 200-char preview, cited sources, user) + user message (JSON with text + image ids) + assistant message with topic. No answer regeneration on verifier failure.

## 8. Retrieval internals

```mermaid
flowchart LR
    Q["query + embedding"] --> TV["text vector (HNSW ef=40)"]
    Q --> TB["text BM25 fulltext"]
    Q --> CV["curriculum vector"]
    Q --> IV["image vector"]
    TV --> F["drop cosine < 0.4"]
    CV --> F
    IV --> F
    F --> RRF["RRF fuse (k=60)"]
    TB --> RRF
    RRF --> RR{"RERANK_ENABLED?"}
    RR -- yes --> RER["Qwen3-VL rerank top 20"]
    RR -- no --> DIV
    RER --> DIV["diversify by source_title"]
    DIV --> OUT["top_k chunks (default 5)"]
```

- All four searches run concurrently with `asyncio.gather`; optional filters: `topic`, `topics`, `source_titles`, `content_type`.
- Chat fetches `top_k*2` chunks for the prompt; quiz/flashcards cap at 10; paper uses `top_k` up to 50.
- `retrieve_many` runs per-query retrieval concurrently and dedupes by chunk id.
- Scores exposed as `1 - cosine`; BM25 scores are only used for ranking.

## 9. Provider layer

```mermaid
flowchart TD
    CALL["chat / stream / chat_with_schema / embed_text / embed_images / rerank"] --> RES{"provider"}
    RES -- gemini --> GEM["Gemini OpenAI-compatible /chat/completions"]
    RES -- openrouter --> OR["OpenRouter"]
    RES -- self_hosted --> SH["vLLM / llama.cpp"]
    GEM --> KR["KeyRing per provider"]
    OR --> KR
    SH --> KR
    SH -- "failure + SELF_HOSTED_FALLBACK" --> GEM
    KR --> OK["content / SSE deltas / JSON / vectors"]
```

- KeyRing: round-robin; on 429 the key cools down 10 s, doubling per consecutive 429 up to 300 s; success clears cooldown; 3 attempts per call with 1 s sleep between 429s; 4xx raise immediately; 5xx/timeouts retry with 1 s/2 s backoff.
- `chat`: strips `<thought>...</thought>` blocks; supports image parts as data URLs.
- `stream`: incremental UTF-8 decode, parses `data:` SSE lines, yields `thinking` vs `content` deltas.
- `chat_with_schema`: forces `response_format: json_object`, appends the schema to the system prompt, strips code fences, one retry.
- Embeddings: text single/batch; images batched at 5 with a payload-size hint; self-hosted without multimodal support falls back to caption-text embeddings.
- Health: `/models` probe per provider with 10 s timeout.

## 10. Assessment loop and gap detection

```mermaid
flowchart LR
    QZ["Quiz save (client-reported correctness)"] --> KS["knowledge_state"]
    FC["Flashcard record (known/unknown per card)"] --> KS
    FB["Chat helpful feedback"] --> KS0["bucket bloom=0, topic=general"]
    KS --> M["mastery += 0.15·(1−m) correct; −0.15·m wrong"]
    KS --> C["confidence from correct rate + attempts"]
    KS --> GD["gap detection: adjacent-Bloom accuracy drop > 25pp, ≥3 attempts/level, accuracy < 0.7"]
    N["Nightly 02:00 (or admin trigger)"] --> SCH["mastery → rating → interval; write stability + next_review_at"]
    SCH --> KS
```

- Quiz: enhanced retrieval → JSON MCQs with Bloom tags → optional LLM Bloom reclassification (`BLOOM_VALIDATION_ENABLED`, off) → save writes mastery per question from the client payload and stores the quiz.
- Flashcards: generation same as quiz; saved sets; record endpoint maps per-card outcomes to mastery at the card's Bloom level (clamped 1–6).
- Gap detection exists and is exposed at `GET /analytics/gaps`, but is not wired into the chat prompt or scheduler.
- Scheduler: rating 5/4/3/2/1 at mastery 0.9/0.7/0.5/0.3; interval 1 day if rating <3 or streak 0, 6 days at streak 1, else `6·(rating−1)^(streak−1)`. py-fsrs is not installed; the fallback is the shipped path.

## 11. Analytics and reporting

| Endpoint | Audience | Data source / logic |
|---|---|---|
| `GET /students/me/stats` | student | mastery avg per course, quiz counts, streak over `query_log`+`question_log` dates, active days |
| `GET /analytics/me` | student | own query log summary + Bloom mastery map |
| `GET /analytics` | faculty/admin | course query log: top questions, per-day volume, weak topics (topic name substring in question, no chunk coverage), citation coverage, feedback by topic |
| `GET /analytics/unanswered` | faculty/admin | `query_log.out_of_scope = true` |
| `GET /analytics/coverage` | faculty/admin | citation counts per source title |
| `GET /questions` | faculty/admin | full query log |
| `GET /analytics/report/{code}` | faculty/admin | combined JSON download |
| `GET /analytics/gaps` | student | Bloom gap detection |
| `GET /courses/{code}/student-map` | student | topic mastery (max across Bloom), status, ZPD next candidates with fallback |

## 12. Endpoint map (grouped)

| Group | Routes |
|---|---|
| Auth | `POST /auth/register` (off by default), `POST /auth/login` |
| Users | `GET/PUT /users/me` |
| Admin | `GET/POST /admin/users`, `PATCH /admin/users/{id}`, `GET/PUT /admin/users/{id}/courses`, `GET /admin/metrics`, `GET /admin/stats` |
| Courses | `GET/POST /courses`, `GET/PUT/DELETE /courses/{code}`, `GET /curriculum`, `GET /curriculum/topics`, `GET /courses/{code}/topics`, `GET /courses/{code}/student-map` |
| Ingestion | `POST /ingest`, `POST /curriculum`, `DELETE /materials/{code}`, `DELETE /curriculum/{code}` |
| Chat | `WS /query/ws`, `GET/POST /chat-sessions`, `DELETE /chat-sessions/{id}`, `GET/POST/DELETE /chat-history`, `POST /chat/message/{id}/feedback`, `POST /chat/feedback` |
| Query extras | `GET /health`, `GET /stats`, `GET /chunks` |
| Quiz | `POST /quiz`, `POST /quiz/save`, `GET /quiz/saved`, `DELETE /quiz/saved/{id}` |
| Flashcards | `POST /flashcards`, `POST /flashcards/save`, `GET /flashcards/saved`, `POST /flashcards/saved/{id}/record`, `DELETE /flashcards/saved/{id}` |
| Paper | `POST /generate-paper`, `POST /export-paper` |
| Images | `POST /chat-images`, `GET /chat-images/{session}/{file}` |
| Tasks | `GET /tasks/{id}`, `DELETE /tasks/{id}`, `POST /scheduler/run` |
| Ops | `GET /healthz`, `GET /pdfs/{course}/{file}` |

## 13. Config reference (key defaults)

| Variable | Default | Effect |
|---|---|---|
| `LLM_PROVIDER` | `gemini` | chat backend (`gemini`/`openrouter`/`self_hosted`) |
| `EMBEDDING_PROVIDER` | `openrouter` | embeddings backend |
| `EMBEDDING_DIM` | `0` | 0 = probe provider at startup |
| `RAG_TOP_K` | `5` | retrieval depth |
| `RAG_MIN_SIMILARITY` | `0.4` | cosine floor |
| `RRF_K` | `60` | fusion constant |
| `HNSW_EF_SEARCH` | `40` | HNSW search breadth |
| `CHUNK_SIZE` / `CHUNK_OVERLAP_TOKENS` | `512` / `64` | chunking |
| `GATEKEEPER_ENABLED` | `false` | scope check (unused downstream) |
| `QUERY_ENHANCER_ENABLED` | `true` | 3-query expansion |
| `BLOOM_VALIDATION_ENABLED` | `false` | quiz Bloom reclassification |
| `RERANK_ENABLED` | `false` | Qwen3-VL rerank |
| `MAX_HISTORY_TURNS` | `8` | prompt history |
| `ALLOW_SELF_REGISTRATION` | `false` | public signup |
| `JWT_EXPIRE_MINUTES` | `1440` | token lifetime |
| `MASTERY_THRESHOLD` | `0.7` | mastered/gap threshold |
| `RATE_LIMIT_STORAGE_URI` | unset | Redis in prod, memory in dev |

## 14. Completeness matrix

| Capability | Status | Evidence / caveat |
|---|---|---|
| Auth, JWT, RBAC, course access | Complete | `auth.py`, middleware, `ensure_course_access` |
| Course CRUD + enrollment | Complete | `courses.py`, admin router |
| PDF text ingestion | Complete | hash dedupe, topic chunking, coverage |
| Image ingestion | Complete | magic filter, multimodal embed optional |
| Curriculum + topics | Complete | LLM extraction + backfill heuristic |
| Hybrid retrieval | Complete | vector + BM25 + curriculum + images, RRF |
| Query enhancement | On by default | 3 queries, failure-safe |
| Reranking | Implemented, off | needs `RERANK_URL` |
| Gatekeeper | Implemented, off **and unused** | decision computed then discarded (`query_engine.py:272`) |
| Streaming chat, history, regenerate | Complete | WS protocol |
| Citations | Post-hoc only | strict helpers unwired |
| Verifier | Advisory | fail-open, warning appended |
| Quiz / flashcards | Complete | correctness client-trusted; Bloom validation off |
| Paper generation/export | Complete | blueprint validation, 500-mark cap |
| Mastery tracking | Basic | fixed λ; chat feedback writes degenerate bucket |
| Gap detection | Implemented, not wired into chat | endpoint only |
| Spaced repetition | SM-2 fallback | FSRS not installed |
| Analytics | Basic | substring weak-topic heuristic |
| Admin, metrics, task status | Complete | in-process metrics |
| Rate limiting | Global 60/min/IP | no per-route limits; not WS |
| Eval harness | Missing | no golden set or metrics |
| Leakage/equity instrumentation | Missing | none in code |
| Per-student forgetting params | Missing | global λ only |

## 15. Honest gaps and risks

1. **Gatekeeper is dead signal**: computed and logged, never used to refuse (`query_engine.py:272-275`); `out_of_scope` logging checks a refusal phrase the pipeline never emits.
2. **Verifier fails open**: provider errors return valid=True (`verifier.py:64-67`); invalid answers still shown.
3. **Citation strictness unwired**: `remove_uncited_claims` and `validate_citations` have no callers outside `citation.py`.
4. **Trust boundary**: quiz `is_correct` comes from the client at save time; chat feedback records mastery at `bloom=0`, `topic="general"` (`routers/query.py:61-62`), polluting the course-average mastery used by the tutor.
5. **Mastery aggregation**: `get_course_mastery` averages every bucket including the degenerate one; student map takes max across Bloom levels (overstates partial mastery, acknowledged in code).
6. **Analytics heuristics**: weak topics = topic-name substring in question text; no per-topic Bloom analytics.
7. **Security edges**: `/pdfs/*` requires login but not course access; `/chat-images/*` GET needs a short-lived signed URL (#116); login has no dedicated rate limit beyond 60/min/IP.
8. **Operational**: single DB connection singleton; schema changes are manual `DEFINE`s; check-then-act mastery updates serialized only in quiz save; Celery tasks each block a worker process via a shared loop; no pagination on admin/log listings.
9. **Research blockers**: no eval set, no annotation protocol, no leakage/equity instrumentation, no per-student forgetting parameters — the contributions in `docs/RESEARCH_BRIEF.md` have hooks but no implementation.
