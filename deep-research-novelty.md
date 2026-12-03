# Deployable Adaptive Tutoring: Novelty, Patents, and 2026 Venues

## Executive Summary

- **Grounded State Is Not Enough**: A 2026 pedagogical RAG study already combines curated retrieval, an external learner-state object, a pedagogical response policy, prompt assembly, and logging [6]. Its evaluation used only 24 algebra episodes and eight expert reviewers, with no students or public deployment [6]. -> Make the contribution a deployed, ablated control loop that changes retrieval, Bloom-level action, safety policy, and next-task selection, then measure learning rather than response quality alone.
- **Hallucination Needs a Decision Policy**: The educational RAG survey reports that learners may internalize misinformation and that self-checking and iterative hallucination detection are not sufficiently effective without human supervision [10]. The 2026 pedagogical RAG condition actually produced more unsupported-content flags than its prompt-only baseline, 13/192 versus 1/192 [6]. -> Build claim-level verification, contradiction detection, calibrated abstention, and human escalation, and report the safety-learning trade-off.
- **Bloom Is Already Commercially Used**: EMBIBE states that its concept-mastery engine combines a knowledge graph, Bloom's Taxonomy, difficulty, and latent variables [33]. RinKuzu publicly describes prerequisite knowledge graphs combined with Bloom levels for adaptive paths. -> Do not claim taxonomy tagging or Bloom-based sequencing as the invention; claim evidence-calibrated Bloom mastery transitions that control retrieval and intervention.
- **Deployment Evidence Is the Gap**: A Harvard randomized crossover experiment with 194 undergraduates found a median post-test of 4.5 versus 3.5 and more than double the median learning gains for a structured AI tutor, but the study also warns that results may not generalize to complex synthesis and higher-order critical thinking [12]. -> Test transfer, delayed retention, higher-order tasks, confidence, help-seeking, and subgroup effects.
- **Teacher Facilitation Matters**: A six-week Nigerian program used 12 sessions of 90 minutes in nine public senior secondary schools, with students working in pairs and teachers facilitating [13]. It reported an overall gain of about 0.3 standard deviations and about 0.24 in English, while connectivity, flooding, strikes, and work commitments disrupted delivery [13]. -> Treat teacher escalation, offline recovery, and low-bandwidth operation as core system features, not implementation details.
- **Competitors Cover the Obvious Surface**: Khanmigo uses recent problem history, prerequisite review, independent-next-item correctness, math verification, and guardrails [15]. Coursera Coach uses mastery-learning language, frequent assessment, tailored feedback, individualized pacing, and interactive practice before graded assessment [27]. -> Novelty must be a measurable safety and learning-state mechanism, not simply an AI tutor, recommendation engine, or Socratic dialogue.
- **Patentability Requires a Technical Combination**: Older patents already cover adaptive sequencing and AI tutor interfaces [337, 338]. A defensible filing should specify a new machine-executed representation and control flow, such as a Bloom-by-concept evidence ledger that gates retrieval, response generation, abstention, and next-item selection. -> Obtain a professional freedom-to-operate and prior-art opinion before filing, and file before public disclosure.
- **Most 2026 Main Deadlines Are Past**: ACL 2026 required ARR submission on January 5 and commitment on March 14 [21]; AAAI-26 required abstracts on July 25, 2025 and full papers on August 1, 2025 [22]; CHI 2026 required metadata on September 4, 2025 and full papers on September 11, 2025 [24]. -> As of August 18, 2026, use remaining tracks, workshops, demonstrations, or the next cycle rather than pretending a main-track Q1/Q2 deadline is still open.

## What the 2025-2026 Literature Already Does

Educational RAG work is no longer limited to generic question answering. A 2025 survey organizes the field into interactive learning systems, educational content development and assessment, and large-scale educational ecosystem deployments [10]. Named systems already include course recommendation, prerequisite-aware learning paths, knowledge-graph RAG, logical routed retrieval, and multi-agent tutoring or grading [10]. The survey also reports course-material retrieval, syllabus question answering, and citation or transparency mechanisms [10].

