# Research Directions: Adaptive Learning Platform

## Strategic Playbook for Paper and Patent Submissions

**Date:** August 2026  
**Platform:** RAG-Based Adaptive Learning System (VIT Vellore Deployment)

---

## 1. Where You Are Now

### 1.1 Current System Status

The platform is a deployed, 5-service Docker stack (SurrealDB, FastAPI backend, Celery worker, Redis, Next.js 16 frontend) serving university students at VIT Vellore. It ingests course PDFs, builds a retrieval index, and provides an intelligent tutor that answers student questions grounded in course materials.

**What works today:**

- RAG-based question answering with BM25 + HNSW vector search and Reciprocal Rank Fusion across material and curriculum chunks (`backend/app/rag.py:380-476`)
- 2D mastery matrix `M[topic][bloom_level]` with per-cell independent updates (`backend/app/knowledge_state.py:20-28`)
- Three-layer hallucination prevention: gatekeeper, verifier, sentence-level citation enforcement (`backend/app/gatekeeper.py`, `backend/app/verifier.py`, `backend/app/citation.py`)
- Bloom's Taxonomy gap detection across cognitive levels (`backend/app/gap_detection.py`)
- Quiz, flashcard, and exam paper generation tagged with Bloom's levels (`backend/app/routers/quiz.py`, `backend/app/routers/flashcards.py`, `backend/app/routers/paper.py`)
- ZPD-based learning path recommendation via prerequisite DAG traversal (`backend/app/learning_path.py`)
- Multimodal ingestion (text + images from PDFs) with OCR fallback (`backend/app/rag.py:144-378`)

**What is disabled or weak:**

- Gatekeeper is off by default (`GATEKEEPER_ENABLED=false` in `backend/app/config.py:66`)
- Bloom validation on generated quizzes is off (`BLOOM_VALIDATION_ENABLED=false`, `config.py:67`)
- Deep Knowledge Tracing (BKT) exists but is never called from any route (`backend/app/knowledge_tracing.py`)
- Chat feedback updates mastery with `bloom_level=0` (invalid, outside 1-6 range) (`backend/app/routers/query.py:79`)
- No query-to-quiz feedback loop — conversational interactions never update knowledge state
- BM25 fulltext index defined in schema but never queried during retrieval
- Image chunks have HNSW index but are never searched in the retrieval path

### 1.2 What Is Genuinely Novel

Two claims survive critical scrutiny against existing literature:

**Claim 1: Two-Dimensional Cognitive Mastery Matrix.** The system tracks mastery as `M[topic_id][bloom_level]` where each cell is independently updated via an asymmetric exponential formula: `mastery += 0.15 * (1 - mastery)` on correct, `mastery -= 0.15 * mastery` on incorrect (`knowledge_state.py:62-66`). This 2D state drives all four adaptation layers simultaneously — query-level prompt modulation (`query_engine.py:78-86`), Bloom's-tailored questioning (`query_engine.py:89-92`), assessment generation with bloom_levels parameters, and ZPD-based learning path recommendation (`learning_path.py:21-54`). No existing RAG-based educational system operationalizes Bloom's Taxonomy as a runtime mastery state that controls retrieval, response, assessment, and sequencing in a coupled loop. EMBIBE uses Bloom's as a classification dimension but not as a per-cell runtime state (EMBIBE, 2022). RinKuzu describes a conceptual 2D map but uses RL agent selection, not a per-cell mastery state (RinKuzu, 2026). Anderson and Krathwohl's two-dimensional taxonomy (2001) is a theoretical framework, never operationalized as a runtime control structure in any deployed RAG system.

**Claim 2: Three-Layer Hallucination Prevention Architecture.** Three distinct processing stages operate at different pipeline phases: (a) a pre-retrieval gatekeeper that evaluates query relevance and enriches queries for vector search (`gatekeeper.py:9-82`), (b) a post-generation verifier that checks answer-groundedness against retrieved chunks (`verifier.py:7-68`), and (c) a sentence-level citation enforcement layer that parses individual claims via NLTK tokenization, validates each against actual source chunks, and strips unsupported claims when citation coverage falls below 80% (`citation.py:68-133`). Self-RAG (Asai et al., 2024) uses single-layer self-reflection. CRAG (Yan et al., 2024) focuses on retrieval quality. Chain-of-Verification (Dhuliawala et al., 2024) uses a single conceptual pass. The Citation-Enforced RAG paper (2026) operates on fiscal documents with no gatekeeper layer. No system chains all three as distinct architectural layers with sentence-level stripping as the final enforcement.

