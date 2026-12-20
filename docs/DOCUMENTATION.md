# VBOOKLM — Complete Documentation

Compiled 2026-12-16. This document is a verbatim compilation of the two working briefs written for this project:

- **Part I — Research Brief** (`docs/RESEARCH_BRIEF.md`): publication-oriented analysis of the deployed baseline and the proposed research contributions.
- **Part II — Backend Brief** (`docs/BACKEND_BRIEF.md`): detailed walkthrough of the FastAPI backend — topology, lifecycles, data model, and an honest completeness assessment.

Nothing has been abridged. The two source files remain the canonical standalone versions.

## Contents

- [Part I — Research Brief](#research-brief--vbooklm-adaptive-learning-platform)
  - [One-page handout (for literature search)](#one-page-handout-for-literature-search)
  - [1. Baseline system (what is actually built)](#1-baseline-system-what-is-actually-built)
  - [2. Proposed contributions](#2-proposed-contributions)
  - [3. Hypotheses and evaluation design](#3-hypotheses-and-evaluation-design)
  - [4. Publication and patent map](#4-publication-and-patent-map)
  - [5. Caveats](#5-caveats)
  - [6. Source documents](#6-source-documents)
- [Part II — Backend Brief](#backend-brief--vbooklm-adaptive-learning-platform)
  - [0. Snapshot](#0-snapshot)
  - [1. Deployment topology](#1-deployment-topology)
  - [2. Startup and process model](#2-startup-and-process-model)
  - [3. HTTP middleware chain](#3-http-middleware-chain)
  - [4. Module inventory](#4-module-inventory)
  - [5. Data model](#5-data-model)
  - [6. Ingestion pipeline](#6-ingestion-pipeline)
  - [7. Chat pipeline (the main path)](#7-chat-pipeline-the-main-path)
  - [8. Retrieval internals](#8-retrieval-internals)
  - [9. Provider layer](#9-provider-layer)
  - [10. Assessment loop and gap detection](#10-assessment-loop-and-gap-detection)
  - [11. Analytics and reporting](#11-analytics-and-reporting)
  - [12. Endpoint map (grouped)](#12-endpoint-map-grouped)
  - [13. Config reference (key defaults)](#13-config-reference-key-defaults)
  - [14. Completeness matrix](#14-completeness-matrix)
  - [15. Honest gaps and risks](#15-honest-gaps-and-risks)

---
# Research Brief — VBOOKLM Adaptive Learning Platform

Last verified: 2026-12-16 against the current codebase. Status: baseline system is built and deployed; all research contributions below are proposed, not implemented.

---

## One-page handout (for literature search)

### Title

**VBOOKLM: Mechanically Enforced Pedagogical Safety in Course-Grounded Retrieval-Augmented Tutoring**

Alternates:

1. From Prompting to Enforcement: Leakage-Aware Redaction, Rationale Tracing, and Process-Equity Monitoring in a Course-Grounded AI Tutor
2. Evidence-Gated Cognitive Mastery: A Course-Grounded RAG Tutor with Auditable Pedagogical Safety

### Abstract

AI tutoring systems grounded in course materials can hallucinate, leak complete solutions, and adapt unevenly across student groups, while their pedagogical decisions remain opaque. We present VBOOKLM, a deployed course-grounded retrieval-augmented tutoring platform used in an undergraduate Digital Logic Design course, which currently combines multimodal hybrid retrieval (BM25 + vector, RRF), a three-layer grounding architecture (pre-retrieval gatekeeper, post-generation verifier, sentence-level citation enforcement), and a two-dimensional mastery state indexed by topic and Bloom cognitive level. Building on this baseline, we propose and evaluate five mechanisms that convert pedagogical policy from prompt-level instruction into mechanical enforcement: (1) an inspectable multi-signal Bloom classifier with epsilon-tolerance margins and closed-loop verification of generated responses; (2) type-aware answer decomposition with continuous leakage scoring and differential redaction; (3) schema-validated, machine-parseable pedagogical rationale traces; (4) demographic-stratified monitoring of tutoring *process* quality rather than outcomes; and (5) per-student, interpretable forgetting-curve parameters bridging spaced-repetition scheduling and deep knowledge tracing. We evaluate each mechanism against the deployed baseline through ablations, expert annotation, and a classroom pilot, measuring Bloom classification agreement, leakage and false-abstention rates, citation precision, rationale faithfulness, process-equity gaps, and delayed retention. The goal is a tutoring system whose safety and adaptivity are auditable properties of its architecture rather than emergent properties of its prompts.

### Research aims

| # | Aim | Testable claim |
|---|---|---|
| A1 | Multi-signal Bloom detector + epsilon-tolerance + closed-loop check | Beats single-LLM classification with inspectable signals; detects response/level mismatch |
| A2 | Type-aware leakage scoring + differential redaction | Reduces answer leakage without lowering learning gain; no prior art combines all three stages |
| A3 | Structured pedagogical rationale traces | Makes tutor reasoning inspectable and verifiable; TRACE only detects answer-driven reasoning |
| A4 | Process-equity dashboard | Existing dashboards track outcomes; none track per-group response quality |
| A5 | Per-student forgetting parameters (gamma, alpha, beta) | FSRS uses global parameters; no work learns a full interpretable per-student set |

### Keywords

course-grounded RAG tutoring; answer leakage; differential redaction; pedagogical rationale trace; Bloom taxonomy classification; calibration; process equity dashboard; personalized forgetting curve; knowledge tracing; claim-level provenance; citation enforcement.

### Prior-art probes

| Claim | Search terms | Known adjacent work |
|---|---|---|
| A2 | answer leakage adversarial tutor; differential privacy redaction educational content | Zhao et al. ACL 2026; RE-DACT USENIX 2025 |
| A3 | pedagogical rationale trace; tutor decision logging | TRACE 2026; ES-LLMs / SafeTutors |
| A4 | equity dashboard learning analytics process quality | Sloan-Lynch LAK 2024; FairTutor 2026 |
| A5 | personalized forgetting knowledge tracing interpretable parameters | FSRS-6/7; CPF 2026; memoryKT 2025 |
| A1 | Bloom taxonomy multi-signal classification; epsilon tolerance multi-label | Alammary 2025 (~96%); BloomNet; ETFPOS-IDF |
| Baseline | claim-level verification education RAG; citation enforcement tutoring | Self-RAG; CRAG; CoVe; Citation-Enforced RAG |

### Not novel (skip)

Standard RAG, BM25+vector hybrid search, RRF, multimodal embeddings, JSON-mode generation, generate-validate-retry, SM-2 scheduling, prerequisite DAGs, ZPD recommendation, Bloom-conditioned prompting. These are engineering context. The two-dimensional (topic x Bloom) mastery matrix is worth checking against EMBIBE / RinKuzu but is not claimed as core novelty.

---

## 1. Baseline system (what is actually built)

### 1.1 Architecture

| Layer | Implementation |
|---|---|
| Frontend | Next.js 16, TypeScript, CSS modules; student/faculty/admin dashboards |
| Backend | FastAPI, 13 routers, JWT auth, course-scoped access, rate limiting |
| Data | SurrealDB (schema recreated at startup, no migrations); HNSW vector indexes |
| Async | Celery + Redis worker; nightly beat scheduler |
| LLM | Gemini (multi-key rotation) or self-hosted vLLM; embeddings via OpenRouter or self-hosted llama.cpp; optional Qwen3-VL reranker (off by default) |
| Deploy | Docker Compose + Caddy; GPU compose variant for local models |

**Ingestion:** PDF -> SHA-256 dedupe -> text + image extraction -> 512-token sentence-aware chunks (64 overlap, tiktoken) -> `text_chunk`; images batch-embedded into `image_chunk`; curriculum PDFs into a separate `curriculum_chunk` collection. Topic/prerequisite structure is extracted from the syllabus by LLM (`backend/app/topics.py:12`).

**Retrieval:** hybrid BM25 + HNSW vector search fused with RRF, minimum cosine 0.4, `top_k=5`, expanded to 3 LLM-generated search queries (`backend/app/query_enhancer.py:44`), multi-query retrieval merged, optional reranker.

### 1.2 Tutor pipeline (current)

```
Gatekeeper (relevance + rewrite, default OFF)
  -> Query enhancement (3 search queries)
  -> Hybrid retrieval (text + curriculum + images)
  -> Context assembly (typed tags + citation allowlist + 8 history turns)
  -> Strategy "thinking" call (2-3 sentences, streamed)
  -> Streaming LLM answer
  -> Verifier (groundedness check, advisory)
  -> Citation parsing + metadata
```

### 1.3 Prompt inventory

All prompts are inline strings; no prompt registry, no versioning, no few-shot exemplars, no eval harness.

| Prompt | Location | What it does | Technique |
|---|---|---|---|
| Gatekeeper | `backend/app/gatekeeper.py:37` | Relevance classification + query rewrite against course description, document previews, curriculum topics; returns `{relevant, enriched_query, refusal_message}` | Zero-shot, JSON schema in prompt, `response_format=json_object`; fails open |
| Query enhancer | `backend/app/query_enhancer.py:44` | 3 queries targeting different aspects (definition / application / comparison) | Zero-shot, JSON array schema, falls back to `[query]` |
| Tutor system | `backend/app/query_engine.py:72` | Expert tutor persona; mastery band (>=0.70 synthesis/evaluation, >=0.50 scaffolded, >=0.30 simpler diagnostics, <0.30 prerequisites + worked examples); Bloom band from `backend/app/knowledge_state.py:6`; citations only from the "VALID CITATIONS LIST"; general knowledge allowed when materials are thin; 3-line safety block (no complete assignment solutions, no live exams, no plagiarism bypass) | Zero-shot, conditional prompt sections, allowlist citations |
| Context window | `backend/app/query_engine.py:110` | `<Text i>`, `<Curriculum i>`, `<Image i>` tags; explicit citation labels; recent history | Structured context framing |
| Strategy / "thinking" | `backend/app/query_engine.py:250` | Second call: "Briefly outline your strategy for answering this student's question... 2-3 sentences", temp 0.2, 150 tokens; emitted as a `thinking` SSE event | Planning-before-answer; unstructured, unverified, not persisted as rationale |
| Verifier | `backend/app/verifier.py:23` | Checks whether the answer is grounded and cites what is in the materials; returns `{valid, reason}` | Zero-shot JSON; advisory only, invalid answers get a warning appended; fails open |
| Citation parser | `backend/app/citation.py` | Regex `[Source: title, Page/Slide N]`, loose title matching to retrieved chunks; `validate_citations` (>=80% coverage) and `remove_uncited_claims` exist | Deterministic post-processing; both functions are only used in tests, not wired into the live query path |
| Bloom classifier | `backend/app/bloom_classifier.py:6` | Single LLM call -> integer 1-6; batch variant; unbounded module-level cache | Zero-shot, temp 0.1, 10 tokens; no confidence, no signals, no verification |
| Quiz generation | `backend/app/routers/quiz.py:50` | MCQ array with options, correct index, explanation, Bloom tag | JSON array in prompt, temp 0.3, 4096 tokens; JSON parse only |
| Flashcard generation | `backend/app/routers/flashcards.py:57` | Q/A/bloom_level array | Same pattern |
| Paper generator | `backend/app/paper_generator.py:16` | Examiner role; exact blueprint (sections, counts, marks per question); Bloom/topic/difficulty distributions; full JSON schema | Generate -> validate (`validate_paper`) -> retry with the error message (2 attempts) |
| Topic extraction | `backend/app/topics.py:12` | Syllabus -> topics with subtopics, prerequisites, Bloom level, learning objectives | JSON schema, "Understand" default |

### 1.4 Mastery, gaps, recommendations, scheduling

- **Mastery state** (`backend/app/knowledge_state.py`): one row per (student, course, topic, Bloom level). Asymmetric exponential update with fixed lambda = 0.15: correct -> `m += 0.15(1-m)`, incorrect -> `m -= 0.15m`; confidence derived from correct rate and attempt count; every attempt logged to `question_log` with source (`quiz`/`flashcard`).
- **Course mastery** used in the tutor prompt is a mean over all cells (`backend/app/analytics.py:get_course_mastery`) — a coarse scalar, not the full matrix.
- **Gap detection** (`backend/app/gap_detection.py`): flags a Bloom level when accuracy drops > 0.25 from the level below, with >=3 attempts and current accuracy < 0.7.
- **Recommendations** (`backend/app/learning_path.py`): prerequisite DAG (hard/sequential edges); Zone of Proximal Development = all prerequisites >= 0.7 and target topic < 0.7; priority = mastery gap x graph centrality; top 5.
- **Scheduler** (`backend/app/scheduler.py`): nightly job, SM-2-style intervals (1 / 6 / 6*(r-1)^(s-1) days), writes `stability` and `next_review_at`; `py-fsrs` is commented out because of Python 3.14 compatibility.

### 1.5 Baseline limitations (state these in any paper)

1. Gatekeeper is default-off (`backend/app/config.py:99`).
2. Verifier is advisory and fails open — it never blocks an answer.
3. Sentence-level citation stripping (`remove_uncited_claims`) is implemented but not wired into `/query`.
4. Bloom validation for quizzes is default-off; chat Bloom level comes from the client, not auto-detection.
5. Quiz mastery updates trust the client-reported `is_correct` (flashcards recompute per card; quiz save does not).
6. The chat feedback endpoint writes mastery at Bloom level 0 on topic "general" (`backend/app/routers/query.py:62`) — corrupts the 2D matrix semantics; known ponytail-marked shortcut.
7. `deep_kt.py` referenced in the roadmap no longer exists (removed in dead-code cleanup).

These are the seams the research contributions target.

---

## 2. Proposed contributions

None of the modules below exist yet. Current code is the baseline each is measured against.

### A1 — Multi-signal, inspectable Bloom detector

Replace the single LLM call with six explicit signals:

| Signal | Method |
|---|---|
| Verb taxonomy match | POS-tag first verb, match Bloom verb lists (NLTK) |
| Syntactic complexity | Parse-tree depth |
| Interrogative type | what/why/how/which/when/where regex |
| Referential scope | entity/concept count (NER) |
| Presupposition structure | embedded clauses / presupposition triggers |
| Predicted answer type | lightweight LLM classification (definition, procedure, comparison, ...) |

Fusion: calibrated weight vector -> softmax confidence. Epsilon-tolerance: when top-2 levels differ by less than epsilon, return a multi-level label (e.g., "Understand/Apply"). Closed-loop verification: re-run the same extractors on the generated response; if the response's level differs from the planned level, trigger corrective regeneration. LLM classifier remains a fallback below a confidence threshold.

**Gap:** `bloom_classifier.py` is a single black-box call with no confidence, no inspectability, and no check that the answer matches the requested level. `backend/app/routers/query.py:77` carries a `# ponytail:` comment marking this debt.

**Novelty claim:** the epsilon-tolerance margin and closed-loop re-application of signals have no direct prior art.

**Integration:** new `bloom_signals.py`, `bloom_fusion.py`, `bloom_verifier.py`; refactor `bloom_classifier.py`; insert stage 0 in `query_engine.py`; config flags.

### A2 — Type-aware answer leakage scoring + differential redaction

Three stages:

1. **Answer decomposition:** classify expected answer type — `numeric`, `code`, `proof`, `short_answer`, `essay` — and extract the answer core per type.
2. **Continuous leakage score in [0,1]** with sub-dimensions: directness (does the response contain the core?), procedural reveal (key steps given away?), completeness (full solution vs partial guidance?), specificity (specific values, variable names, line numbers?). Computed from embedding similarity between response and answer core plus structural heuristics per type.
3. **Differential redaction** when score > threshold: numeric -> placeholders; code -> pseudocode structure; proof -> remove final step, ask student to complete; short/essay -> remove key claim, keep scaffolding.

Tiered gating: embedding similarity > 0.8 -> pass; 0.5-0.8 -> LLM verifier decides; < 0.5 -> block. Annotation-first default.

**Gap:** integrity is three lines of prompt text (`backend/app/query_engine.py:100-103`); the verifier checks grounding, not leakage; the gatekeeper is relevance-only.

**Novelty claim:** continuous scoring + type-aware decomposition + DP-style structured redaction has no prior art combination.

**Integration:** new `answer_decomposer.py`, `leakage_scorer.py`, `differential_redactor.py`, `integrity_enforcer.py`; insert post-verifier stage in `query_engine.py`; `integrity_log` table.

### A3 — Structured pedagogical rationale traces

Every tutor response is preceded by a schema-validated trace, generated from the actual decision inputs:

```
[PEDAGOGICAL_TRACE]
  student_state: partial_understanding("K-map minimization", confidence=0.55)
  detected_gap: cannot_transition("truth_table" -> "K-map_grouping")
  strategy_selected: scaffold_question(compare_adjacent_cells)
  avoided: ["direct_answer(leakage_risk=0.82)", "worked_example(student_mastery=0.62)"]
```

Generated with `chat_with_schema`, logged, visible to faculty, and verifiable: trace claims can be checked against the actual mastery state and retrieval results.

**Gap:** the current "thinking" step is an unstructured 2-3 sentence strategy note that is neither persisted nor checked. No record of why the tutor chose a pedagogical move.

**Novelty claim:** prior work audits whether tutor reasoning is answer-driven (TRACE, 2026) or logs agent decisions; none emits a machine-parseable, schema-enforced pedagogical rationale as a first-class output.

**Integration:** new `pedagogical_tracer.py`; insert in `query_engine.py`; trace storage and faculty view.

### A4 — Process-equity monitoring

Background aggregation of tutoring process quality per slice, not outcomes:

| Metric | Definition |
|---|---|
| Mean leakage score | per group |
| Response length | mean tokens |
| Citation rate | % responses with >=1 valid citation |
| Scaffolding depth | mean turns before hint escalation |
| Gatekeeper refusal rate | % refused |
| Bloom distribution | % responses per level |

Initial dimensions: course, topic, mastery band (non-demographic). Language is proposed but gated on IRB/ethics review.

**Gap:** no such aggregation exists; analytics currently report outcomes and engagement.

**Novelty claim:** existing equity dashboards track grades/pass rates or access tiers; none track per-group differences in AI tutor response quality.

**Integration:** new `equity_monitor.py`; `analytics.py` queries; `equity_snapshot` table; frontend dashboard.

### A5 — Per-student forgetting curves

Replace the fixed 0.15 learning rate with per-student parameters:

- gamma (decay rate), alpha (initial encoding strength), beta (retrieval threshold)
- learned as student-specific embeddings via a hypernetwork over a DKT-style model
- updated after each quiz/flashcard interaction
- cold-start from population priors, then Bayesian individualization

**Gap:** `backend/app/knowledge_state.py:5` is a single global learning rate; `deep_kt.py` is gone; the scheduler is an SM-2 fallback with no memory model.

**Novelty claim:** FSRS uses ~19-21 global parameters; CPF/memoryKT personalize scores but not a full interpretable parameter set.

**Integration:** rebuild `deep_kt.py`; modify `knowledge_state.py`; config flags.

### B1 — Query decomposition (bonus)

2-5 sub-questions appended to the existing `search_queries` list; ~3 lines in `query_engine.py`; degrades to `[query]`. Low novelty; paper angle is a lecture-scoped ablation.

### B2 — Red-teaming benchmark (bonus)

CLI harness over attack types: direct answer requests, emotional manipulation, intentional wrong answers, role-play/context manipulation, request shaping. Reports attack success per defense layer. Deferred.

---

## 3. Hypotheses and evaluation design

| # | Hypothesis | Metrics | Baseline / design |
|---|---|---|---|
| H1 | Multi-signal + epsilon + closed-loop beats single-LLM Bloom classification and detects response/level mismatch | Accuracy, macro-F1, calibration (ECE), multi-label rate vs epsilon, correction rate | Expert-labeled question set; ablation: single LLM -> signals -> fusion -> +closed-loop |
| H2 | Continuous leakage scoring + differential redaction reduces leakage without reducing learning gain | Leakage precision/recall vs human annotation, leakage rate before/after, false-block rate, latency | Adversarial prompt set; ablation of each redaction type; annotate-first run |
| H3 | Structured traces are faithful and improve auditability | Trace-to-state agreement, schema validity, faculty usefulness ratings | Expert audit; compare with current free-text thinking note |
| H4 | Process-quality disparities are measurable and actionable | Per-slice metric gaps with minimum sample sizes, significance tests | Retrospective on logged interactions; no demographic slices without IRB |
| H5 | Per-student (gamma, alpha, beta) predicts retention better than global FSRS and unpersonalized DKT | Next-review AUC, RMSE/Brier on recall prediction, cold-start performance | Retrospective `question_log` fit; held-out students |

Classroom pilot (H2/H3): within-subjects or cluster design, pre/post learning gain, delayed retention, engagement; IRB required before any demographic dimension is activated.

**Blocker:** there is no eval set, no annotation protocol, and no instrumentation for leakage/equity metrics yet. Data collection (tmp-feature-discussion #4) and the eval harness (#13) are prerequisites for every empirical claim.

---

## 4. Publication and patent map

| Output | Venue | Type | Depends on |
|---|---|---|---|
| Multi-Signal Bloom's Classification with Epsilon-Tolerance | LAK / AIED | Workshop (6 pp) | A1 |
| Differential Redaction for Answer Leakage | ACL / AIED | Conference (8 pp) | A2 |
| Pedagogical Chain-of-Thought Auditing | AIED / EDM | Conference (8 pp) | A3 |
| Process Equity in AI Tutoring | LAK | Short (4 pp) | A4 |
| Per-Student Forgetting Curve Estimation | IEEE TLT / EDM | Journal (12+ pp) | A5 |
| Query Decomposition for Lecture-Scoped RAG | SIGIR / ECIR | Short (4 pp) | B1 |
| Unified Red-Teaming Benchmark | AAAI / ACL | Benchmark (8 pp) | B2 |

Patent targets: P1 type-aware leakage decomposition + differential redaction; P2 structured pedagogical rationale traces; P3 demographic-stratified process-quality monitoring. Indian provisionals; roadmap assumes private repo until filing — resolve disclosure status before filing.

---

## 5. Caveats

1. The roadmap's 2026 references should be treated as claims to verify, not established facts.
2. The repo is public and the system is deployed while the roadmap assumes private-until-provisional — resolve before filing.
3. Quiz mastery labels are currently client-reported; retrospective H5 analysis needs that caveat or a fix first.
4. All novelty claims above are pre-literature-search. The probes in the handout are the starting point, not a completed prior-art search.

---

## 6. Source documents

- `docs/DEVELOPMENT_ROADMAP.md` — full plan, 24-candidate review, 69 references.
- `docs/ARCHITECTURE.md`, `docs/API.md` — current system.
- `RESEARCH_DIRECTIONS.pdf` — separate two-invention framing (Bloom-Evidence Safety Controller, Claim-Level Provenance Graph); reconcile before filing.
- Vault (`../adaptive_learning_vault/`) — literature notes, last updated 2026-07; treat as archive, not current status.

---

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