This means the following ideas are incremental by themselves: "RAG tutor for a course," "personalized learning path from a knowledge graph," "citations in answers," "Bloom-tagged content," and "LLM feedback based on learner history." The survey identifies more valuable unresolved problems: uncertainty or human-in-the-loop hallucination validation, dynamic knowledge-base updates, retrieval accuracy, and the risk that learners cannot evaluate plausible misinformation [10].

The strongest directly comparable result is a 2026 study of learner-state-aware pedagogical RAG. It separated retrieval, learner-state tracking, response policy, prompt assembly, and logging [6]. On 24 algebra episodes, experts rated the RAG system higher on conceptual support, instructional quality, and helpfulness, with a pedagogical composite of 4.65 versus 4.33 and a rank-biserial effect size of 0.86 [6]. However, solution accuracy differed only slightly, 4.84 versus 4.74, and unsupported-content flags were worse for RAG, 13/192 versus 1/192 [6].

That study is an excellent prior-art boundary and an excellent research opportunity. It explicitly had no students, no classroom intervention, no learning outcomes, and no public deployment [6]. Retrieval, learner-state tracking, and pedagogy were bundled, so it could not establish which component caused the improvement [6]. Your paper should therefore make ablation and deployment central, not supplementary.

## The Highest-Value Deployment Gaps

| Gap | What existing work demonstrates | Deployed-system experiment | Key measures |
|---|---|---|---|
| Causal learner-state adaptation | State-aware RAG and dialogue knowledge tracing exist, but components are often bundled [6] | Compare prompt-only, RAG-only, Bloom-only, state-aware RAG, and full controller | Learning gain, delayed retention, transfer, next-item selection |
| Bloom mastery validity | EMBIBE and RinKuzu publicly use Bloom-related structures [33] | Test whether Bloom level inferred from responses predicts later independent performance | Calibration, level-transition accuracy, transfer by Bloom level |
| Evidence-grounded safety | RAG and citation mechanisms exist, but self-checking remains insufficient [10] | Force the tutor to classify each claim as supported, contradicted, insufficient, or off-corpus | Unsupported claims, false abstentions, citation precision, learning loss |
| Dynamic knowledge updates | Static knowledge bases and stale content are identified problems [10] | Version the corpus and test conflict resolution when sources change | Update latency, stale-answer rate, contradiction resolution |
| Real-world access | Nigeria results show gains with teacher facilitation but connectivity and attendance barriers [13] | Run low-bandwidth, offline-cache, and teacher-escalation arms | Completion, recovery time, equity, teacher workload |
| Higher-order learning | AI tutoring can improve structured learning, but generalization to synthesis is uncertain [12] | Evaluate analyze, evaluate, and create tasks with delayed transfer | Rubric-scored reasoning, independent work, over-reliance |

The best first deployment is a bounded course pilot with versioned content, teacher approval, and independent assessments. Log every transition: learner evidence, inferred concept and Bloom state, retrieved passages, safety verdict, tutor move, student action, and subsequent performance. This turns a product feature into an auditable research instrument.

## Three Patent-Ready System Combinations

These are invention directions, not legal conclusions. Generic personalization, adaptive sequencing, and AI tutor interfaces have substantial prior art [337, 338]. The patentable core should be the specific interaction among data structures, models, and control actions.

### 1. Bloom-Evidence Safety Controller

Represent each concept as a vector of Bloom-level mastery probabilities rather than one scalar mastery score. Each learner interaction creates an evidence record containing the task's target level, rubric signals, independent-versus-assisted status, retrieved evidence identifiers, confidence, and temporal decay. The controller updates the vector only when evidence passes an independence and reliability gate.

The same state then controls three actions: retrieval depth and source type, pedagogical response policy, and next-task selection. If a learner appears to "create" with heavy AI assistance but cannot independently "apply," the system downgrades the relevant state, retrieves prerequisite material, abstains from praise that implies mastery, and selects an independent application task. The technical claim is the machine-readable state transition and its coupled control of retrieval, safety, and sequencing, not Bloom's Taxonomy itself.