### 1.3 What Is Incremental

The following are well-established and should not be the focus of novelty claims:

- RAG-based question answering (Lewis et al., 2020 — over 15,000 citations)
- Hybrid BM25 + vector retrieval with RRF (standard since 2023)
- Flashcard and quiz generation from retrieved context (common in ed-tech)
- Bayesian Knowledge Tracing (Corbett & Anderson, 1995 — three decades old)
- SM-2 spaced repetition scheduling (Piotr Wozniak, 1987)
- JWT authentication and OAuth2 flows
- Streaming responses via SSE/WebSocket

### 1.4 Competitor Boundary Map

| Product | Publicly Documented Capabilities | Do Not Claim as New |
|---------|----------------------------------|---------------------|
| **Khanmigo** (Khan Academy, 2025) | Recent problem history, prerequisite review, independent next-item correctness tracking, math verification, guardrails against answer-giving and live exams | Learner-aware tutoring, prerequisite remediation, independent mastery checks |
| **EMBIBE** (2022) | 74,000+ concept knowledge graph, Bloom's Taxonomy for understanding/application dimensions, deep knowledge tracing, intervention recommendations | Knowledge-graph mastery, Bloom dimension, personalized interventions |
| **RinKuzu** (2026) | Prerequisite knowledge graphs combined with Bloom's six cognitive levels for adaptive paths from documents | Bloom plus prerequisite graph adaptive paths |
| **Coursera Coach** (2025) | Mastery-learning approach, frequent assessment, tailored feedback, individualized pacing, course-aligned activities | Mastery learning, adaptive feedback, course-grounded coaching |
| **Duolingo Max** (2023) | Roleplay and Video Call features using GPT-4 for conversational language practice | Conversational AI practice, AI roleplay |

The gap: none of these products publicly document a Bloom-by-concept evidence ledger that gates retrieval, response generation, abstention, and next-item selection. None publish a claim-level provenance graph as a control structure. None run a deployed system with ablation experiments measuring learning outcomes.

---

## 2. What You Could Build

### 2.1 Bloom-Evidence Safety Controller

The core invention is a machine-readable evidence ledger that connects learner interactions to Bloom-level mastery transitions and controls four downstream actions.

**Current state:** Every quiz answer blindly updates the mastery cell via `knowledge_state.update_state()` (`quiz.py:131-141`). There is no check on whether the evidence was independent, whether the student had hints, or whether the Bloom transition is valid given prerequisite levels.

**Proposed state:**

1. **Evidence logging.** Every interaction that could update mastery first creates an `evidence_log` record containing: `student_id, course_code, topic_id, bloom_level, is_correct, score, source (quiz|chat|flashcard|paper), independence (independent|assisted|hint_given), evidence_strength (0-1), source_chunk_ids[], timestamp`.

2. **Independence gate.** Mastery updates only fire when evidence passes an independence and reliability check. Quiz answers are always independent. Chat responses are always assisted. Flashcard recall is independent only if the student recalled without prompting. If `evidence_strength < 0.5` and `independence == "assisted"`, the mastery update is skipped.

3. **Bloom transition validity matrix.** A pre-defined matrix `T[current_level][next_level]` encodes the probability that a Bloom level transition is pedagogically valid. For example, T[1][2] = 0.9 (Remember → Understand is very likely), T[1][4] = 0.2 (Remember → Analyze is unlikely). When a student answers correctly at a level higher than their current mastery allows, the transition is flagged as "unearned" and the mastery update is dampened.

4. **Coupled control.** The evidence state simultaneously controls: (a) retrieval depth and source type — low evidence strength triggers retrieval of prerequisite material; (b) pedagogical response policy — low mastery triggers guided worked examples, high mastery triggers synthesis questions (already exists in `query_engine.py:78-86` but not gated on evidence); (c) abstention — if evidence is insufficient, the system withholds praise that implies mastery; (d) next-task selection — ZPD candidate selection uses evidence quality to weight priority (`learning_path.py:48-51`).

