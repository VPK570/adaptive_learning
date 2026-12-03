# Novelty Analysis for Patent & Paper Publication

## Adaptive Learning Platform — Research Novelty Assessment

**Date:** 2026-08-18  
**Platform:** RAG-Based Adaptive Learning System (VIT Vellore Deployment)

---

## Table of Contents

1. [Executive Summary](#executive-summary)
2. [Novelty Claim 1: Two-Dimensional Cognitive Mastery Matrix](#novelty-claim-1-two-dimensional-cognitive-mastery-matrix)
3. [Novelty Claim 2: Three-Layer Hallucination Prevention Architecture](#novelty-claim-2-three-layer-hallucination-prevention-architecture)
4. [Novelty Claim 3: Topic-Aware Late Chunking Pipeline](#novelty-claim-3-topic-aware-late-chunking-pipeline)
5. [Novelty Claim 4: Centrality-Weighted ZPD from Prerequisite DAG](#novelty-claim-4-centrality-weighted-zpd-from-prerequisite-dag)
6. [Novelty Claim 5: Bloom's-Level Cognitive Gap Detection](#novelty-claim-5-blooms-level-cognitive-gap-detection)
7. [Novelty Claim 6: Dual-Table Hybrid Retrieval with Curriculum Anchor](#novelty-claim-6-dual-table-hybrid-retrieval-with-curriculum-anchor)
8. [What Is NOT Novel](#what-is-not-novel)
9. [Recommended Patent Claims](#recommended-patent-claims)
10. [Recommended Paper Targets](#recommended-paper-targets)
11. [Full Reference List](#full-reference-list)

---

## Executive Summary

This document analyzes the novelty of the Adaptive Learning Platform for patent and academic publication purposes. After a thorough codebase audit and literature review, **six distinct novelty claims** are identified, ranked by strength:

| Rank | Novelty Claim | Patentability | Publishability |
|------|---------------|---------------|----------------|
| 1 | Two-Dimensional Cognitive Mastery Matrix | **Strong** | **Strong** |
| 2 | Three-Layer Hallucination Prevention | **Strong** | **Strong** |
| 3 | Topic-Aware Late Chunking | **Strong** | **Strong** |
| 4 | Centrality-Weighted ZPD | Moderate | Moderate |
| 5 | Bloom's-Level Gap Detection | Moderate | Moderate |
| 6 | Dual-Table Hybrid Retrieval | Moderate | Moderate |

The strongest claims (#1, #2, #3) each represent a genuine gap in existing literature and have clear, defensible independent claims for patent filing.

---

## Novelty Claim 1: Two-Dimensional Cognitive Mastery Matrix

### 1.1 What This System Does

The platform tracks mastery as a **two-dimensional matrix** `M[topic_id][bloom_level]`, where each cell is independently updated based on learner performance. A student can be at 0.9 mastery at "Remember" for Flip-Flops but 0.3 at "Evaluate" — the system treats these as independent state variables.

**Code Reference:** `backend/app/knowledge_state.py:20-28`

```python
# Each knowledge_state record is keyed by (student_id, course_code, topic_id, bloom_level)
async def get_state(self, student_id: str, course_code: str, topic_id: str, bloom_level: int) -> dict:
    res = await db.query(
        "SELECT * FROM knowledge_state WHERE student_id = $sid AND course_code = $cc AND topic_id = $tid AND bloom_level = $bl LIMIT 1",
        {"sid": student_id, "cc": course_code, "tid": topic_id, "bl": bloom_level},
    )
```

The mastery update formula is applied per-cell (`knowledge_state.py:62-66`):

```python
if is_correct:
    mastery += LEARNING_RATE * (1 - mastery)  # Asymptotic growth toward 1.0
else:
    mastery -= LEARNING_RATE * mastery         # Exponential decay toward 0.0
```

Confidence is computed per-cell from correct rate and total attempts (`knowledge_state.py:69-71`):

```python
correct_rate = correct / total if total > 0 else 0.0
confidence = 1.0 - ((1.0 - correct_rate) / (1.0 + total * 0.1))
```

### 1.2 How the 2D Matrix Drives Adaptation

The 2D mastery state feeds into **all four adaptation layers** simultaneously:

**Layer 1 — Query-Level Adaptation** (`backend/app/query_engine.py:78-86`):

```python
if mastery >= 0.70:
    mastery_section = "Student has strong mastery. Use deeper questions that require synthesis and evaluation."
elif mastery >= 0.50:
    mastery_section = "Student has moderate mastery. Use scaffolded questions with examples."
elif mastery >= 0.30:
    mastery_section = "Student is struggling. Use simpler diagnostic questions, break concepts into smaller parts."
else:
    mastery_section = "Student has low mastery. Revisit prerequisites, use guided worked examples."
```

**Layer 2 — Bloom's-Tailored Prompting** (`backend/app/query_engine.py:89-92`):

```python
if bloom_level is not None:
    label = BLOOM_LABELS.get(bloom_level, f"Level {bloom_level}")
    prompt = BLOOM_PROMPTS.get(bloom_level, "")
    bloom_section = f"BLOOM'S TAXONOMY LEVEL: {label}\n{prompt}\n"
```

**Layer 3 — Assessment Generation**: Quiz, flashcard, and exam paper generation all accept `bloom_levels` parameters targeting specific cognitive tiers.

**Layer 4 — Learning Path Recommendation** (`backend/app/learning_path.py:21-54`): ZPD candidate selection uses topic mastery (derived from the 2D matrix) to determine readiness.

### 1.3 What Literature Exists

| System | Approach | Difference from This Work |
|--------|----------|--------------------------|
| **RinKuzu (2026)** [1] | SAINT-Bloom model with Dueling DQN selecting `(concept, Bloom)` pairs | Conceptual 2D map, but uses RL agent selection — NOT a runtime mastery state matrix updated per-interaction |
| **Embibe** [2] | Knowledge Graph + Bloom's Taxonomy + difficulty level as separate dimensions | Dimensions are separate, not a combined `M[topic][bloom]` matrix |
| **Anderson & Krathwohl (2001)** [3] | Two-dimensional Bloom's taxonomy (cognitive process x knowledge type) defining 24 cells | Theoretical framework, NOT operationalized as a runtime mastery state in any RAG system |
| **Adaptive-RAG (Jeong et al., 2024)** [4] | Adapts retrieval based on question complexity | No Bloom's-level tracking; complexity is per-query, not per-learner |
| **EIKG Framework (2026)** [5] | Educational-industry knowledge graph with ZPD constraints | Uses prerequisite dependencies + mastery, but not as a 2D Bloom's matrix |

### 1.4 The Gap

No existing RAG-based educational system operationalizes Bloom's Taxonomy as a **two-dimensional mastery state** where:
1. Each `(topic, bloom_level)` cell is independently tracked
2. The cell state drives all four adaptation layers (prompting, retrieval, assessment, learning path)
3. Gap detection operates across bloom levels (not just across topics)
4. The system is deployed and evaluated with real students

### 1.5 References

- [1] RinKuzu. "Knowledge Graphs and Bloom's Taxonomy: A Complete Guide." 2026. https://www.rinkuzu.app/blog/knowledge-graphs-adaptive-learning-pdfs
- [2] EMBIBE. "Solving The Hard Problem Of Tracking A Student's Mastery On Every Concept." 2022. https://www.embibe.com/in-en/best-education-content/solving-the-hard-problem-of-tracking-a-students-mastery-on-every-concept
- [3] Anderson, L.W. & Krathwohl, D.R. *A Taxonomy for Learning, Teaching, and Assessing: A Revision of Bloom's Taxonomy of Educational Objectives.* 2001.
- [4] Jeong, S. et al. "Adaptive-RAG: Learning to Adapt Retrieval-Augmented Large Language Models through Question Complexity." NAACL 2024. https://aclanthology.org/2024.naacl-long.389/
- [5] ScienceDirect. "Educational-industry knowledge graphs for curriculum and industry alignment." 2026. https://www.sciencedirect.com/science/article/pii/S259000562600278X

---

## Novelty Claim 2: Three-Layer Hallucination Prevention Architecture

### 2.1 What This System Does

The platform implements three distinct processing stages operating at different pipeline phases:

**Layer 1: Gatekeeper (Pre-Retrieval)** — `backend/app/gatekeeper.py:9-82`

Before any retrieval occurs, an LLM evaluates whether the student's query is relevant to the course materials. Off-topic queries receive a polite refusal without ever hitting the vector database.

```python
class Gatekeeper:
    async def check_and_enrich(self, query, course_code, context):
        # Returns: (is_relevant, enriched_query, refusal_message)
        system_prompt = (
            f"You are a Gatekeeper for an AI Tutor specializing in the course: {course_code}.\n"
            f"Your job is to determine if the student's query is relevant to "
            f"the course materials described below.\n..."
        )
```

The gatekeeper also **enriches** relevant queries for better vector search (`gatekeeper.py:41-42`):
> "If relevant, rewrite the query slightly to make it more descriptive for a vector search engine."

**Layer 2: Verifier (Post-Generation)** — `backend/app/verifier.py:7-68`

After the LLM generates a response, a separate LLM call verifies that the answer is grounded in the retrieved chunks.

```python
class Verifier:
    async def verify_answer(self, query, answer, chunks, course_code):
        # Returns: (is_valid, corrected_answer_or_reason)
        # RULES:
        # 1. If the answer contains information NOT in the materials, mark as invalid.
        # 2. If the answer is accurate but misses citations, mark as invalid.
        # 3. If invalid, provide a brief reason.
```

**Layer 3: Citation Enforcement (Post-Generation Validation)** — `backend/app/citation.py:68-133`

The most aggressive layer. After verification, the system:
1. Parses every `[Source: title, Page N]` citation in the response
2. Validates each citation against actual retrieved chunks
3. Uses NLTK sentence tokenization to strip unsupported claims

```python
def remove_uncited_claims(text: str) -> str:
    """Remove or flag claims that lack a citation."""
    _ensure_nltk_data()
    sentences = sent_tokenize(text)
    kept = []
    dropped = 0
    for s in sentences:
        if CITATION_RE.search(s) or "?" in s or len(s) < 30 or ...:
            kept.append(s)
        else:
            dropped += 1
    if dropped:
        result = ". ".join(kept)
        result += f"\n[Note: {dropped} claim(s) above could not be verified against course materials.]"
        return result
```

Citation validation enforces an **80% minimum coverage threshold** (`citation.py:127`):

```python
"valid": (valid / len(cited)) >= 0.8 if cited else False,
```

**Pipeline Integration** — `backend/app/query_engine.py:349-355`:

```python
is_valid, reason = await verifier.verify_answer(query, full_response, chunks, course_code)
# ...
citation_check = validate_citations(response_text, chunks)
if not citation_check["valid"]:
    response_text = remove_uncited_claims(response_text)
```

### 2.2 What Literature Exists

| System/Approach | What It Does | Difference from This Work |
|-----------------|--------------|--------------------------|
| **Self-RAG (Asai et al., 2024)** [6] | Uses reflection tokens to decide when to retrieve | Single-layer self-reflection, no sentence-level citation enforcement |
| **CRAG (Yan et al., 2024)** [7] | Corrective RAG with retrieval evaluators | Focuses on retrieval quality, not post-generation citation validation |
| **Chain-of-Verification (Meta AI, 2024)** [8] | Draft -> generate verification questions -> answer -> synthesize | Single conceptual pass; no separate gatekeeper + verifier + citation layers |
| **Citation-Enforced RAG (2026)** [9] | Citation enforcement + abstention for tax compliance | Closest work, but fiscal documents only; no gatekeeper layer |
| **Hallucination-Controlled RAG (2025)** [10] | Sentence-level NLI verification + citation anchoring | Open-source project; uses NLI model, not LLM verifier |

### 2.3 The Gap

No existing system chains **all three** as distinct architectural layers operating at different pipeline stages with sentence-level stripping as the final enforcement:

1. **Pre-retrieval gatekeeper** prevents irrelevant queries from ever hitting the vector database
2. **Post-generation verifier** checks answer-groundedness in retrieved context
3. **Sentence-level citation enforcement** parses individual claims, validates against actual chunks, and strips unsupported claims with an 80% coverage threshold

The combination is greater than the sum of its parts — each layer catches failures the others miss.

### 2.4 References

- [6] Asai, A. et al. "Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection." ICLR 2024.
- [7] Yan, S. et al. "Corrective Retrieval Augmented Generation." 2024. https://arxiv.org/abs/2401.15884
- [8] Dhuliawala, S. et al. "Chain-of-Verification Reduces Hallucination in Large Language Models." Meta AI, 2024. https://arxiv.org/abs/2309.11495
- [9] arxiv. "Citation-Enforced RAG for Fiscal Document Intelligence." 2026. https://arxiv.org/html/2603.14170
- [10] Deshmukh, R. "Hallucination-Controlled RAG." GitHub, 2025. https://github.com/RohitDeshmukh-1/hallucination_controlled_rag

---

## Novelty Claim 3: Topic-Aware Late Chunking Pipeline

### 3.1 What This System Does

Instead of naive fixed-size chunking, the system uses a **classify-then-chunk** pipeline (`backend/app/rag.py:197-229`):

```
PDF Upload
  -> Extract all pages (text + images)
  -> detect_sections() -- regex heading detection
  -> classify_sections_llm() -- LLM classifies each section against course topic tree
  -> classify_sections_embedding() -- fallback: embedding cosine similarity
  -> classify_sections_fallback() -- fallback: keyword matching
  -> resolve_topic_boundaries() -- handle paragraph-level splits
  -> chunk_by_topic_regions() -- chunk WITHIN topic-aligned regions
  -> Every chunk inherits topic metadata
```

**Code Reference:** `backend/app/rag.py:197-229`

```python
# -- Late chunking pipeline: detect sections -> classify -> chunk within topics --
sections = detect_sections(pages_content) if pages_content else []

classifications = None
if sections:
    try:
        classifications = await classify_sections_llm(sections, course_code)
    except Exception:
        ...
    if classifications is None:
        classifications = await classify_sections_embedding(sections, course_code)
    if classifications is None:
        classifications = await classify_sections_fallback(sections, course_code)

if classifications:
    topic_regions = resolve_topic_boundaries(sections, classifications)

all_chunks = chunk_by_topic_regions(topic_regions, self.chunk_size, self.overlap)
```

Every chunk inherits its parent topic as metadata (`rag.py:258-267`):

```python
chunks_to_insert.append({
    "course_code": course_code,
    "source_title": document_title,
    "topic": chunk.topic,           # inherited from topic classification
    "page": chunk.page,
    "section_heading": chunk.section_heading,
    "text": chunk.text,
    "embedding": emb,
    "content_type": "text",
})
```

### 3.2 What Literature Exists

| System/Approach | What It Does | Difference from This Work |
|-----------------|--------------|--------------------------|
| **Jina AI Late Chunking (2024)** [11] | Embeds entire document first, then pools into chunks | Preserves cross-chunk embedding context; does NOT classify against a topic tree |
| **SmartChunk Retrieval (2025)** [12] | Query-aware chunk size planning | Dynamic chunk granularity based on query complexity, not topic classification |
| **Recursive Semantic Chunking (2025)** [13] | Splits large semantic chunks and merges smaller ones | Optimizes chunk size, not topic alignment |
| **HiChunk (2025)** [14] | Hierarchical chunking evaluation | Evaluation framework, not a topic-aware pipeline |
| **Document Segmentation for RAG (ACL 2025)** [15] | Analysis of chunking strategies | Study of existing methods, not a novel pipeline |

### 3.3 The Gap

Your approach is **"classify-then-chunk"** — the document's semantic structure is resolved BEFORE chunking, producing topic-aligned chunks that inherit course-specific metadata. This differs from:

- **Jina's late chunking**: about embedding context preservation, not topic classification
- **Semantic chunking**: about embedding similarity boundaries, not course topic trees
- **SmartChunk**: about query-aware granularity, not pre-chunk topic resolution

No existing system combines section detection + cascading LLM-embedding-keyword topic classification + topic boundary resolution as preprocessing before chunking.

### 3.4 References

- [11] Gunther, M. et al. "Late Chunking: Contextual Chunk Embeddings Using Long-Context Embedding Models." 2024. https://arxiv.org/abs/2409.04701
- [12] Zhang, X. et al. "SmartChunk Retrieval: Query-Aware Chunk Compression with Planning for Efficient Document RAG." 2025. https://www.alphaxiv.org/overview/2602.22225v1
- [13] ACL Anthology. "The Chunking Paradigm: Recursive Semantic for RAG Optimization." 2025. https://aclanthology.org/2025.icnlsp-1.15.pdf
- [14] arxiv. "HiChunk: Evaluating and Enhancing Retrieval-Augmented Generation with Hierarchical Chunking." 2025.
- [15] ACL Anthology. "Document Segmentation Matters for Retrieval-Augmented Generation." 2025. https://aclanthology.org/2025.findings-acl.422/

---

## Novelty Claim 4: Centrality-Weighted ZPD from Prerequisite DAG

### 4.1 What This System Does

The learning path system uses a **prerequisite DAG** with centrality weighting (`backend/app/learning_path.py:21-54`):

```python
async def get_zpd_candidates(self, student_id, course_code, mastery_threshold=0.7):
    # ...
    for topic in all_topics:
        prereqs = graph.get(topic, set())
        if not prereqs:
            if topic_mastery.get(topic, 0.0) < mastery_threshold:
                candidates.append(topic)
            continue

        prereq_mastery = [topic_mastery.get(p, 0.0) for p in prereqs]
        readiness = min(prereq_mastery) if prereq_mastery else 0.0
        mastery = topic_mastery.get(topic, 0.0)

        if readiness >= mastery_threshold and mastery < mastery_threshold:
            gap = mastery_threshold - mastery
            centrality = len(prereqs) + sum(1 for t, d in graph.items() if topic in d)
            candidates.append((topic, gap * centrality))

    candidates.sort(key=lambda x: -x[1] if isinstance(x, tuple) else 0.0)
```

The **centrality score** = in-degree (prerequisites) + out-degree (dependents). Hub topics in the DAG get higher priority.

### 4.2 What Literature Exists

| System/Approach | What It Does | Difference from This Work |
|-----------------|--------------|--------------------------|
| **KnowLP (2025)** [16] | Prerequisite + similarity graphs with dual agents | Uses similarity as fallback when progress stalls; no centrality weighting |
| **RPKT (2025)** [17] | Recursive prerequisite knowledge tracing | Dynamic discovery of prerequisites, not static DAG centrality |
| **EIKG Framework (2026)** [5] | Prerequisite dependencies + mastery + ZPD constraints | Uses weighted directed property graph; no centrality-based prioritization |
| **ProCuRL (2023-2024)** [18] | RL curriculum with task-target correlation | Reinforcement learning approach, not graph centrality |
| **E-Gostky (2019)** [19] | ZPD-based content sequencing via CFA/TTS | Adaptive selection without graph topology awareness |

### 4.3 The Gap

Most ZPD-based systems use gap size alone as the selection criterion. Using **network centrality** (in-degree + out-degree) as a tiebreaker ensures students learn high-impact hub topics first — a lightweight but effective heuristic that bridges graph theory with educational psychology. However, this may be harder to patent as a standalone claim; it is stronger as part of the broader learning path system.

### 4.4 References

- [16] Cheng et al. "GraphRAG-Induced Dual Knowledge Structure Graphs for Personalized Learning Path Recommendation." 2025.
- [17] Tang et al. "RPKT: Learning What You Don't Know — Recursive Prerequisite Knowledge Tracing in Conversational AI Tutors." 2025.
- [18] Tzannetos et al. "Proximal Curriculum for Reinforcement Learning Agents." 2023.
- [19] Vainas et al. "E-Gostky: Sequencing Content using the Zone of Proximal Development." 2019.

---

## Novelty Claim 5: Bloom's-Level Cognitive Gap Detection

### 5.1 What This System Does

The system detects **cognitive transitions** where a student's accuracy drops between adjacent Bloom's levels (`backend/app/gap_detection.py:1-73`):

```python
GAP_THRESHOLD = 0.25
MIN_ATTEMPTS_PER_LEVEL = 3

async def detect_gaps(student_id, course_code, topic_id=None):
    # ... collect per-level accuracy ...
    for bl in sorted(level_accuracy.keys()):
        if bl <= 1:
            continue
        lower_acc = level_accuracy.get(bl - 1)
        if lower_acc is None:
            continue
        current_acc = level_accuracy[bl]
        drop = lower_acc - current_acc
        if drop > GAP_THRESHOLD and current_acc < settings.MASTERY_THRESHOLD:
            gaps.append({
                "bloom_level": bl,
                "bloom_label": BLOOM_LABELS.get(bl, f"L{bl}"),
                "accuracy": round(current_acc, 3),
                "lower_level_accuracy": round(lower_acc, 3),
                "gap": round(drop, 3),
                "attempts": len(level_stats[bl]),
            })
```

When 2+ gaps are detected, a diagnostic is triggered (`gap_detection.py:63-65`):

```python
async def should_trigger_diagnostic(student_id, course_code):
    gaps = await detect_gaps(student_id, course_code)
    return len(gaps) >= 2
```

### 5.2 The Gap

Educational data mining has well-studied DKT and BKT models, but **cross-Bloom-level gap detection** — the idea that a student can be "stuck" at a specific cognitive transition (e.g., strong at Apply but collapses at Analyze) — is rarely operationalized in deployed RAG-based systems. This is a moderate novelty claim; the components are individually known, but the specific implementation in a live tutoring system is underexplored.

---

## Novelty Claim 6: Dual-Table Hybrid Retrieval with Curriculum Anchor

### 6.1 What This System Does

Retrieval searches **two separate tables** and fuses results via RRF (`backend/app/rag.py:395-476`):

```python
# 1. Vector Search over text_chunk (student-uploaded materials)
vector_hits = await db.query(vector_query, v_params)

# 2. Vector Search over curriculum_chunk (official syllabus)
curr_hits = await db.query(curr_query, c_params)

# 3. Reciprocal Rank Fusion (RRF) across both
for rank, doc in enumerate(vector_hits):
    doc_id = str(doc["id"])
    scores[doc_id] = scores.get(doc_id, 0) + 1.0 / (rrf_k + rank + 1)

for rank, doc in enumerate(curr_hits):
    doc_id = str(doc["id"])
    scores[doc_id] = scores.get(doc_id, 0) + 1.0 / (rrf_k + rank + 1)
```

The curriculum acts as a **ground truth anchor** that can boost or validate results from student materials.

### 6.2 The Gap

Curriculum-Aware RAG exists (Rugemalila et al., 2026) [20] but focuses on bilingual tutoring in low-resource settings, not on dual-table retrieval with RRF fusion. Using the curriculum document as a separate indexed entity that participates in retrieval fusion is underexplored but not entirely novel.

### 6.3 References

- [20] Rugemalila, I.E. et al. "Curriculum-Aware Retrieval-Augmented Generation for Bilingual Tutoring in Low-Resource Swahili-English Secondary Schools." Technologies, 2026. https://www.mdpi.com/2227-7080/14/2/129

---

## What Is NOT Novel

The following components are standard and should NOT be the focus of patent or paper claims:

- **Individual RAG components**: BM25, vector search, RRF fusion (well-established)
- **Flashcard/quiz generation**: Common in ed-tech platforms
- **Bayesian Knowledge Tracing (BKT)**: Standard since Corbett & Anderson (1995)
- **Spaced repetition scheduling (SM-2)**: Decades old algorithm
- **Provider routing with key rotation**: Infrastructure, not intellectual property
- **JWT authentication / OAuth2**: Standard security
- **Streaming responses (SSE/WebSocket)**: Standard implementation
- **Multimodal embedding**: Using Nemotron VL is an implementation choice, not a novel method

---

## Recommended Patent Claims

### Patent 1: Two-Dimensional Cognitive Mastery Tracking (STRONGEST)

**Independent Claim:** A method for adaptive educational content delivery using a two-dimensional mastery matrix indexed by topic and cognitive complexity level, wherein each cell is independently updated based on learner performance via an incremental mastery formula, and wherein the matrix state simultaneously drives four adaptation layers: (a) query-level prompt modulation, (b) Bloom's-level tailored questioning, (c) assessment generation targeting specific cognitive tiers, and (d) prerequisite-aware learning path recommendation.

**Dependent Claims:**
- The method wherein gap detection operates across adjacent cognitive complexity levels, identifying specific cognitive transitions where learner accuracy degrades beyond a threshold.
- The method wherein confidence scores are computed per-cell from correct response rate and total attempts, enabling differential confidence across cognitive dimensions.
- The method wherein the mastery update formula uses asymmetric exponential growth (mastery += rate * (1 - mastery)) for correct responses and exponential decay (mastery -= rate * mastery) for incorrect responses.

### Patent 2: Multi-Stage Hallucination Prevention (STRONG)

**Independent Claim:** A system for hallucination prevention in educational retrieval-augmented generation comprising three distinct processing stages: (a) a pre-retrieval relevance gatekeeper that evaluates query relevance against course materials and enriches relevant queries for vector search, (b) a post-generation contextual verifier that validates generated responses against retrieved evidence, and (c) a sentence-level citation enforcement layer that parses individual claims, validates citations against source documents, and strips unsupported claims when citation coverage falls below a threshold.

**Dependent Claims:**
- The system wherein the gatekeeper performs dual functionality of relevance determination and query enrichment for improved vector retrieval.
- The system wherein the citation enforcement layer uses natural language sentence tokenization to identify individual claims and validates each against a set of retrieved source chunks.
- The system wherein uncited claims are removed from the response and a notification is appended indicating the number of unverifiable claims.

### Patent 3: Topic-Aware Late Chunking (STRONG)

**Independent Claim:** A document chunking method for educational content comprising: detecting document sections via structural analysis of headings, classifying each section against a hierarchical course topic tree using cascading LLM-embedding-keyword classification with fallback, resolving topic boundaries at paragraph granularity when sections span multiple topics, and generating chunks within topic-aligned regions with inherited topic metadata enabling topic-filtered retrieval.

**Dependent Claims:**
- The method wherein the cascading classification attempts LLM-based classification first, falls back to embedding cosine similarity, and finally falls back to keyword matching.
- The method wherein topic boundary resolution handles paragraph-level splits when one section covers two topics.
- The method wherein each generated chunk inherits its parent topic name and section heading as metadata fields, enabling topic-filtered vector search without a separate classification pass.

---

## Recommended Paper Targets

### Paper 1 (Venue: ACL / EMNLP / AIED)

**"CogTutor: A Two-Dimensional Cognitive Mastery Architecture for Retrieval-Augmented Adaptive Learning"**

- **Focus:** The 2D mastery matrix + how it drives all four adaptation layers
- **Contribution:** Novel knowledge representation + empirical evaluation of Bloom's-driven adaptation
- **Data:** VIT deployment with real students (N > 50, multi-course)
- **Baselines:** Compare against single-dimensional mastery tracking, fixed Bloom's-level tutoring
- **Metrics:** Learning gain, quiz accuracy improvement, student engagement, gap detection precision

### Paper 2 (Venue: NAACL / AAAI / CHI)

**"Defense-in-Depth for Educational RAG: Three-Layer Hallucination Prevention with Sentence-Level Citation Enforcement"**

- **Focus:** The three-layer architecture + citation enforcement mechanics
- **Contribution:** Architecture paper with ablation study showing each layer's contribution
- **Baselines:** vs. Self-RAG, CRAG, standard citation methods, no-guardrail baseline
- **Metrics:** Hallucination rate, citation precision, student trust, answer quality

### Paper 3 (Venue: L@N / ITiCSE / AIED)

**"Classify-Then-Chunk: Topic-Aware Document Segmentation for Educational RAG"**

- **Focus:** The late chunking pipeline + topic classification cascade
- **Contribution:** Novel chunking approach tailored to academic documents
- **Baselines:** vs. fixed-size chunking, semantic chunking, Jina late chunking, SmartChunk
- **Metrics:** Retrieval recall, topic alignment accuracy, end-to-end QA quality

---

## Full Reference List

1. RinKuzu. "Knowledge Graphs and Bloom's Taxonomy: A Complete Guide." 2026. https://www.rinkuzu.app/blog/knowledge-graphs-adaptive-learning-pdfs
2. EMBIBE. "Solving The Hard Problem Of Tracking A Student's Mastery On Every Concept." 2022. https://www.embibe.com/in-en/best-education-content/solving-the-hard-problem-of-tracking-a-students-mastery-on-every-concept
3. Anderson, L.W. & Krathwohl, D.R. *A Taxonomy for Learning, Teaching, and Assessing: A Revision of Bloom's Taxonomy of Educational Objectives.* 2001.
4. Jeong, S. et al. "Adaptive-RAG: Learning to Adapt Retrieval-Augmented Large Language Models through Question Complexity." NAACL 2024. https://aclanthology.org/2024.naacl-long.389/
5. ScienceDirect. "Educational-industry knowledge graphs for curriculum and industry alignment." 2026. https://www.sciencedirect.com/science/article/pii/S259000562600278X
6. Asai, A. et al. "Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection." ICLR 2024.
7. Yan, S. et al. "Corrective Retrieval Augmented Generation." 2024. https://arxiv.org/abs/2401.15884
8. Dhuliawala, S. et al. "Chain-of-Verification Reduces Hallucination in Large Language Models." Meta AI, 2024. https://arxiv.org/abs/2309.11495
9. arxiv. "Citation-Enforced RAG for Fiscal Document Intelligence." 2026. https://arxiv.org/html/2603.14170
10. Deshmukh, R. "Hallucination-Controlled RAG." GitHub, 2025. https://github.com/RohitDeshmukh-1/hallucination_controlled_rag
11. Gunther, M. et al. "Late Chunking: Contextual Chunk Embeddings Using Long-Context Embedding Models." 2024. https://arxiv.org/abs/2409.04701
12. Zhang, X. et al. "SmartChunk Retrieval: Query-Aware Chunk Compression with Planning for Efficient Document RAG." 2025. https://www.alphaxiv.org/overview/2602.22225v1
13. ACL Anthology. "The Chunking Paradigm: Recursive Semantic for RAG Optimization." 2025. https://aclanthology.org/2025.icnlsp-1.15.pdf
14. arxiv. "HiChunk: Evaluating and Enhancing Retrieval-Augmented Generation with Hierarchical Chunking." 2025.
15. ACL Anthology. "Document Segmentation Matters for Retrieval-Augmented Generation." 2025. https://aclanthology.org/2025.findings-acl.422/
16. Cheng et al. "GraphRAG-Induced Dual Knowledge Structure Graphs for Personalized Learning Path Recommendation." 2025.
17. Tang et al. "RPKT: Learning What You Don't Know — Recursive Prerequisite Knowledge Tracing." 2025.
18. Tzannetos et al. "Proximal Curriculum for Reinforcement Learning Agents." 2023.
19. Vainas et al. "E-Gostky: Sequencing Content using the Zone of Proximal Development." 2019.
20. Rugemalila, I.E. et al. "Curriculum-Aware RAG for Bilingual Tutoring." Technologies, 2026. https://www.mdpi.com/2227-7080/14/2/129
21. EmergentMind. "Prerequisite Knowledge Graph Insights." 2026. https://www.emergentmind.com/topics/prerequisite-knowledge-graph
22. EmergentMind. "Zone of Proximal Development." 2025. https://www.emergentmind.com/topics/zone-of-proximal-development
23. EmergentMind. "Adaptive Retrieval-Augmented Generation." 2026. https://www.emergentmind.com/topics/adaptive-retrieval-augmented-generation-rag
24. Zhao, P. et al. "Retrieval-Augmented Generation for AI-Generated Content." 2026. https://link.springer.com/article/10.1007/s41019-025-00335-5
25. US Patent 10490092B2. "Personalized Mastery Learning Platforms, Systems, Media, and Methods." Age of Learning, 2019.
26. Mordor Intelligence. "Adaptive Learning Market Size, Share & 2030 Trends Report." 2025. https://www.mordorintelligence.com/industry-reports/adaptive-learning-market
