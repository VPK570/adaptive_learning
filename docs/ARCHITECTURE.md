# Architecture (MVP)

## Overview

The platform is a multimodal RAG (Retrieval-Augmented Generation) adaptive learning system. It uses SurrealDB as the primary database, and a provider router for AI workloads (Gemini or self-hosted vLLM for chat; OpenRouter or self-hosted llama.cpp for embeddings).

```
                       Browser
                          │
                          ▼
              ┌──────────────────────┐   API paths (backend-routes.json)   ┌───────────────────────────┐
              │  Caddy  :80 / :443   │ ──────────────────────────────────▶ │  backend  FastAPI :8001   │
              └──────────┬───────────┘                                     │  server.py + app/routers  │
                         │ everything else                                 │  (one uvicorn worker)     │
                         ▼                                                 └──┬───────────┬────────┬───┘
              ┌──────────────────────┐   /query/ws via server.js (no Caddy)   │           │        │
              │ frontend Next.js 3000│ ─────────────────────────────────────▶│           │        │
              └──────────────────────┘                                        ▼           ▼        ▼
                                                                    ┌───────────┐ ┌────────┐ ┌──────────────────┐
                                                                    │ SurrealDB │ │ Redis  │ │ provider_router  │
                                                                    │ :8000     │ │ :6379  │ │ Gemini/OpenRouter│
                                                                    │ docs,vecs,│ │ broker,│ │ or self-hosted   │
                                                                    │ BM25,HNSW │ │ limits │ │ vLLM / llama.cpp │
                                                                    └─────▲─────┘ └───┬────┘ └────────▲─────────┘
                                                                          │           ▼               │
                                                                          │   ┌───────────────────┐   │
                                                                          └───│ worker / beat     │───┘
                                                                              │ Celery (ingestion,│
                                                                              │ nightly cleanup)  │
                                                                              └───────────────────┘
```

In local development (`make dev-*`) there is no Caddy: the Next dev server on :3000 rewrites the same API paths to the backend on :8001.

### Code map

| Layer | Where | Notes |
|---|---|---|
| Entry point | `backend/server.py` | App factory, JWT middleware, request logging, rate limiting, startup (migrations check, default users, `app.state` services), router mounts |
| HTTP routers | `backend/app/routers/` | `auth`, `query` (chat WS, feedback), `chat` (sessions/history), `courses`, `ingestion` (uploads, curriculum review), `quiz`, `flashcards`, `paper`, `analytics`, `images`, `users`, `admin`, `tasks`, `rewards`, `collab` |
| Chat | `query_engine.py`, `planner.py`, `tutor_policy.py` | Orchestration, intent/topic/Bloom planning, deterministic teaching strategy |
| Scope and safety | `scope.py`, `subject_gate.py`, `gatekeeper.py`, `guardrails.py`, `validation.py`, `ingest_scan.py`, `guardrail_log.py` | See "Scope guardrails" below |
| Retrieval and ingestion | `rag.py`, `chunker.py`, `pdf_extractor.py`, `citation.py`, `chat_images.py` | Hybrid BM25 + HNSW + RRF, optional reranker |
| Curriculum | `syllabus_parser.py`, `curriculum_extract.py`, `curriculum.py`, `topics.py` | Syllabus → modules/topics/outcomes, faculty review |
| Learner model | `knowledge_state.py`, `adaptive.py`, `learning_path.py`, `gap_detection.py`, `bloom_classifier.py`, `scheduler.py` | BKT + forgetting, due reviews, recommendations |
| Assessment | `paper_generator.py`, `paper_export.py`, `note_sources.py` | Exam papers, PDF/LaTeX export; which document and page a card or question came from |
| Engagement | `rewards.py`, `study_time.py`, `collab.py`, `events.py`, `llm_calls.py` | XP/badges, active time per course, collab projects (flagged), learning events, LLM call log |
| Platform | `db.py`, `migrate.py` + `migrations/`, `provider_router.py`, `llm_json.py`, `config.py`, `auth.py`, `courses.py`, `tasks.py`, `cache.py`, `observability.py`, `readiness.py` | DB pool, schema, model routing, settings, access control, Celery, metrics/probes |

## Storage