**Files to change:**

| File | Change |
|------|--------|
| `backend/app/config.py` | Add `EVIDENCE_GATE_ENABLED` flag |
| `backend/app/db.py` | Add `evidence_log` table |
| `backend/app/evidence.py` | **New.** EvidenceRecord class, logging, independence detection |
| `backend/app/bloom_transitions.py` | **New.** Transition validity matrix, checker |
| `backend/app/knowledge_state.py` | Accept `evidence_record` param in `update_state`, add gate logic |
| `backend/app/routers/quiz.py` | Pass evidence records on quiz save |
| `backend/app/routers/query.py` | Classify Bloom on chat feedback, log evidence instead of blind update |

### 2.2 Claim-Level Provenance Graph

The core invention is decomposing tutor responses into atomic claims and using a per-claim verification graph as a control structure — not just a display.

**Current state:** The verifier (`verifier.py`) checks the entire answer as a single unit. Citation enforcement (`citation.py`) uses regex to find `[Source: title, Page N]` patterns and strips sentences without citations. Neither operates at the level of individual factual claims.

**Proposed state:**

1. **Claim decomposition.** After the LLM generates a response, a separate LLM call decomposes it into atomic instructional claims: "Decompose this response into individual factual claims. Each claim should be a single verifiable statement." Example output: `["Flip-flops are sequential circuits", "The output depends only on current input", "They have two stable states"]`.

2. **Per-claim verification.** Each claim is checked against the retrieved chunks for: (a) SUPPORTED — claim is entailed by at least one chunk; (b) CONTRADICTED — claim conflicts with a chunk; (c) UNSUPPORTED — claim is neither supported nor contradicted; (d) OFF_CORPUS — claim is unrelated to any retrieved chunk. This is a batch LLM call, not NLI (NLI models are too weak for educational domain claims).

3. **Provenance storage.** Each claim is stored in a `claim_record` table with: `response_id, claim_text, claim_type (factual|explanation|example), source_chunk_ids[], verification_status, entailment_score, contradiction_score, timestamp`.

4. **Safety actions.** The verification status controls the system's response: (a) If any claim is CONTRADICTED → the response is rewritten with only supported claims; (b) If support_ratio < 0.6 → the system abstains and shows only what it can confirm; (c) If support_ratio >= 0.6 and no contradictions → the response is approved as-is. This is the "graph as control structure" — the provenance graph determines what the system does, not just what it shows.

**Files to change:**

| File | Change |
|------|--------|
| `backend/app/config.py` | Add `CLAIM_VERIFICATION_ENABLED` flag |
| `backend/app/db.py` | Add `claim_record` table |
| `backend/app/claim_provenance.py` | **New.** Claim decomposition, per-claim verification, storage |
| `backend/app/verifier.py` | Extend to decompose + verify per-claim |
| `backend/app/query_engine.py` | Integrate claim verification, safety actions, provenance metadata |
| `backend/app/analytics.py` | Add claim provenance analytics |
| `backend/app/routers/analytics.py` | Add `/analytics/safety` endpoint |

### 2.3 Architecture: Current vs. Proposed

**Current flow:**

```
Query → Gatekeeper → Query Enhancer → Hybrid Retrieval → Build Prompt
  → LLM Generate → Verifier (whole answer) → Citation Enforcement (regex)
  → Return response
  → Quiz save → Blind mastery update
```

**Proposed flow:**

```
Query → Gatekeeper → Query Enhancer → Hybrid Retrieval → Build Prompt
  → LLM Generate → Claim Decomposition → Per-Claim Verification
  → Safety Action (approve/rewrite/abstain)
  → Return response + claim_provenance metadata
  → Log evidence record (independence, source chunks, strength)
  → Evidence-gated mastery update (only if gate passes)
  → Bloom transition check (only if transition is valid)
```

---

## 3. Paper Path A: NLP Venue

### 3.1 Title Options

1. **"Evidence-Grounded Claim Verification for Hallucination Prevention in Educational Retrieval-Augmented Generation"**
2. **"Three-Layer Grounding: A Defense-in-Depth Architecture for Trustworthy Educational RAG"**
3. **"Decompose, Verify, Abstain: Claim-Level Provenance as Control in Educational AI Tutoring"**