### 2. Claim-Level Provenance and Abstention Graph

Before generation, decompose a proposed response into atomic instructional claims. Link each claim to retrieved passages, prerequisite concepts, source version, and Bloom action. A verifier checks entailment, contradiction, source freshness, and whether the claim is appropriate for the learner's current level. The response planner can answer, ask a diagnostic question, provide a bounded hint, cite evidence, or escalate to a teacher.

A useful patent distinction is that the graph is not merely a citation display. It is a control structure: an unsupported claim prevents a particular pedagogical action or forces an abstention. Evaluate claim support, false abstention, response latency, and learning outcomes. This addresses the survey's warning that learners may internalize misinformation and that self-checking alone is inadequate [10].

### 3. Conflict-Aware Versioned Learning Graph

Maintain a versioned graph linking learning objectives, concepts, Bloom levels, source documents, assessments, and learner evidence. When a source changes or two sources conflict, the system identifies affected claims and affected learner states, invalidates only dependent tutor actions, and schedules a targeted recheck rather than rebuilding the entire course index.

The novel combination is dynamic knowledge maintenance plus learner-state repair. The system can tell a student, "This explanation changed; recheck this concept," while preserving unrelated mastery evidence. A patent claim could cover dependency propagation from source-version conflict to retrieval filtering, mastery uncertainty, and reassessment selection. This directly targets the educational RAG survey's open issue of static knowledge bases that do not automatically incorporate new knowledge [10].

## Competitor Boundary Map: What Is Already Public

| Product | Publicly documented capabilities | Do not claim as new | Not publicly documented on the reviewed pages |
|---|---|---|---|
| Khanmigo | Uses recent problem history; reviews prerequisite skills; tracks independent next-item correctness; verifies math; applies answer-giving and interaction guardrails [15] | Learner-aware tutoring, prerequisite remediation, independent mastery checks, math verification, basic guardrails | A public Bloom-by-concept evidence ledger, claim-level provenance graph, dynamic source-conflict repair, or published longitudinal RAG safety experiment |
| Coursera Coach | Mastery-learning approach, frequent assessment, tailored feedback, individualized pacing, interactive practice, and course-aligned instructional activities [27] | Mastery learning, adaptive feedback, pacing, course-grounded coaching | Bloom implementation, knowledge-graph implementation, grounding mechanism, and adaptive-recommendation implementation on the reviewed page [27] |
| Duolingo Max | Roleplay and Video Call are generative-AI speaking features; Video Call supports spontaneous conversation with Lily [150, 151, 263] | Conversational AI practice and AI roleplay | The reviewed evidence does not document Bloom mastery, general-course RAG, claim-level educational provenance, or source-conflict repair |
| EMBIBE | Concept-level knowledge state, deep knowledge tracing, intervention recommendations, a graph of 74,000+ concepts and 2,03,000+ competencies, and Bloom's Taxonomy for understanding/application [33] | Knowledge-graph mastery, Bloom dimension, deep tracing, personalized interventions | The reviewed page does not document a RAG architecture, source-version conflict repair, claim-level abstention, or an independent safety benchmark [33] |
| RinKuzu | Prerequisite knowledge graphs and Bloom's six cognitive levels are used to create adaptive paths from documents [108, 344] | Bloom plus prerequisite graph adaptive paths | The reviewed evidence does not establish deployed learning gains, causal mastery validation, claim-level hallucination control, or dynamic corpus conflict repair |

The table supports a careful claim: these companies may have additional undisclosed or undocumented capabilities. Say "not publicly documented in the reviewed material," not "does not exist." EMBIBE is the closest public competitor on Bloom plus knowledge-graph mastery, so the invention should move above tagging and path generation toward evidence validity, safety, and state repair.

## Features Reviewers Will Call Novel Versus Incremental

