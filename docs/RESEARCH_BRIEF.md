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