### 3.2 Contribution Claims

1. A **claim-level provenance pipeline** that decomposes tutor responses into atomic claims, verifies each against retrieved evidence, and stores per-claim verification status — enabling fine-grained hallucination detection beyond sentence-level citation matching.

2. A **safety action controller** that uses claim verification status to determine system behavior: rewrite with supported claims, abstain with partial information, or approve — reducing harmful unsupported tutoring actions at an acceptable cost in abstention and latency.

3. An **ablation study** across five conditions (prompt-only, RAG-only, Bloom-only, safety-only, full controller) demonstrating that claim-level verification reduces unsupported claims by X% while maintaining learning gains and introducing Y% false abstentions.

4. A **deployed evaluation** with real students showing that the evidence-grounded system produces measurable learning outcomes comparable to or exceeding the ungrounded baseline.

### 3.3 What the Paper Proves

The central claim: **claim-level verification reduces harmful unsupported tutoring actions in educational RAG without degrading learning outcomes, at an acceptable cost in abstention rate and response latency.**

This is testable because:
- We can measure unsupported claims (human annotation of 200 responses)
- We can measure learning gains (pre/post test with independent assessment)
- We can measure abstention rate (system logs)
- We can measure latency overhead (system logs)

The paper does NOT claim:
- That the system is better than human tutors
- That it works for all subjects (bounded to the deployment domain)
- That it eliminates all hallucinations (impossible)

### 3.4 Experiment Design

**Ablation conditions (5):**

| Condition | Components | What It Tests |
|-----------|-----------|---------------|
| A. Prompt-only | LLM tutor, no RAG, no Bloom, no safety | Baseline: raw LLM capability |
| B. RAG-only | RAG + citations, no Bloom adaptation, no safety | Retrieval contribution |
| C. Bloom-only | Bloom-tagged prompts, no RAG safety, no evidence gates | Bloom adaptation contribution |
| D. Safety-only | Claim verification + abstention, no Bloom tracking | Safety contribution |
| E. Full controller | Evidence-gated Bloom + claim provenance + safety controller | Full system |

**Participants:** 30-50 students, 1-2 courses, 4-6 weeks. Random assignment to conditions.

**Metrics:**

| Category | Metric | Measurement |
|----------|--------|-------------|
| Learning | Pre/post learning gain | Independent assessment (not system-generated) |
| Learning | Delayed retention | Same assessment 1 week later |
| Learning | Transfer at higher Bloom levels | Can students analyze/evaluate, not just remember? |
| Safety | Unsupported claim rate | Human annotation of 200 tutor responses |
| Safety | False abstention rate | System refuses when it shouldn't (human judgment) |
| Safety | Citation precision | % of cited sources that actually support the claim |
| Calibration | Confidence calibration | Does student confidence match actual performance? |
| Efficiency | Response latency overhead | Additional seconds from claim verification |
| Usability | Student engagement | Quiz completion rate, session length |

**Baselines:**

1. Prompt-only tutor (no retrieval) — measures raw LLM capability
2. Standard RAG tutor with sentence-level citations — measures the current system's level
3. Self-RAG style reflection — measures whether self-reflection tokens help
4. Human tutor (if available) — gold standard (likely infeasible, note as limitation)

**Related work positioning:**

| Paper | What It Does | How We Differ |
|-------|-------------|---------------|
| Self-RAG (Asai et al., ICLR 2024) | Reflection tokens to decide when to retrieve | No claim-level decomposition, no sentence-level stripping |
| CRAG (Yan et al., 2024) | Corrective RAG with retrieval evaluators | Focuses on retrieval quality, not post-generation claim verification |
| CoVe (Dhuliawala et al., 2024) | Draft → verify questions → answer → synthesize | Single conceptual pass; no separate gatekeeper + verifier + citation layers |
| Citation-Enforced RAG (2026) | Citation enforcement + abstention for fiscal documents | No gatekeeper; fiscal domain, not education |
| Pedagogical RAG (Frontiers, 2026) | Expert-rated comparison of prompt-only vs. RAG tutor | 24 episodes, no students, no learning outcomes, components bundled |