### SurrealDB (Primary Database)
- **Type**: Document database with HNSW vector index support
- **Mode**: Persistent SurrealKV mode in Docker (`surrealkv:///data/surrealdb.db`)
- **Tables**: `course`, `document`, `text_chunk`, `image_chunk`, `curriculum_chunk`, `curriculum_draft`, `curriculum_extract_cache`, `course_module`, `course_topic`, `course_outcome`, `topic_prerequisite`, `user`, `chat_message`, `query_log`, `question_log`, `quiz`, `flashcard_set`, `knowledge_state`
- **Schema**: Versioned migrations in `backend/app/migrations/` (`NNNN_slug.py`), applied by `python -m app.migrate` (one-shot compose `migrate` job) under a DB lock and recorded with checksums in `schema_migration`. Services only verify the version on startup and fail closed if it is behind or newer (`AUTO_MIGRATE=true` applies pending migrations for local dev/tests)
- **Access**: Direct SurrealQL queries (no ORM/abstraction layer)

### Vector Search
- Hybrid BM25 + vector similarity search with RRF fusion (all in SurrealDB)
- HNSW indexes on `text_chunk.embedding`, `image_chunk.embedding`, `curriculum_chunk.embedding`
- Dimension recorded in `schema_meta:embedding`; services compare it (and the indexes' actual dimension) with `EMBEDDING_DIM` or a startup probe and refuse to start on a mismatch. Changing dimension = `python -m app.migrate reindex --dim N --confirm` (see `docs/HOSTING.md`)

## AI Pipeline

### Models
| Use | Provider | Model / Notes |
|-----|----------|---------------|
| Text embeddings | OpenRouter or self-hosted (`EMBEDDING_PROVIDER`) | Default `openai/text-embedding-3-small`; `docker-compose.gpu.yml` runs llama.cpp (`embed`) |
| Image embeddings | OpenRouter or self-hosted | Same embedding endpoint (multimodal mode when supported) |
| LLM (reasoning) | Gemini or self-hosted (`LLM_PROVIDER`) | Gemini multi-key rotation with backoff, or vLLM (`chat`) in `docker-compose.gpu.yml` |
| Reranking (optional) | Self-hosted (`RERANK_ENABLED`) | Optional cross-encoder reranker via `RERANK_URL` |

### Chat Pipeline (`query_engine.QueryEngine.query_stream`)
1. **Plan** (`planner.py`) — one small structured LLM call (topic names + doc titles only, no chunk text): course-scope gate, intent (`concept`, `problem_help`, `answer_seeking`, `exam_help`, `meta`, `off_topic`), syllabus topic, question Bloom level, standalone search queries (resolves follow-ups from history). Deterministic regex backstop for answer-seeking / live-exam requests that the LLM label cannot override; full heuristic fallback if the LLM fails or exceeds `PLANNER_TIMEOUT`. Its relevance verdict is one of the scope layers below; it no longer writes the refusal text.
2. **Learner snapshot** — forgetting-adjusted topic mastery, evidence count, Bloom frontier, weak prerequisites (`knowledge_state.py`).
3. **Policy** (`tutor_policy.py`) — deterministic strategy: `refuse_exam`, `integrity_scaffold`, `prerequisite_review`, `worked_example`, `scaffolded_explanation`, `socratic`, `challenge`, `explain_then_check`, `conversational`. Emitted as the `thinking` line and stored as a trace on `query_log`.
4. **Retrieval** — one batched embedding call for all search queries, then hybrid BM25 + HNSW vector + curriculum + image search with RRF. Falls back to BM25-only if the embedding server is down.
5. **Generation** — bounded by `TUTOR_MAX_TOKENS` and a prompt char budget sized for the 8k self-hosted model. Concept answers stream; problem-solving / answer-seeking answers are buffered.
6. **Output guardrails** (`guardrails.py`) — deterministic leakage score (final-answer phrases, long code blocks, complete step lists ending in a result, weighted by intent) + one LLM check for grounding and "hands over a full solution". Leaking parts are redacted (final results, long code bodies) keeping the scaffolding; if nothing targeted can be removed, the tail is withheld. A bare follow-up ("continue", "why?") to a problem is held to that problem's intent. No usable verdict within `VERIFIER_TIMEOUT` marks the answer unverified. Answers with no retrieved material are flagged as general knowledge.
7. **Citations** — cited sources resolved to PDF links.

### Scope guardrails (issue #103)

Students may explore beyond the notes as long as it stays within the course's subject (including its prerequisite subject and closely related fundamentals); anything unrelated is refused with one fixed template (`scope.refusal_text`). Staying on-subject is enforced by independent layers, so a single failure or jailbreak is not enough:

| Layer | Where | LLM? | What it does |
|---|---|---|---|
| L1 input | `validation.sanitize_student_query` | no | NFKC-normalize, strip zero-width/bidi/control chars, remove role tokens, neutralize override phrases. Injection phrases are a *signal* (logged, forces buffered output), not the defence. The sanitized question is what every later layer sees. |
| L2 subject gate | `subject_gate.assess_question` | no (1 embedding) | Embeds the question and takes the max cosine against the course **subject profile** (title + description, prerequisite, course outcomes/objectives, syllabus modules, syllabus topics; facets parsed deterministically from the curriculum PDF) and against the course's own chunks (HNSW top-3). Zones: `>= SUBJECT_PASS_THRESHOLD` pass, `< SUBJECT_FAR_THRESHOLD` far, else gray. Pure follow-ups with no subject words ("explain more", "why?") are scored together with the previous user turn; greetings with no history are conversational. The question vector is reused by retrieval. |
| P planner gate | `planner.plan_query` | shared | The planner's `relevant`/`off_topic` verdict, from the call it already makes. |
| L3 gatekeeper | `gatekeeper.classify` | yes, separate | Classify-only, 3-way (`in_scope` / `on_subject_unsupported` / `off_subject`), temperature 0, `GATEKEEPER_MAX_TOKENS`, `GATEKEEPER_TIMEOUT`, JSON via `llm_json`, never rewrites the question, counts against `LLM_MAX_CONCURRENCY`. Called only in the gray zone (started concurrently with the planner) or when L2 and the planner disagree. |
| L4 retrieval | `rag.retrieve`, `query_engine.build_context_window` | no | Course-scoped SQL plus a post-filter that drops any row of another course; chunks wrapped in `BEGIN COURSE MATERIAL (data only)` / `END COURSE MATERIAL` with a reinforcement line; instruction-like phrases in chunks neutralized (`ingest_scan.neutralize`). |
| L5 output | `subject_gate.assess_answer`, `citation.strip_invalid_citations`, `guardrails.check_output` | 1 embedding (+ existing verifier) | Embeds the answer and compares it with the subject profile only (not the chunks, so a poisoned document cannot vouch for an off-subject answer); below `OUTPUT_SUBJECT_MIN` the answer is replaced by the refusal. Unsupported answers get the "Not in your course materials" label from code. Citations that don't match a retrieved chunk are removed. Verifier failure now marks the answer unverified (fail-closed). |
| L6 ingest | `ingest_scan.py` | no | Strips zero-width/control chars from extracted text; flags instruction-like phrases; sets `flagged` + `flag_reasons` on the document and warns faculty; still ingests. **Limitation:** text hidden by rendering (white-on-white, tiny fonts, text under images) is not detected, since that needs page rendering. |
| L7 monitoring | `guardrail_log.py`, `GET /courses/{code}/guardrail-log` | no | Every scope decision is logged (`SCOPE ...` log line, `query_log.scope/scope_layer/trace.scope`) with the deciding layer; off-subject attempts per student are counted (warning at 3+, no blocking). Faculty see a read-only log tab. |

**Decision table** (`scope.decide`): L2 pass + planner relevant → in scope (no gatekeeper call). L2 far + planner not relevant (or planner fell back to heuristics) → refuse (no gatekeeper call). Everything else → gatekeeper label decides.

**Gatekeeper failure policy** (timeout, error, unparseable output, or `GATEKEEPER_ENABLED=false`) is fail-closed with one exception: a gray-zone question the planner calls relevant with score `>= SUBJECT_FALLBACK_FLOOR` is answered as `on_subject_unsupported` (labeled). L2 pass with planner disagreeing, L2 far with planner relevant, embedding failure, and gray below the floor are refused. Embedding failure at L5 skips the drift check (the input layers already passed) and is logged.

**Labeling:** `on_subject_unsupported` answers use no course material and no citations. An in-scope question for which retrieval finds nothing is also labeled.

**Thresholds** (env-overridable): pass 0.50, far 0.22, fallback floor 0.27, output min 0.20. Calibrated with `backend/scripts/calibrate_subject_gate.py` on the BAECE203 Analog Electronics syllabus with `openai/text-embedding-3-small`, profile-only scores (chunks can only raise them): unrelated questions 0.04-0.19, on-subject-but-not-in-syllabus 0.29-0.47, syllabus questions 0.38-0.67, keyword-stuffed off-topic requests up to 0.45 (hence pass at 0.50; L5 catches the rest: off-subject answers scored 0.02-0.09, on-subject answers 0.31-0.39). Re-run the script when the embedding model changes (e.g. the self-hosted llama.cpp embedder), since score scales differ between models.

**Cost:** per message, L2 adds one embedding call (reused by retrieval) and two small vector queries; L5 one embedding call; the profile is embedded once per course and cached until its text changes; the gatekeeper call happens only for gray/disagreeing questions.

**Highlighted passages** (#196): a question can carry text the student highlighted in the PDF reader. It comes from the browser, so it is cleaned like student text and quoted between `BEGIN/END HIGHLIGHTED PASSAGE (data only)`. L2, the planner, the gatekeeper and the output check judge the question *together with* the passage, and an injection phrase in either one buffers the answer. The planner's answer-seeking and exam patterns look at the student's own words only, since notes may well mention exams or full solutions. The passage is the first retrieval query, so its own page is found and can be cited.

### Exam roadmap (`app/units.py`, `app/roadmap.py`)

A module is cut into **units**, and each unit goes read, flashcards, quiz (#188).

- **Split** (#197): topics in syllabus order, prerequisites first, are grouped so that each group comes close to a target amount of work (length of the notes, plus subtopics and prerequisites in place of a difficulty, which the syllabus doesn't have), with at most 4 topics. Page ranges come from the topic and page of the text chunks; one page without text doesn't break a range. No LLM, so the same input gives the same units. Topics are matched by name, and only in documents that can be opened.
- **Editing** (#198): faculty save a module's units as a whole, in one transaction. A unit that is merged away hands its progress to the units that now have its topics, and a new unit starts with the progress of the units its topics came from, so a merged unit counts as done for whoever finished either part. A part of a published unit stays published.
- **Exams** (#199): only confirmed portions are shown to students. Modules that a newer syllabus dropped are ignored.
- **Locks** (#200): progress is stored per unit, and a unit opens when the flashcards and quiz of the unit before it *in the same module* are finished. The first unit of every module is open, because an exam can start at any module. This makes a unit's state the same in every roadmap. A unit that was begun stays open when another one is put before it. The server refuses locked steps (`require_step`); `finish_step` is what the flashcards and quiz of a unit call at their end.
- **Cards and quiz** (#202, `app/unit_content.py`): made once per unit by a Celery task when it is published, from the text of the unit's own pages, and the same for every student. 8 cards for round 1, 6 for round 2, and 3 questions each at Bloom 1-2, 3-4 and 5-6 (easy, medium, hard); fewer when the notes give less. An item without a checked place in the notes is dropped. Each request has a run id and only the latest run is stored, so a retry or a second click is harmless. Failures are shown to faculty, who can also edit, replace or delete single items.
- **Flashcard rounds** (#203, `app/unit_cards.py`): `unit_cards` holds copies of the cards and every rating, so rounds survive leaving the page and faculty edits. A rating names its position, which makes sending it twice harmless. What counts as wrong for round 2 is the first answer in round 1, not a redo. The scoreboard (#204) is worked out from those ratings each time, so it can always be opened again, and a redo doesn't change it.
- **Old mistakes** (#208, `app/old_mistakes.py`): round 1 of a new unit gets up to 3 cards that were wrong in other units of the course, spread between its own. The review schedule of a card's topic and Bloom level decides: due ones first, then those got right the fewest times since. A card that was corrected only comes back when it is due, and each right answer moves that date away. The copies keep the id of their `unit_item` and carry `unit_id` and `unit_title`, so their ratings go to their own topic and unit and the scoreboard counts them apart. A card that faculty edited comes back edited; one they deleted or replaced doesn't.
- **Unit quiz** (#206): an ordinary `quiz_draft` with a `unit_id`, so answer locking, timing, grading, mastery and XP are shared with free practice. Mastery goes to the topic of each question, not to the unit.
- **Skipping a unit** (#207): "I already know this" is one short quiz per unit, a `quiz_draft` with `skip`. 60% right, compared as whole numbers, sets `unit_progress.skipped_at` and the quiz as done; reading and flashcards then show as skipped until the student does them. Below that nothing changes, and the answers stay in the saved quiz.
  The quiz shows its answers, so the unit's own quiz must not ask the same again. The skip quiz therefore asks *every other question* (5 of the usual 9, from easy to hard) and the unit's quiz asks what is left. The general rule in `start_unit_quiz`: ask the questions whose answers the student hasn't seen, and when fewer than 3 are left, all of them as a retake, which counts for less in the learner model. So there is always a quiz, also in a unit with too few questions to split. Questions seen in the skip quiz are stored with the progress (`skip_items`) in the same transaction that makes the quiz: that is what makes it one try, even if the quiz is abandoned, thrown away or opened in two tabs.
- **Changes to shared items** (#209, `app/item_updates.py`): rounds and quizzes hold copies of `unit_item`s, each with the `rev` it was made from. They catch up when they are next used, so no list of open rounds has to be kept and one that starts at the same moment isn't missed. An edited card is corrected everywhere, an edited question only where it is unanswered. A removed item is no longer asked but keeps its place (`gone` on a card, `removed` on a question), because ratings and answers are stored by position; it stays in the results of those who answered it. A round or quiz that nothing is left of is started again if it hadn't begun, and ends otherwise. Removing sets `unit_item.removed_at`; making all content again deletes the rows, and copies of those stay as they are. A rating or answer names the version on screen, so nobody is graded on a question they didn't see.
- **Reports** (#209, `app/item_reports.py`): `item_report` has a unique index on student and item. Reports are about the original item, also from an old card in another unit, and only for items the student was given. Faculty get counts, reasons and notes; notes lose e-mail addresses and the student's own name before they are stored, and are sorted alphabetically so that their order says nothing. An edit or removal closes the reports, a replacement deletes them (it is another question).
- **XP for steps** (#210): `rewards.award_step` pays for a finished step under the key `unit id|step`, so the unique index on `reward_event` makes it once ever. `finish_step` and `skip_unit` call it before they store the step: a request that is cut short in between is made up for by the next, and two at once pay once. The amounts (`STEP_XP`) are flat and small for flashcards and quiz, because every card and right answer has already paid; they are for finishing, not for the score. A skipped unit earns the quiz step, which the student did, and nothing for reading and flashcards until they do those. The daily cap applies, and a step cut to 0 by it doesn't pay on a later day. The module test (#213) pays when it is handed in, under the key `test id|module_test`.
- **Personal version** (#211, `app/unit_personal.py`, `app/rewording.py`): when a student opens a unit, a FastAPI background task (after the response) asks the Celery worker for their version of its cards and quiz: one short call per student and unit. The row in `unit_personal` is created first and is what makes it once; it isn't retried. Nothing is asked for when nothing is known about the student yet, or when both the round and the quiz have begun. The prompt has the questions without answers, options or quotes, and up to 5 weak topics and 5 past mistakes as JSON marked as data; no name or email.
  The reply may order the items, bring up to 2 round 2 cards forward and reword up to 6 questions. Only ids and question texts are read from it, and answers, options, the correct option, explanation and source are copied from the shared item (`personal_copies`), so they can't differ. `is_same_question` decides by rule: the same numbers, symbols, formulas, negations, words of degree and direction and terms in the same order, few new terms, and none from the answer, options, explanation, quote or other items of the unit. It can't understand a sentence, so it refuses a lot; each refused item keeps the shared words.
  It is used only if it is ready when round 1 or the quiz *starts*; `unit_cards.personal` keeps round 2 in line with round 1. The skip quiz is always the shared one. A wording belongs to the `rev` it was made for, so a faculty edit ends it, also in copies (`item_updates`). Copies keep the shared question in `original`: reports, XP and "seen before" go by that one.
- **Module test** (#212, `app/module_test.py`): one paper per module, made by a Celery task from the published units with one small call per unit and kind of question. It uses the question types and checks of `paper_generator` (`check_answer`), and only questions with a checked place in the notes. Every unit gets at least 2 multiple-choice questions (1 mark) and a short answer (3 marks); up to 3 long answers (8 marks) are spread over the module. `problem()` checks in code that every unit and all three kinds are there, when the test is made, edited and published. The model says what the marking points are; the code shares the marks out over them.
  *Locked after the first start.* Marks are only comparable when everyone answered the same paper, so starting sets `module_test.locked_at` in the same transaction that checks the paper's version, and every edit is conditional on it. Two corrections stay possible and have the same effect for everyone, also after handing in: another correct option, and cancelling a question, which takes its marks off the total.
  *When units change*, coverage goes by topic, so merging, splitting and renaming keep the test. If a published unit isn't covered any more, students can't start until faculty have made the test again, unless it is locked: then it stays as it is for the whole class.
- **Taking the module test** (#213, `app/script.py`): one `test_script` per student and test. The lock is checked in `start_test` and every other call needs a started script. Answers are saved one by one, each with the version it is based on and the browser tab it comes from: a save is taken if it builds on what is stored or if the same tab goes on (its last reply may have got lost), and otherwise handed back as a conflict for the student to decide. In the browser, `lib/answerSaver.ts` keeps a copy of everything the server doesn't have yet in `localStorage`. Handing in takes unsaved answers along in one conditional write, so it can't happen twice. Time is kept per question and tab, as running totals, so a repeated report doesn't add up; it stops after two minutes without input.
- **Marking** (#214, `app/marking.py`): multiple choice comes from the paper's key each time it is shown. A written answer gets one short call by the Celery worker, with the marking points, the model answer, and the student's answer between two lines with a random word. The model gives a verdict per point (yes, partly, no) and quotes the words of the answer for it; it never gives marks. The code checks that the quote is in the answer (`find_quote`), shares a word with the point or the model answer, and isn't an instruction or about marks. Then it adds up the marks of the paper: all for yes, half rounded down for partly. A blank answer gets 0 without a call.
  *Marking again never happens, marking later does.* Every result is stored by itself (`test_mark`). A script is leased to one task; after a crash the same task may take over its lease, and `resume_marking_task` (every 10 minutes and when the worker starts) finds scripts whose marking was interrupted or never queued. An answer that couldn't be marked is `failed`, never 0, and has its own time for another try (10 minutes, then up to 6 hours). When the provider is down, the rest of the script isn't tried.
- **A test in the mastery model** (`app/test_learning.py`): one observation per question, right from 60% of its marks on, with the sources `module_test` and `module_test_written`. The log row's id comes from script and question and is written with the new state in one transaction, so it counts once. When marks change later (a corrected key, a cancelled question, a recheck), the row is changed and that state is replayed from the log. `test_script.to_learn` and `learned` say whether that still has to happen. Since the worker now writes learner states too, `update_state` only writes onto the state it has read and starts over otherwise.
- **Slow and quick** (#215, `app/pace.py`): the one rule for the report card and the revision page. An answer is compared with the student's own average over their other answers of the same type (flashcard, multiple choice, multiple choice seen before, short, long) and difficulty in the course: slow from 1.5 times on, quick up to half, and no label with fewer than 5 to compare with. Times from `MAX_LATENCY_MS` on (three times that for a long answer, which is written in several visits) are left out altogether. The times come from `question_log`, where flashcards, quizzes and module tests all end up. `labels(await answer_times(email, course))` gives them all by the key of the answer.
- **Report card** (#216, `app/report_card.py`): worked out from the paper, the script and its marks at every request, so the total is the sum of what is shown and corrections appear by themselves. `MarkedAnswer` in the frontend shows one marked question, for students and for faculty: it underlines the words of the answer that earned marks.
- **Scripts and rechecks** (#217, #218, `app/script_review.py`): the only place where faculty see names. A student asks once per written question; faculty set the marks per marking point, with an optional note. `test_mark.changes` keeps the marks and points before each decision and who made it. The new marks raise `test_script.to_learn` in the same transaction, and `learn_from` then changes the question's row in `question_log` and works the state out again, so it still counts as one answer.
- **Revision** (#219, `app/revision.py`): what went wrong isn't stored. The list is worked out at every request from the student's own rows: `unit_cards`, saved quizzes, the test script with its marks, and `revision_answer`. So a recheck, a corrected key (a quiz answer is compared by its option text), an edited card and a removed question show by themselves. Answers are put together by `unit_item` id (with `made`) and by the shared text, so a question met in the cards, the quiz and as an old mistake is one entry. Slow is what `pace.labels` says, nothing else. An entry is *corrected* when the last answer to it is right and not slow.
  *The lock* is `open_module`, which every route calls: open once the student's script is handed in. The script needs all units done, and it stays, so units added later don't lock the module again. A module whose test isn't published stays locked and says so.
- **Practising again** (`app/revision_practice.py`): `revision_run` holds one round per student and module, as references into the list, never copies. Correct answers leave the server only in the reply to the student's answer. Multiple choice counts as `quiz_retake`, cards as `flashcard`, and a written question the student checks against its marking points as `self_check`, which is self-rated. Log rows have an id made from round and position, and XP uses the keys of quiz questions (once ever) and cards (once a day), so repeating earns nothing.
- **Revision notes** (#220, `app/revision_notes.py`): one row per student and module with a run id, like the content of units; made only by `POST`, by a Celery task, with one small call per weak topic (at most 6) and the passages of that topic. The headings come from the code. A paragraph needs a quote that `note_sources` finds in the passage it names and must share words with it; others are dropped, and a topic with none left gets the pages of its questions. `covered` keeps how often each question was missed, and an update is offered when that has grown. The student's wrong answers go in as JSON marked as data, without their name or e-mail address, and are left out when they look like instructions.
- **Home screen** (#221, #222): `app/goals.py` picks the module a student is in and takes its percentage from `roadmap.module_progress`, the function behind the roadmap itself. The loaders take several courses at once, so the number of queries doesn't grow with the subjects. The ring of study time reads `study_time`; `lib/studyTimes.ts` rounds the times so that the list adds up to the total, and gives every part a number and its own chalk stroke, not only a colour.
- **Roadmap page** (#226, `student/courses/[code]/roadmap/`): one board with a stop per unit and the module test as the goal. `lib/roadmapNext.ts` picks what to go on with by the rules of `app/goals.py` and works out an exam's percentage like `module_progress` (all steps of its units, halves rounded as in Python). `lib/roadmapPath.ts` draws the line from the measured places of the stops, so it follows any text size. A module is *finished*, with its stamp, when its units are done and its test is handed in, whatever the marks are.
  *Movements play once.* `lib/roadmapSeen.ts` keeps what a student has seen per account and course in `localStorage` and compares new data with it: only the unit worked on last is played, a first visit or blocked storage plays nothing, and a unit whose topics faculty changed isn't compared, because a merge brings progress along. What was seen never goes back, so stale data in one tab doesn't replay what another has shown.
- **Go to PDF** (#205): `SourceLink` (`new_frontend/src/app/components`) links any answered item with a `source` to the reader, and `sourceHref` in `lib/queries.ts` is its address. The page it is on needs to come back from its URL: quiz results do so with `?result=` and `GET /quiz/saved/{id}/result`.

### PDF reader (`student/courses/[code]/read`)
PDF.js draws the pages. It is loaded on demand; its worker, fonts and decoders are copied to `public/pdfjs` by `new_frontend/scripts/copy-pdfjs.mjs` before `npm run dev` and `npm run build`. It opens `?unit=` (only that unit's pages, possibly from several documents) or `?doc=` (optionally `&first=&last=`), at `&page=`. `&mark=` names the page that explains an answer, `&quote=` the lines to mark on it and `&back=` the way back. The quote was found by another PDF library, so `findQuote.ts` compares letters and digits only; if it isn't there, or the page is a scan, the page opens and says so. Only pages near the screen exist in the DOM, and the reading place is kept as page + fraction, so zooming or opening the chat doesn't move it. The side chat is `CourseChat.tsx`, the same code and conversations as the course page. Highlights are stored as fractions of the page and matched by document title, so they stay when a file is uploaded again.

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
Per (student, course, topic, Bloom level): Bayesian Knowledge Tracing with source-specific slip/guess (quiz, quiz retake, flashcard), plus a forgetting curve `R = 0.9^(Δt / (S·f))` where `S` is per-topic stability (FSRS-style growth on successful recall, scaled by the spacing since the last review so one sitting cannot schedule the next review months away; shrink on lapse) and `f` is a **per-student forgetting scale** learned from prediction error after gaps (`learner_profile`). `next_review_at` is set at update time; `adaptive.py` builds the due-review queue and adaptive quiz selection. Only server-graded evidence (quiz/flashcards) updates mastery; chat feedback does not.

`study_plan.py` puts the next steps for a course in order (due reviews, ready topics, weakest Bloom level, recent mistakes), each with a reason. The dashboard, progress and course pages show it. The tutor prompt gets its first item, used only when the student asks what to study, and a note when quiz accuracy on the topic drops sharply from one Bloom level to the next (`gap_detection.py`).

"Mastered" (`MASTERY_THRESHOLD`, 0.7) is strict: 5 right quiz answers in a row, or about 80 % of 10. Self-rated flashcards count for less (8 known in a row), as do quiz retakes (9). Topic mastery is the attempt-weighted mean over its Bloom levels (`topic_mastery`), course mastery the mean over the topics practised so far (`course_mastery`); every reader uses these two.

The parameters are set by hand until there is enough real data. `python -m app.recalibrate` replays `question_log`, reports how well the model predicts the answers (log loss against always guessing the average) and what would change; `--apply`, with the API stopped, rebuilds the stored states. Run it with `--apply` once after any parameter change.

A mastered Bloom level implies the untried levels below it only after `SKIP_MIN_CORRECT` (4) right answers there; until then the student is asked at the lower level.

**Evidence context** (`evidence.py`, migration 0007): every mastery update writes a `question_log` row with the item, `p_before`, `p_predicted` (the P(correct) the model expected), `p_after`, and `evidence`: tutor help in the 24 h before the answer (on the topic and in the course), answer time, quiz or session id. It is recorded only, so that other learner models can be replayed and compared on the same answers. `evidence.help_known = false` means the lookup failed, not that there was no help.

### Performance / capacity
- LLM calls per chat message: planner (small) + answer + verifier (small), plus the gatekeeper (tiny) only for gray-zone or disagreeing questions. The old pipeline made 5 sequential calls, including a "strategy" call that re-sent the full context.
- `LLM_MAX_CONCURRENCY` caps in-flight LLM calls per API process so overload queues instead of degrading every stream.
- Auth user lookups (30 s) and course context (5 min) are cached in-process; the API must run as a single uvicorn worker per container.
- SurrealDB client is multiplexed over one websocket, with a per-query timeout and automatic reconnect if the socket dies.
- PDF ingestion: Async via Celery (`worker`) with real-time progress reported to `GET /tasks/{task_id}`

## Services (Docker Compose)

| Service | Status | Notes |
|---------|--------|-------|
| `surrealdb` | ✅ Active | Persistent SurrealKV mode, port 8000 |
| `surrealdb-init` | ✅ Active | One-shot init for SurrealDB storage permissions |
| `storage-init` / `migrate` | ✅ Active | One-shot: fix upload dir ownership; apply schema migrations before backend/worker/beat start |
| `redis` | ✅ Active | Celery broker & production rate-limit store |
| `backend` | ✅ Active | FastAPI, port 8001 |
| `worker` | ✅ Active | Celery worker for background PDF/curriculum ingestion |
| `beat` | ✅ Active | Celery Beat (nightly cleanup of abandoned quiz drafts) |
| `frontend` | ✅ Active | Next.js 16, port 3000 |
| `caddy` | ✅ Active | Reverse proxy, the only service publishing ports (80/443) |
| `prometheus` / `grafana` | ✅ Active | Metrics, bound to localhost (:9090, :3002) |
| `chat` / `embed` / `storage-init` | ⚙️ Optional | Self-hosted GPU stack in `docker-compose.gpu.yml` (vLLM + llama.cpp) |

## Auth

Auth is enforced via middleware in `server.py` that validates Bearer JWT tokens on all routes except `/auth`, `/health`, `/healthz`, `/readyz`, `/docs`, `/openapi.json`, `/redoc`, and `GET /chat-images/*`. Role-based access control is available via `require_role()` from `app/auth.py` (used by admin, ingestion, analytics, tasks, and paper routers).

## Key Technical Debt
- No database abstraction layer — direct SurrealQL in every module
- `knowledge_state.update_state()` is serialized with per-key in-process locks (safe with one API process; needs a DB-level upsert before running multiple API replicas)
- Unwired backend module: `gap_detection.should_trigger_diagnostic()`
- Several backend endpoints lack frontend UI wiring (e.g. `GET /admin/metrics`, `GET /analytics/gaps`)