| Feature proposal | Likely reviewer judgment | Make it genuinely novel by adding |
|---|---|---|
| RAG chatbot with citations | Incremental | Claim-level entailment, contradiction handling, calibrated abstention, and learning-impact evaluation |
| Bloom-tagged content | Incremental | Online mastery inference with independent-evidence gates and causal next-action ablation |
| Knowledge-graph learning path | Incremental | Versioned conflict repair that propagates source changes into learner-state uncertainty |
| Personalized prompt using history | Incremental | State representation that changes retrieval, pedagogy, safety, and task choice in a measurable loop |
| Hallucination detector | Moderate | Educational harm model, false-abstention analysis, teacher escalation, and delayed learning outcomes |
| Deployed tutor | Potentially strong | Real users, preregistered ablations, independent post-tests, transfer, retention, equity, and reproducible logs |
| Teacher dashboard | Incremental | Evidence-linked intervention queue showing why a state changed and which unsupported claim triggered escalation |

For ACL or EMNLP, emphasize a reusable model, benchmark, dataset, calibration method, or claim-verification algorithm. EMNLP 2026 explicitly lists dialogue and interactive systems, human-centered NLP, NLP applications, question answering, and resources and evaluation as relevant areas [23]. For AIED or LAK, emphasize learning theory, learner-state validity, classroom deployment, and outcomes. For CHI, emphasize the human-AI interaction, teacher control, trust calibration, and failure recovery. For ITiCSE, emphasize computing education outcomes and the classroom intervention rather than a general-purpose NLP architecture.

A strong paper package has five ablations: prompt-only; RAG-only; Bloom-only; safety-only; and the full controller. Add two deployment evaluations: a short controlled intervention and a longer classroom or course pilot. Primary outcomes should include independent pre/post learning, delayed retention, transfer at higher Bloom levels, unsupported-claim rate, false-abstention rate, citation precision, student confidence calibration, help-seeking, teacher workload, and subgroup performance.

## Q1/Q2 2026 Deadlines and Realistic Submission Paths

Because today is **August 18, 2026**, the Q1/Q2 2026 deadlines below are historical. They are useful planning benchmarks, but they are not open main-track opportunities now unless the venue offers a late track or workshop.

| Venue | Verified 2026 deadline/status | Fit for this project | Practical conclusion |
|---|---|---|---|
| ACL 2026 | ARR submission Jan 5; commitment Mar 14; notification Apr 4; camera-ready Apr 19; conference Jul 2-7 [21] | RAG, QA, explainability, human-centered NLP, evaluation [21] | Closed for 2026 main track; target next ARR cycle with the claim-verification or learner-state algorithm |
| EMNLP 2026 | ARR submission May 25; reviewer registration May 27; commitment Aug 2; notification Aug 20; camera-ready Aug 30; conference Oct 24-29 [23] | Strongest listed NLP fit for interactive tutoring, QA, applications, and evaluation [23] | Main deadline passed; as of Aug 18, commitment is also passed; target next cycle or an available workshop |
| NAACL | No reliable official NAACL 2026 CFP/deadline was established in the gathered evidence; search results conflated other years | NLP tutor, evaluation, HCI/NLP | Do not publish a specific NAACL 2026 date without an official CFP; monitor the official ACL/ARR calendar |
| AAAI-26 | Abstract July 25, 2025; full paper Aug 1, 2025; conference Jan 20-27, 2026 [22] | Broad AI system and learning-science contribution | Closed; use AAAI only with a future call or a currently open special track |
| AIED 2026 main track | Abstract Jan 26; paper Feb 2; acceptance Mar 23; camera-ready Mar 30 [34] | Best fit for learner modeling, pedagogy, learning outcomes | Closed main track; AIED also listed an Interactive Events submission May 29 [34], which was the most realistic Q2 route if still open at that time |
| LAK26 | The official evidence gathered did not establish a reliable LAK26 deadline; SoLAR material instead pointed to LAK27 deadlines beginning Sept 21, 2026 | Best fit for learner-state logs, analytics, causal intervention, and equity | Do not invent a LAK26 date; target LAK27 or the Journal of Learning Analytics with a validated deployment dataset |
| CHI 2026 | Metadata Sept 4, 2025; full paper Sept 11, 2025; decisions Jan 15, 2026; publication-ready Feb 6, 2026 [24] | Teacher control, trust calibration, explanation, escalation, interaction design | Closed; target CHI next cycle or a relevant late-breaking/demo track |
| ITiCSE 2026 | Abstract Jan 11; full paper Jan 19; notification Mar 9; conference Jul 13-15 [25] | Computing education intervention and student learning | Closed main paper track; strong future venue if the pilot is in computing education |