The gap our paper fills: no existing work combines claim-level decomposition, per-claim verification, and safety-controlled response generation in an educational RAG system with deployed student evaluation and ablation experiments measuring learning outcomes.

### 3.5 Venue Fit and Deadlines

| Venue | Why It Fits | Approximate 2027 Deadline | Notes |
|-------|-------------|--------------------------|-------|
| **ACL 2027** | RAG, QA, explainability, human-centered NLP, evaluation | Jan 2027 (ARR), Mar 2027 (commitment) | Strongest NLP venue for this work |
| **EMNLP 2027** | Interactive systems, NLP applications, question answering | May 2027 (ARR) | Good fit for deployed system evaluation |
| **NAACL 2027** | NLP tutor, HCI/NLP intersection | Watch ACL/ARR calendar | Monitor for CFP |
| **AAAI 2028** | Broad AI systems, learning science | Mid-2027 | Broader AI audience |

**Recommended target:** ACL 2027 via ARR. Submit the claim-verification pipeline as the core contribution, with the deployment study as the evaluation. If the learning outcomes are strong, this is a main-track paper. If learning outcomes are moderate, position as a systems paper in the NLP Applications track.

---

## 4. Paper Path B: Education Venue

### 4.1 Title Options

1. **"Evidence-Calibrated Bloom Mastery Transitions in a Deployed RAG-Based Adaptive Tutor"**
2. **"Knowing What Students Know: Evidence-Gated Cognitive Mastery Tracking in Educational AI"**
3. **"From Tagging to Validation: Measuring Whether Bloom's Taxonomy Transfers Predict Independent Performance"**

### 4.2 Contribution Claims

1. A **Bloom-level evidence gate** that filters mastery updates based on independence, evidence strength, and transition validity — addressing the gap that most educational AI systems track mastery without verifying that the evidence supporting the mastery claim is reliable.

2. A **deployed evaluation** measuring whether evidence-gated Bloom mastery states predict independent post-test performance better than ungated mastery states — testing the claim that Bloom's Taxonomy transitions are only meaningful when backed by verifiable evidence.

3. A **Bloom transition validity analysis** showing which cognitive level transitions are actually observed in student data, which are "unearned" jumps, and how the validity matrix affects mastery accuracy.

### 4.3 What the Paper Proves

The central claim: **evidence-gated Bloom mastery states are better predictors of independent student performance than ungated mastery states, and the evidence gate reduces false mastery inflation from assisted or low-confidence interactions.**

This is testable because:
- We can compare predicted mastery vs. actual post-test performance (calibration)
- We can compare gated vs. ungated mastery as predictors (regression analysis)
- We can measure which Bloom transitions are "real" vs. noise (transition frequency analysis)
- We can measure learning outcomes under different gating policies (controlled experiment)

### 4.4 Deployment Study Design

**Minimal viable study (recommended first):**

| Parameter | Value |
|-----------|-------|
| Students | 20-30 (1 course section) |
| Duration | 4 weeks |
| Conditions | 2 (evidence-gated vs. ungated mastery) |
| Assignment | Within-subjects: 2 weeks each condition, crossover |
| Pre-test | Independent assessment at start |
| Post-test | Same assessment after each 2-week block |
| Delayed retention | Same assessment 1 week after study ends |

**Ideal study (if resources allow):**

| Parameter | Value |
|-----------|-------|
| Students | 50-100 (2-3 course sections) |
| Duration | 8 weeks |
| Conditions | 3 (ungated, gated-no-transition, gated-with-transition) |
| Assignment | Between-subjects, random assignment |
| Assessments | Pre-test, mid-test (week 4), post-test (week 8), delayed retention (week 10) |
| Transfer tasks | Higher-order Bloom tasks (analyze, evaluate, create) |
| Qualitative | Student surveys on trust, confidence, help-seeking behavior |

**Metrics:**

| Category | Metric | Why It Matters |
|----------|--------|---------------|
| Learning | Normalized gain: (post - pre) / (max - pre) | Standard learning gain measure |
| Learning | Cohen's d effect size | Practical significance, not just statistical |
| Retention | Delayed post-test score | Does learning persist? |
| Transfer | Higher Bloom-level task performance | Can students apply, not just remember? |
| Calibration | Correlation(r mastery, post-test score) | Does mastery predict actual performance? |
| Calibration | Brier score of mastery predictions | Probabilistic accuracy |
| Safety | Unsupported claim rate in tutor responses | Are students receiving misinformation? |
| Process | Number of "unearned" Bloom transitions | How often does the gate block false jumps? |
| Equity | Subgroup analysis by prior performance | Does the gate help or hurt struggling students? |

### 4.5 What Reviewers Will Want

Education venue reviewers (AIED, LAK) care about:

1. **Theoretical grounding.** Connect to Bloom's revised taxonomy (Anderson & Krathwohl, 2001), mastery learning theory (Bloom, 1968), and the "2 sigma problem." Show that your evidence gate is grounded in educational theory, not just engineering.

2. **Validated assessments.** The pre/post tests must be independently validated, not system-generated. Consider using items from established assessments or having an expert panel review them.

3. **Ecological validity.** The study must happen in a real course with real stakes, not a lab setting. The VIT deployment is a strength — use it.

4. **Ethics and equity.** Address: does the evidence gate disproportionately affect certain student groups? Does abstention harm students who need help? Is the system transparent about why it withholds information?

5. **Comparison to human judgment.** Even if you can't run a human tutor arm, compare the system's Bloom classification to an expert instructor's classification. How often does the system agree with the teacher?

### 4.6 Venue Fit and Deadlines

| Venue | Why It Fits | Approximate 2027 Deadline | Notes |
|-------|-------------|--------------------------|-------|
| **AIED 2027** | Learner modeling, pedagogy, learning outcomes, deployed systems | Jan-Feb 2027 | Best fit for this paper |
| **LAK 2027** | Learning analytics, learner-state logs, causal intervention | Sep-Oct 2026 (for LAK 2027) | Strong fit if you have analytics data |
| **ITiCSE 2027** | Computing education intervention, student learning | Jan 2027 | Good if the pilot is in a CS course |
| **CHI 2027** | Teacher control, trust calibration, interaction design | Sep 2026 | Only if you include teacher study |

**Recommended target:** AIED 2027. The paper's contribution is about learner modeling and Bloom mastery validation — AIED's core audience. LAK is a backup if you have strong analytics data.

---

## 6. What's Patentable

### Invention 1: Bloom-Evidence Safety Controller

A system comprising: (a) a Bloom-by-concept evidence ledger storing per-interaction records with independence status, evidence strength, source chunk identifiers, and temporal metadata; (b) an independence and reliability gate that filters mastery updates based on evidence quality; (c) a Bloom transition validity matrix encoding pedagogically valid cognitive level transitions; and (d) a controller that jointly uses the evidence state to determine retrieval depth, response policy, abstention behavior, and next-task selection.

The patentable core is the **specific interaction among data structures, models, and control actions** — not Bloom's Taxonomy itself, not mastery tracking generically, not adaptive sequencing broadly.

### Invention 2: Claim-Level Provenance Graph as Control Structure

A system comprising: (a) a claim decomposition module that parses generated responses into atomic instructional claims; (b) a per-claim verification pipeline that checks each claim against retrieved evidence for entailment, contradiction, and off-corpus status; (c) a provenance graph linking each claim to source chunks, source versions, and Bloom action; and (d) a safety action controller that uses the provenance graph to determine whether to approve, rewrite, or abstain from a response.

The patentable distinction is that the graph is a **control structure**: an unsupported claim prevents a particular pedagogical action or forces an abstention, rather than merely being displayed as a citation or confidence score.

### Prior Art to Watch

- US7089217B2 — Adaptive learning system and method (broad adaptive sequencing)
- US7052277B2 — System and method for adaptive learning (broad AI tutor)
- KR102258234B1 — Personalized and adaptive learning using AI tutor interface (broad personalization)
- Self-RAG, CRAG, CoVe — all cover retrieval-time reflection, but none claim claim-level decomposition as a control structure

---

## 7. Implementation Roadmap

### Phase 1: Schema + Evidence Foundation (Week 1-2)

**Goal:** Create the data model for evidence logging and claim provenance.