The most realistic current strategy is not to force a late 2026 main-track submission. Freeze a patentable technical disclosure before public release, run the pilot, and prepare two papers: an NLP paper on the evidence-and-abstention controller and an AIED/LAK/ITiCSE paper on learner outcomes and deployment. Confirm each future CFP directly because deadlines and tracks change.

## Synthesis: The Recommended First Build

The competitive landscape differs along three dimensions. Khanmigo is strongest in product-integrated next-item behavior, prerequisite review, independent correctness, math verification, and guardrails [15]. Coursera Coach is strongest in course-grounded interactive mastery-learning assistance and instructor-configurable objectives and assessment [27]. EMBIBE is strongest in public claims around large-scale concept graphs, deep tracing, intervention recommendations, and Bloom's understanding/application dimension [33]. RinKuzu demonstrates the basic Bloom-plus-prerequisite-graph path concept [108, 344]. Duolingo Max is specialized in conversational language practice through Roleplay and Video Call [150-151, 263].

The non-obvious opportunity is therefore not "an adaptive AI tutor." It is a tutor that knows when its own evidence is insufficient, can show which learner evidence justified a Bloom transition, can repair that state when source knowledge changes, and can select a safe next action. The mechanism is a versioned Bloom-evidence ledger connected to a claim-level provenance graph and a controller that jointly chooses retrieval, response policy, abstention, escalation, and assessment.

Build the smallest publishable system around one subject, one teacher, and one bounded corpus. Use five ablations, independent assessments, delayed retention, transfer, and full safety logs. File a provisional patent only after counsel performs a claims-level prior-art search, especially against adaptive-learning patents [337, 338], RAG patents, and any SkillTree or knowledge-graph work. The paper's central claim should be modest and testable: the controller improves independent learning and reduces harmful unsupported tutoring actions at an acceptable cost in abstention and latency.

## References