| File | Action | Change |
|------|--------|--------|
| `backend/app/config.py` | Modify | Add `EVIDENCE_GATE_ENABLED`, `CLAIM_VERIFICATION_ENABLED`, `SAFETY_CONTROLLER_ENABLED` |
| `backend/app/db.py` | Modify | Add `evidence_log`, `claim_record`, `document_version` tables |
| `backend/app/evidence.py` | **Create** | EvidenceRecord dataclass, `log_evidence()`, `check_independence()` |
| `backend/app/bloom_transitions.py` | **Create** | Transition validity matrix, `check_transition_validity()` |

### Phase 2: Evidence Flow (Week 2-3)

**Goal:** Route all mastery updates through evidence records.

| File | Action | Change |
|------|--------|--------|
| `backend/app/knowledge_state.py` | Modify | Accept `evidence_record` param, add independence gate, Bloom transition check |
| `backend/app/routers/quiz.py` | Modify | Create EvidenceRecord on quiz save with `independence="independent"` |
| `backend/app/routers/query.py` | Modify | Classify Bloom on chat feedback, create EvidenceRecord with `independence="assisted"`, log to evidence_log instead of blind mastery update |
| `backend/app/routers/flashcards.py` | Modify | Log evidence on flashcard study record |

### Phase 3: Claim Verification Pipeline (Week 3-4)

**Goal:** Decompose responses into claims, verify each, store provenance.

| File | Action | Change |
|------|--------|--------|
| `backend/app/claim_provenance.py` | **Create** | `decompose_claims()`, `verify_claims()`, `store_claim_records()`, ClaimRecord dataclass |
| `backend/app/verifier.py` | Modify | Add claim decomposition before whole-answer verification |
| `backend/app/citation.py` | Modify | Integrate claim-level verification results into citation validation |
| `backend/app/query_engine.py` | Modify | After LLM generation: decompose → verify → safety action → metadata |

### Phase 4: Safety Controller Integration (Week 4-5)

**Goal:** Wire the evidence state and claim provenance into a unified controller.

| File | Action | Change |
|------|--------|--------|
| `backend/app/safety_controller.py` | **Create** | SafetyController class: `decide_next_action()`, `check_bloom_transition()`, action enum (APPROVE/REWRITE/ABSTAIN/SCAFFOLD) |
| `backend/app/query_engine.py` | Modify | Call SafetyController after claim verification, apply action |
| `backend/app/learning_path.py` | Modify | Use evidence quality in ZPD priority scoring |
| `backend/app/analytics.py` | Modify | Add `get_claim_provenance_stats()`, `get_evidence_quality_stats()` |
| `backend/app/routers/analytics.py` | Modify | Add `/analytics/safety`, `/analytics/bloom-transitions` endpoints |

### Phase 5: MVP for Experiments (Week 5-6)

**Goal:** Build the minimum system needed to run the ablation study.

**MVP scope:**
- Evidence-gated quiz save (Phase 2 complete)
- Claim verification on chat responses (Phase 3 complete)
- Safety controller that rewrites or abstains (Phase 4 complete)
- Logging of all evidence records and claim provenance
- Analytics endpoints for measuring safety metrics

**MVP does NOT need:**
- Full Bloom transition validity matrix (use a simple threshold first)
- Teacher escalation (add later)
- Document versioning (add later if doing conflict-aware paper)
- Frontend changes (measure via API logs, not UI)

### Phase 6: Experiments (Week 6-10)

**Week 6-7:** Pilot with 5-10 students, fix bugs, validate metrics collection  
**Week 8-10:** Full study with 20-30 students  
**Week 11-12:** Analysis and paper writing

### Summary: File Changes

| File | Phase | Action |
|------|-------|--------|
| `backend/app/config.py` | 1 | Modify |
| `backend/app/db.py` | 1 | Modify |
| `backend/app/evidence.py` | 1 | **Create** |
| `backend/app/bloom_transitions.py` | 1 | **Create** |
| `backend/app/knowledge_state.py` | 2 | Modify |
| `backend/app/routers/quiz.py` | 2 | Modify |
| `backend/app/routers/query.py` | 2, 3 | Modify |
| `backend/app/routers/flashcards.py` | 2 | Modify |
| `backend/app/claim_provenance.py` | 3 | **Create** |
| `backend/app/verifier.py` | 3 | Modify |
| `backend/app/citation.py` | 3 | Modify |
| `backend/app/query_engine.py` | 3, 4 | Modify |
| `backend/app/safety_controller.py` | 4 | **Create** |
| `backend/app/learning_path.py` | 4 | Modify |
| `backend/app/analytics.py` | 4 | Modify |
| `backend/app/routers/analytics.py` | 4 | Modify |

**Total: 16 files (4 new, 12 modified)**

---

## References

### Papers

1. Anderson, L.W. & Krathwohl, D.R. (2001). *A Taxonomy for Learning, Teaching, and Assessing: A Revision of Bloom's Taxonomy of Educational Objectives.* Longman.
2. Asai, A. et al. (2024). Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection. *ICLR 2024.* https://arxiv.org/abs/2310.11495
3. Bloom, B.S. (1968). Learning for Mastery. *Evaluation Comment, 1(2).*
4. Corbett, A.T. & Anderson, J.R. (1995). Knowledge Tracing: Modeling the Acquisition of Procedural Knowledge. *User Modeling and User-Adapted Interaction, 4(4), 253-278.*
5. Dhuliawala, S. et al. (2024). Chain-of-Verification Reduces Hallucination in Large Language Models. *Meta AI.* https://arxiv.org/abs/2309.11495
6. Frontiers in Education. (2026). Retrieval-augmented generation for pedagogically aware educational AI: an expert-rated comparison. http://frontiersin.org/articles/10.3389/feduc.2026.1896839/full
7. Jeong, S. et al. (2024). Adaptive-RAG: Learning to Adapt Retrieval-Augmented Large Language Models through Question Complexity. *NAACL 2024.* https://aclanthology.org/2024.naacl-long.389/
8. Lewis, P. et al. (2020). Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks. *NeurIPS 2020.* https://arxiv.org/abs/2005.11401
9. Nature Scientific Reports. (2025). AI tutoring outperforms in-class active learning: an RCT introducing a novel research-based design. https://www.nature.com/articles/s41598-025-97652-6
10. RinKuzu. (2026). Knowledge Graphs and Bloom's Taxonomy: A Complete Guide. https://www.rinkuzu.app/blog/knowledge-graphs-adaptive-learning-pdfs
11. Rugemalila, I.E. et al. (2026). Curriculum-Aware Retrieval-Augmented Generation for Bilingual Tutoring. *Technologies, 14(2), 129.* https://www.mdpi.com/2227-7080/14/2/129
12. ScienceDirect. (2025). Retrieval-augmented generation for educational application: A systematic survey. https://www.sciencedirect.com/science/article/pii/S2666920X25000578
13. arxiv. (2026). Citation-Enforced RAG for Fiscal Document Intelligence. https://arxiv.org/html/2603.14170
14. arxiv. (2026). Educational-industry knowledge graphs for curriculum and industry alignment. https://www.sciencedirect.com/science/article/pii/S259000562600278X
15. Yan, S. et al. (2024). Corrective Retrieval Augmented Generation. https://arxiv.org/abs/2401.15884
16. VoxDev. (2026). How AI tutors improved learning in Nigeria. https://voxdev.org/topic/education/how-ai-tutors-improved-learning-nigeria

### Patents

17. US7089217B2 — Adaptive learning system and method.
18. US7052277B2 — System and method for adaptive learning.
19. KR102258234B1 — Personalized and adaptive learning using AI tutor interface.
20. US10490092B2 — Personalized Mastery Learning Platforms, Systems, Media, and Methods. Age of Learning, 2019.

### Your Codebase

21. `backend/app/knowledge_state.py` — 2D mastery matrix with per-cell updates
22. `backend/app/gatekeeper.py` — Pre-retrieval relevance gatekeeper
23. `backend/app/verifier.py` — Post-generation answer verifier
24. `backend/app/citation.py` — Sentence-level citation enforcement
25. `backend/app/gap_detection.py` — Cross-Bloom-level gap detection
26. `backend/app/learning_path.py` — ZPD-based learning path via prerequisite DAG
27. `backend/app/rag.py` — Hybrid retrieval with curriculum-aware RRF
28. `backend/app/query_engine.py` — Query pipeline integrating all components
29. `backend/app/routers/quiz.py` — Quiz generation and save flow
30. `backend/app/bloom_classifier.py` — LLM-based Bloom level classification