1. *Interpretable Difficulty-Aware Knowledge Tracing in Tutor-Student Dialogues*. http://aclanthology.org/2026.bea-1.43.pdf
2. *Adaptive-RAG: Learning to Adapt Retrieval-Augmented Large Language Models through Question Complexity*. https://arxiv.org/abs/2403.14403
3. *Knowledge Graphs and Bloom's Taxonomy: A Complete Guide | RinKuzu*. https://www.rinkuzu.app/blog/knowledge-graphs-adaptive-learning-pdfs
4. *Announcing AI-powered capabilities enabling educators to use Coursera Coach to deliver interactive, personalized instruction - Coursera Blog*. http://blog.coursera.org/announcing-ai-powered-capabilities-enabling-educators-to-use-coursera-coach-to-deliver-interactive-personalized-instruction
5. [KR102258234B1 - personalized and adaptive learning method using artificial intelligence (AI) tutor interface, and system 
        - Google Patents](https://patents.google.com/patent/KR102258234B1/en)
6. *Frontiers | Retrieval-augmented generation for pedagogically aware educational AI: an expert-rated comparison of a prompt-only LLM tutor and an integrated, learner-state-aware RAG tutor*. http://frontiersin.org/articles/10.3389/feduc.2026.1896839/full
7. *Duolingo’s Video Call Offers Realistic Conversation Practice*. http://blog.duolingo.com/video-call
8. [US7089217B2 - Adaptive learning system and method 
        - Google Patents](https://patents.google.com/patent/US7089217B2/en)
9. *Medhas: Advancing EdTech AI with Natural Language Understanding*. https://www.embibe.com/in-en/artificial-intelligence-ai-in-education-articles/medhas/
10. *Retrieval-augmented generation for educational application: A systematic survey - ScienceDirect*. https://www.sciencedirect.com/science/article/pii/S2666920X25000578
11. *(retrieval augmented generation education tutor) - Google Patents*. https://patents.google.com/?q=(retrieval+augmented+generation+education+tutor)
12. *AI tutoring outperforms in-class active learning: an RCT introducing a novel research-based design in an authentic educational setting | Scientific Reports*. https://www.nature.com/articles/s41598-025-97652-6
13. *How AI tutors improved learning in Nigeria*. https://voxdev.org/topic/education/how-ai-tutors-improved-learning-nigeria
14. *knowre*. http://stg.knowre.com/en/product
15. *How Khan Academy Is Building a Better AI Tutor: Our Most Recent Learnings  - Khan Academy Blog*. http://blog.khanacademy.org/how-khan-academy-is-building-a-better-ai-tutor-our-most-recent-learnings
16. [
            A systematic review of AI-driven intelligent tutoring systems (ITS) in K-12 education - PMC
        ](http://pmc.ncbi.nlm.nih.gov/articles/PMC12078640)
17. *Building Contextual Knowledge Graphs for Personalized Learning Recommendations using Text Mining and Semantic Graph Completion*. https://arxiv.org/html/2401.13609v1
18. [US7052277B2 - System and method for adaptive learning 
        - Google Patents](https://patents.google.com/patent/US7052277B2/en)
19. *Duolingo Max Uses OpenAI’s GPT-4 For New Learning Features*. https://blog.duolingo.com/duolingo-max
20. *Adaptive knowledge graph and learning path generation algorithm for artificial intelligence | Discover Artificial Intelligence | Springer Nature Link*. https://link.springer.com/article/10.1007/s44163-026-01379-w
21. *Main Conference - ACL 2026*. https://2026.aclweb.org/calls/main_conference_papers
22. *AAAI-26 Submission Instructions - AAAI*. https://aaai.org/conference/aaai/aaai-26/submission-instructions
23. *Call for Main Conference Papers - EMNLP 2026*. https://2026.emnlp.org/calls/main_conference_papers
24. *Papers - ACM CHI 2026*. https://chi2026.acm.org/authors/papers/
25. *Important Dates – ITiCSE 2026*. https://iticse.acm.org/2026/important-dates
26. *The 64th Annual Meeting of the Association for Computational Linguistics - ACL 2026*. https://2026.aclweb.org/
27. *Coursera Coach: Leveraging GenAI to Empower Learners - Coursera Blog*. http://blog.coursera.org/coursera-coach-leveraging-genai-to-empower-learners/
28. *SkillTree: Scalable Personalized Learning with LLM-Linked Custom Knowledge Graphs | IES*. https://ies.ed.gov/use-work/awards/skilltree-scalable-personalized-learning-llm-linked-custom-knowledge-graphs
29. *Call for Papers – ITiCSE 2026*. https://iticse.acm.org/2026/call-for-papers/
30. *Dates and Venues – ACL Rolling Review – A peer review platform for the Association for Computational Linguistics*. https://aclrollingreview.org/dates
31. *LAK26 Homepage - Society for Learning Analytics Research (SoLAR)*. https://www.solaresearch.org/events/lak/lak26
32. *Advance your learning with Coursera AI*. https://www.coursera.support/s/article/learner-000002224
33. *Solving The Hard Problem Of Tracking A Student's Mastery On Every Concept - EMBIBE - The most powerful AI-powered learning platform*. https://www.embibe.com/in-en/best-education-content/solving-the-hard-problem-of-tracking-a-students-mastery-on-every-concept/
34. [
    Important Dates · Call for Paper · AIED 2026
  ](https://aied-conference.org/2026/call-for-paper/important-dates)
