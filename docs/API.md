# API Documentation

## Overview
RESTful API built with FastAPI. Base URL: `http://localhost:8001` (or backend container).

Auth is enforced via middleware on all routes except `/auth`, `/health`, `/healthz`, `/docs`, `/openapi.json`, `/redoc`, and `GET /chat-images/*` (which requires a signed URL instead). JWT tokens are validated on every request.

---

## Endpoints

### Health

**`GET /health`**

Check service health (SurrealDB, LLM provider, and embedding provider connectivity).

Response:
```json
{
  "status": "ok",
  "version": "1.0.0",
  "dependencies": {
    "surrealdb": "ok",
    "llm (gemini)": "ok",
    "embeddings (openrouter)": "ok"
  }
}
```

**`GET /healthz`**

Lightweight liveness probe returning `{"status": "ok"}`.

---

### Authentication

**`POST /auth/register`**

Register a new student account (requires `ALLOW_SELF_REGISTRATION=true` in env, otherwise returns `403`). Self-registered accounts are always created with role `"student"`; faculty and admin accounts are provisioned via `POST /admin/users`.

Request body:
```json
{
  "email": "student@vit.edu",
  "password": "securepass123",
  "name": "Student Name"
}
```

Response:
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "role": "student",
  "name": "Student Name"
}
```

**`POST /auth/login`**

Login with email/password (uses `OAuth2PasswordRequestForm`).

Form fields:
- `username` (treated as email)
- `password`

Response: same as `TokenResponse` above.

Brute-force throttle: after `LOGIN_MAX_FAILURES` (default 8) failed attempts for one email from one client IP within `LOGIN_LOCKOUT_SECONDS` (default 900), that pair gets `429` with a `Retry-After` header until the window passes. A looser per-IP ceiling (`LOGIN_MAX_FAILURES_PER_IP`, default 200, sized for campus NAT) stops password spraying across accounts. A successful login clears the account's counter. Unknown emails cost the same bcrypt time as a wrong password, so response time does not reveal which accounts exist.

> **Note:** JWT tokens are validated on every request via auth middleware. Protected routes require a valid Bearer token. Tokens carry `iat`; a token issued before the user's last password change (self-service or admin reset) is rejected with `401`, so a password change signs out every other session. The chat WebSocket re-checks this (and expiry/deactivation) before each query.

### Ingestion

**`POST /ingest`**

Upload and enqueue a PDF document for background ingestion (Multipart/form-data). Requires `faculty` or `admin` role.

Fields:
- `file` — PDF file
- `course_code` (default: `"BAECE102"`)
- `topic` (default: `""`)
- `topic_id` (optional) — a curriculum topic id (`id` from `GET /courses/{course_code}/curriculum`); when given it is resolved to that topic's name and wins over `topic`. `400` if it is not a topic of this course.

Response:
```json
{
  "task_id": "celery-task-uuid",
  "status": "PENDING"
}
```
Poll `GET /tasks/{task_id}` for progress and final chunk counts.

Errors (also for `POST`/`PUT /curriculum`): `400` not a PDF, damaged, or needs a password to open; `404` unknown course; `413` over 15 MB or 2000 pages; `415` wrong content type; `503` the task queue is unreachable (nothing was stored, try again). A PDF with no readable text or images fails its task.

**`POST /curriculum`**

Upload and enqueue a curriculum PDF for a course (Multipart/form-data). Requires `faculty` or `admin` role (course owner). A course holds **one** curriculum: if it already has one the response is `409 {"detail": "course already has a curriculum", "replace_endpoint": "PUT /curriculum"}`.

Fields:
- `file` — PDF file
- `course_code`
- `topic` (default: `""`)

Response: `{"task_id": "celery-task-uuid", "status": "PENDING"}`. The task result carries `draft_id`, `method` (`rules` | `llm_fallback`) and module/topic/outcome counts. Topics do **not** go live until the draft is approved. If the syllabus cannot be structured the task fails.

**`PUT /curriculum`**

Same fields as `POST`. Replaces the course's syllabus document and chunks (one transaction) and creates a new pending draft. Live topics change only on approval.

**`GET /curriculum/draft?course_code=`** (faculty owner / admin)

The pending draft: `{draft_id, course_code, doc_title, status, method, created_at, payload}`. `payload` holds `course`, `objectives`, `outcomes[{co_no, text, module_nos, topic_names, evidence}]`, `modules[{module_no, title, hours, assessable, source_text, topics[{topic_name, subtopics, prerequisites, source_quote, method}]}]`, books, experiments and `warnings`. 404 when there is none.

**`PUT /curriculum/draft`** — body `{draft_id, payload}`: save faculty edits (validated) without going live.

**`POST /curriculum/approve`** — body `{draft_id, payload?}`: validate (unique topic names, prerequisites must name extracted topics, CO links must point at existing modules/topics) and atomically replace the live modules, topics, prerequisites and outcomes.

**`POST /curriculum/reject`** — body `{draft_id}`: delete the pending draft; the live curriculum is untouched.

**`DELETE /materials/{course_code}`**

Delete an ingested material document and its text/image chunks. Query param: `filename`. A curriculum with the same title is not touched. `404` if the course has no such material. Requires `faculty` or `admin` role.

**`DELETE /curriculum/{course_code}`**

Delete an ingested curriculum document, its chunks, the live modules/topics/prerequisites/outcomes and any draft. Query param: `filename`. `404` (and nothing is deleted) if the course has no such curriculum. Requires `faculty` or `admin` role.

---

### Query

**`WS /query/ws`**

WebSocket endpoint for real-time tutoring. Authenticate in the handshake by offering the subprotocols `bearer, <jwt>` (browser: `new WebSocket(url, ["bearer", jwt])`); the server accepts with subprotocol `bearer` and sends `{"type": "auth_ok"}`. A missing/invalid token or inactive user is rejected before accept (close code 1008). Then send `{"type": "query", "data": {...QueryRequest}}`. A question about highlighted text carries `passage`: `{"text": "...", "document": "Notes.pdf", "page": 3}` (text up to 1000 characters). It is quoted to the tutor as course material, never as instructions, is judged by the scope guardrails together with the question, and is stored with the question in the chat history. Server frames:

- `thinking` — one line describing the chosen teaching approach (topic, mastery, strategy, target Bloom level)
- `content` — answer text. Confident in-scope concept answers stream in pieces; problem-solving / answer-seeking answers, answers whose scope was settled by the gatekeeper or its fallback, and questions with an injection signal arrive as **one** frame after the output guardrails have run. Answers beyond the course materials start with a fixed "Not in your course materials" label added by the server
- `replace` — the guardrails rewrote an already-streamed answer (redaction, fabricated citation removed, or an off-subject answer replaced by the refusal); replace the whole message text
- `metadata` — `verified`, `verification_reason`, `cited_sources`, `topic`, `intent`, `strategy`, `question_bloom`, `out_of_scope`, `scope` (`in_scope` / `on_subject_unsupported` / `off_subject`), `redacted`, chunk counts
- `done` — `message_id` of the stored assistant message (null if generation failed) and `rewards` (an XP summary, see Rewards; null when the question earned nothing)
- `error` — generic message; provider/internal details are never sent to the client. Per-user limit errors carry a `code` and leave the socket open: `busy` (a query or `regenerate` while one is still running; send `cancel` first) and `rate_limited` (over `WS_QUERIES_PER_MINUTE` in a rolling minute; includes `retry_after` seconds). The query is not queued.

Per-user limits (in memory, `backend/.env`): `WS_MAX_CONNECTIONS_PER_USER=1`, `WS_MAX_RUNNING_QUERIES_PER_USER=1`, `WS_QUERIES_PER_MINUTE=20` (0 disables one). A new connection over the connection limit replaces the user's oldest one, which is closed with code `4000` and reason `replaced by a newer connection`; clients should not auto-reconnect on 4000.

The full decision trace (plan, learner snapshot, policy, scope decision with the deciding layer) and guard results are stored on `query_log` (`scope`, `scope_layer`, `trace.scope`). The tutor's LLM request is stored in `llm_call` (`trace.llm_call_id` links them) and the turn is logged as a `chat_question` learning event.

**`POST /chat/feedback`**

Record whether an answer was helpful (`question`, `course_code`, `helpful`). Logged as a `learning_event`; it does **not** change mastery (satisfaction is not evidence of knowledge) and earns no XP. `POST /chat/message/{id}/feedback` (thumbs on a stored message) is logged the same way.

**`GET /pdfs/{course_code}/{filename}`**

Serve an uploaded course PDF file. Requires auth and access to the course (`403` otherwise). Supports `Range` requests, which the reader uses to download a document in parts.

---

### Quiz

**`POST /quiz`**

Generate quiz questions for a topic. Accepts optional `bloom_levels` list (`1`–`6`). The topic is normalised to the matching syllabus topic when there is one. The quiz (with answer key) is stored server-side as a `quiz_draft`.

Request body:
```json
{ "course_code": "BAECE102", "topic": "Flip-flops", "count": 5 }
```

Pickers send `topic_id` (a curriculum topic id) instead of, or alongside, `topic`; the server resolves it to the topic and its module, and answers `400` when the id is not a topic of this course. Without `topic_id`, `topic` must be non-empty.

Response:
```json
{
  "quiz_id": "quiz_draft:abc123",
  "topic": "Flip-flops",
  "adaptive": false,
  "questions": [
    {
      "question": "What is the output of an SR latch when S=1, R=0?",
      "options": ["Q=1, Q'=0", "Q=0, Q'=1", "Q=1, Q'=1", "Q=0, Q'=0"],
      "correct_index": 0,
      "explanation": "When Set is active high...",
      "bloom_level": 1,
      "q_index": 0,
      "user_answer_index": -1,
      "is_correct": false
    }
  ]
}
```

**`POST /quiz/adaptive`**

Same response shape, but the learner model picks the topic and Bloom levels: overdue spaced reviews first, then the next topic whose prerequisites are mastered, then the weakest topic. Body: `{ "course_code": "...", "count": 5 }`. Response adds `reason` (`spaced_review_due`, `ready_next_topic`, `weakest_topic`, `not_started`, `maintain_lowest`) and `bloom_levels`.

**`GET /review/due`**

Query param `course_code`. Returns `{ "due": [{topic, mastery, overdue_days, bloom_level, bloom_levels}], "recommended": {topic, reason, bloom_levels, mastery, frontier_bloom} }`.

**`POST /quiz/save`**

Submit answers. Body: `course_code`, `topic`, `questions` (each with `user_answer_index`), and `quiz_id` (the `quiz_draft:*` id of the attempt: a newly generated quiz, or a retake started with `POST /quiz/saved/{quiz_id}/retake`). A `quiz:*` id gets `409`. The **server grades** against its stored answer key and only then updates knowledge state (BKT + forgetting; retakes count as weaker evidence). `score` / `is_correct` sent by the client are ignored. Each question may carry `latency_ms`; the time recorded by `/quiz/answer` wins. The response includes `avg_latency_ms`. A request without `quiz_id` is rejected (400); saving is idempotent per draft: a repeat (e.g. a retry after a lost response) returns the stored result with `rewards: null` and changes nothing. Response: `{id, status, score, total, questions, rewards, skip}` with server-graded questions; `rewards` is the XP summary (see Rewards) and `skip` is only set for the quiz that can skip a unit.

**`POST /quiz/answer`**

Body `{quiz_id, q_index, answer_index, latency_ms?}`. Grades one question and reveals its key, explanation and `source` (same shape as on flashcards; `null` when unknown). No response carries a question's source before it is answered. `quiz_id` must be a `quiz_draft:*` attempt (a saved `quiz:*` id gets `409`: start a retake first). The first answer to each question is locked (first attempts and retakes alike, so a revealed key can't be used to change it) and logged once as a `quiz_question_answered` learning event with its time (`latency_ms`: the client-measured time on the question, clamped to 0–600000, or the server-measured time since the previous answer when none was sent; `server_latency_ms`: the server's own measure). Earns no XP by itself: XP comes from the graded save.

**`GET /quiz/saved`**

List saved quizzes for a course, newest first. Query param: `course`. Requires auth. Questions are never included (they hold the answer key). `root_id` is the first attempt a retake chain started from, so the client can group retakes; `avg_latency_ms` is the mean time per answered question (null for quizzes saved before timing was recorded).

Response: JSON array:
```json
[
  {
    "id": "quiz:abc",
    "root_id": "quiz:abc",
    "retake": false,
    "avg_latency_ms": 14200,
    "course_code": "BAECE102",
    "topic": "Flip-flops",
    "score": 4,
    "total": 5,
    "question_count": 5,
    "bloom_levels": [3, 4, 2, 5, 3],
    "created_at": "2026-08-01T..."
  }
]
```

**`GET /quiz/saved/{quiz_id}`**

Questions of one saved quiz, without the answer key: `{quiz_id, topic, bloom_levels, questions}`. Read-only preview; answering needs a retake.

**`GET /quiz/saved/{quiz_id}/result`**

The results of a quiz the student handed in, to come back to: what `/quiz/save` returned (without `rewards`) plus `topic`, `course_code` and `bloom_levels`. Owner only; `404` for anyone else and for a quiz that isn't handed in yet.

**`POST /quiz/saved/{quiz_id}/retake`**

Start a retake: creates a new `quiz_draft` with the same questions (answer key kept server-side) and returns `{quiz_id, topic, bloom_levels, questions}` with the draft's id. Answer and save it like a first attempt. A saved retake is stored with `retake_of` set; it feeds knowledge tracing as weaker evidence (`quiz_retake`), earns XP only for questions never answered correctly before, and does not count toward quiz badges. A quiz saved with every question blank earns nothing and counts toward no streak or badge.

**`GET /quiz/open`**

The student's latest unsaved quiz (`quiz_draft`) in a course from the last 24 hours, or `null`. Query param: `course`. Response: `{quiz_id, course_code, topic, adaptive, retake, reason, bloom_levels, answered, total, created_at}`.

**`GET /quiz/open/{quiz_id}`**

Load an unsaved quiz to resume it (owner only, else 404). Same fields as above plus `questions`: answered ones carry `user_answer_index`, `is_correct`, `correct_index`, `explanation`, `source` and `latency_ms`; unanswered ones carry no key, explanation or source.

**`DELETE /quiz/open/{quiz_id}`**

Discard an unsaved quiz owned by the current user.

**`DELETE /quiz/saved/{quiz_id}`**

Delete a saved quiz owned by the current user.

---

### Flashcards

**`POST /flashcards`**

Generate flashcards for a topic. Accepts optional `bloom_levels` list (`1`–`6`).

Request body:
```json
{
  "course_code": "BAECE102",
  "topic": "Karnaugh Maps",
  "count": 5
}
```

As with `/quiz`, `topic_id` may be sent instead of `topic` (also accepted by `POST /flashcards/save`); an id that is not a topic of this course is `400`.

Response: JSON array (each includes `bloom_level`):
```json
[
  {
    "question": "What is a K-map?",
    "answer": "A graphical method to simplify boolean expressions...",
    "bloom_level": 2,
    "source": {"document_id": "document:abc", "document": "DLD Notes.pdf", "page": 12, "quote": "a graphical method to simplify"}
  }
]
```

`source` is where in the notes the card came from. `quote` is only there when it was found word for word in the passage the model named; `source` is missing when the model named no passage, and on decks made before it was recorded. `document_id` changes when a file is uploaded again; `document` (its title) doesn't.

**`POST /flashcards/save`**

Save a generated flashcard set for the current user. Each card's `source` is checked against the course's notes again: an unknown document or page drops it, a quote that isn't on that page drops the quote.

**`GET /flashcards/saved`**

List saved flashcard sets for a course. Query param: `course`.

**`DELETE /flashcards/saved/{set_id}`**

Delete a saved flashcard set owned by the current user.

**`POST /flashcards/saved/{set_id}/review`**

One card as the student rates it: `{card_index, rating: "again"|"good", session_id?, latency_ms?, client_ts?}`. Logged as a `flashcard_reviewed` learning event and applied to mastery; a card repeated within the same `session_id` is ignored (`recorded: false`). Response `{card_index, recorded, rating, session_id, rewards}`.

**`POST /flashcards/saved/{set_id}/record`**

Record a flashcard study session (updates the set's totals). `results` is optional; when provided, each card is handled like a `/review` call in `session_id` (cards already reviewed in that session are skipped). A `session_id` counts toward the totals once per set, however often it is sent. The study page sends cards one by one through `/review` and then calls `/record` without `results`.
```json
{
  "known_count": 4,
  "total": 5,
  "results": [true, true, false, true, true]
}
```

Response:
```json
{
  "id": "set_id",
  "times_studied": 3,
  "best_recall": 80,
  "last_recall": 80,
  "status": "recorded",
  "rewards": { "xp_awarded": 4, "xp_total": 120, "level": 3, "streak_days": 2, "new_badges": [], "duplicate": false, "capped": false }
}
```

---

### Rewards

XP, streaks, badges and leaderboards (#99). Always on, students only, awarded on the server from server-graded data. Rewards never gate content and nothing is ever taken away; a missed day just restarts the streak.

| Action | XP | Idempotency key |
|---|---|---|
| Correct quiz answer (graded at `/quiz/save`) | 5 × Bloom level | the question's text: once per question, ever (retakes and regenerated quizzes earn nothing new) |
| Flashcard review | 1 | card text + UTC day; flashcard XP also capped at 50/day |
| Tutor question, answered and on-subject | 2 | question text + UTC day; capped at 10/day |
| Streak bonus at 3 / 7 / 14 / 30 days | 10 / 25 / 50 / 100 | the day; on top of the daily cap |
| Chat feedback (thumbs) | 0 | — |

Daily cap: 200 XP per student per course per UTC day. Every award is one row in `reward_event`, unique on `(user, course, source_type, source_id, kind)`, so a retried or replayed request never pays twice; the per-course total (`student_reward`) is updated in the same transaction. Each award is also logged as a `reward_awarded` learning event.

Actions that earn XP return a summary: `{xp_awarded, xp_total, level, streak_days, new_badges, duplicate, capped}`.

A step of the roadmap pays once per student when it is finished: reading 10 XP, flashcards 5, quiz 5, on top of what cards and answers earn by themselves. The response that finishes it has a `step_reward`: the same summary plus `step`. Skipping a unit earns the quiz step only.

**`GET /rewards/me?course_code=`** (students) — `xp_total`, `level`, `xp_into_level`, `xp_for_next_level`, `progress`, `streak_days`, `best_streak`, `active_today`, `xp_today`, `daily_cap`, earned `badges`, `badges_total`, `recent_events`.

**`GET /rewards/badges?course_code=`** (students) — the 10-badge catalog with `earned` / `earned_at`, and `progress` (`{current, target}`) on unearned badges that are reached step by step.

**`GET /rewards/leaderboard?course_code=&period=week|all`** (anyone with access to the course) — top 20 by XP (`week` = since Monday 00:00 UTC). Entries are `{rank, display_name, xp, is_me}` plus `me` (the caller's own entry, even outside the top 20) and `participants`. No opt-out. `display_name` is the account's name; when the account has no real name (the stored name is the email, its local part, or contains `@`), it is `Student NNNN`, from a hash of the account's random id. Emails and anything derived from them are never returned.

---

### Exam Paper Generation

**`POST /generate-paper`**

Generate an exam paper with Bloom's taxonomy levels (accepts optional `bloom_levels`). Requires `faculty` or `admin` role.

Request body:
```json
{
  "course_code": "BAECE102",
  "duration_mins": 180,
  "difficulty": "Mixed",
  "topics": ["Counters"],
  "topic_distribution": {"Counters": 100},
  "difficulty_distribution": {"easy": 30, "medium": 50, "hard": 20},
  "sections": [
    {"name": "Section A", "question_type": "mcq", "count": 10, "marks_per_question": 2},
    {"name": "Section B", "question_type": "short_answer", "count": 6, "marks_per_question": 5},
    {"name": "Section C", "question_type": "long_answer", "count": 5, "marks_per_question": 10}
  ],
  "top_k": 10
}
```

`topic_ids` (curriculum topic ids) and `topic_id_distribution` (marks per topic id) may be sent instead of `topics` / `topic_distribution`; they are resolved to topic names server-side and `400` if any id is not a topic of this course.

`total_marks` is derived from the sections. The generated paper is validated against the blueprint (section types, question counts, marks, answer keys) before returning.

Response: `{course_code, total_marks, duration_mins, sections: [{name, question_type, questions: [{question, options?, answer, marks, taxonomy, difficulty}]}]}`.

**`POST /export-paper`**

Export a generated paper. Body: `{"format": "pdf" | "latex", "paper": {...}}`. Returns the PDF or `.tex` file as an attachment.

---

### Course Management

Courses have an `owner_email` (the faculty member who created it; admin-created courses are owned by the admin). Visibility is role-scoped:

- **Admin:** all courses.
- **Faculty:** only courses they own. Course content/analytics/ingestion routes return `403` for other faculty's courses.
- **Student:** only courses assigned to them by an admin. Unassigned students get an empty list; course-scoped routes return `403`.

**`GET /courses`**

List courses visible to the caller with stats (document count, chunk count, enrolled student count, total queries). `owner_name` is the faculty's name, or `null` when the course has no faculty (also on the single course, create and update).

**`GET /courses/{course_code}`**

Get a single course with detailed stats including document list. Returns `403` if the course is not visible to the caller.

Response:
```json
{
  "course_code": "BAECE102",
  "course_name": "Digital Logic Design",
  "description": "...",
  "icon": "circuit",
  "owner_email": "faculty@test.com",
  "owner_name": "Asha Rao",
  "doc_count": 5,
  "chunk_count": 342,
  "documents": [
    {
      "name": "DLD Notes.pdf",
      "file_url": "/pdfs/BAECE102/DLD%20Notes.pdf",
      "file_size": 1048576,
      "doc_type": "material",
      "topic_analysis": {}
    }
  ]
}
```

**`GET /courses/{course_code}/topics`**

Get structured topics extracted for a course.

**`GET /courses/{course_code}/units/{unit_id}`**

A roadmap unit and the pages to read in it, in order. Students get published units only (`404` for a draft, `403` while the unit is locked); `read` says whether they have finished reading it. A document that was uploaded again is found by its title; pages of a deleted document are left out.

```json
{"id": "unit:abc", "title": "Diodes", "module_no": 1, "read": false,
 "pages": [{"document": "Notes.pdf", "file_url": "/pdfs/BAECE102/ab12.pdf", "first": 4, "last": 9}]}
```

**`GET /courses/{course_code}/roadmap`**

Students only: every module with its published units, which modules each exam covers, and the student's XP and streak in the course. A step is `done`, `skipped`, `open` or `locked`; a skipped step counts as finished, but can still be done. `skipped` on the unit: it was skipped and not studied since. `skip` is the student's one try at skipping it: `open`, `started` (its quiz can be finished) or `null`. `last_at` is when the student last finished something in the unit, or `null`: with it the page goes on in the module that the home screen names. The modules of an exam that isn't confirmed are left empty. `test` is the module test, `null` for a module without units. Its `state` is `locked` (`units_left` says what has to be done), `making` (nothing to take yet), `open`, `in_progress`, `marking` (handed in) or `ready` (the report card is). `unmarked` is the number of written answers without marks; once `ready` these are ones whose marking failed and is tried again.

```json
{"modules": [{"module_no": 1, "title": "Diodes", "percent": 33, "units": [
   {"id": "unit:abc", "title": "Junctions", "topics": ["Junctions"],
    "steps": {"read": "done", "flashcards": "open", "quiz": "locked"}, "skipped": false, "skip": "open", "last_at": "2026-12-20T09:12:44Z"}],
   "test": {"state": "locked", "units_left": [{"id": "unit:abc", "title": "Junctions"}], "questions": 0, "marks": 0, "unmarked": 0, "score": null, "submitted_at": null}}],
 "exams": [{"name": "CAT1", "modules": [1, 2], "confirmed": true}],
 "rewards": {"xp_total": 135, "streak_days": 4, "active_today": true}}
```

**`POST /courses/{course_code}/units/{unit_id}/read`**

Students only: "Done reading". Opens the unit's flashcards and returns the roadmap, plus `step_reward`: what this earned, the first time. `403` while the unit is locked. There is no such call for flashcards and quizzes: finishing them on the server does it.

**`GET /courses/{course_code}/units/{unit_id}/flashcards`**

Students only: where they are in the unit's flashcards. The first call starts round 1. `403` while the step is locked. The order, up to two extra cards in round 1 and the wording of some questions can be the student's own; `item_id` is always the shared item. A lap is a round, or its wrong cards once more; `results` has the ratings so far.

```json
{"status": "ready", "unit": {"id": "unit:abc", "title": "Junctions"}, "lap": 0, "round": 1, "redo": false,
 "cards": [{"item_id": "unit_item:x", "rev": 0, "question": "...", "answer": "...", "from_unit": null, "source": {"document_id": "...", "document": "Notes.pdf", "page": 4, "quote": "..."}}],
 "results": [true], "wrong": 1, "round_2": {"wrong": 1, "new": 6}, "finished": false, "scoreboard": null}
```

`from_unit` is the title of the earlier unit an old mistake comes from. `source` is `null` until the card is rated: its quote can give the answer away. `wrong`, `round_2` and `finished` say what can come next, once the lap is over. Once finished, `scoreboard` has every card with its `topic`, `source`, `from_unit`, `rounds` (known in round 1 and 2, `null` when it wasn't asked), `result` (`right`, `corrected`: wrong in round 1 and right in round 2, or `wrong`), `redone` (still wrong, but right in a later redo) and `gone` (faculty took it out after it was rated), and `ms`, the time both rounds took. With no cards yet the answer is `{"status": "making" | "failed", "unit": ...}`.

**`POST /courses/{course_code}/units/{unit_id}/flashcards/rate`**

Body `{"lap": 0, "position": 1, "known": true, "latency_ms": 2300, "item_id": "unit_item:x", "rev": 0}`: rate the next card. Returns the same as the `GET`, plus `rewards`. The answer that finishes the step has its part of them in `step_reward` too. A card that was already rated keeps its rating. `item_id` and `rev` (optional) say which card the student was looking at: if faculty changed it or took it out meanwhile, nothing is rated and the answer has what is there now. The last card of round 2 opens the quiz.

**`POST /courses/{course_code}/units/{unit_id}/flashcards/next`**

Body `{"after": 0, "redo": false}`: after lap 0, start round 2 (the cards that were wrong in round 1 plus new ones), or with `redo` the wrong cards of that lap again.

**`POST /courses/{course_code}/units/{unit_id}/quiz`**

Students only: the quiz of the unit, in the format of `GET /quiz/open/{quiz_id}` plus `status`. Picks up the one left open, else starts an attempt. Answer and save it with `/quiz/answer` and `/quiz/save`; saving it with every question answered opens the next unit, whatever the score. It asks the questions the student hasn't seen the answers of; when fewer than 3 are left it asks all of them, as a retake.

Questions of a unit have an `item_id` and a `rev`. Send `rev` with `/quiz/answer`: `409` means that faculty changed the question or took it out while it was on screen, and the quiz has to be loaded again. `q_index` is a question's place in the quiz as stored, so it has gaps where questions were taken out.

**`POST /courses/{course_code}/units/{unit_id}/skip`**

Students only: "I already know this", in the format of `POST .../quiz` with `skip: true`. Starts the quiz that can skip the unit, or picks up the one left open (24 hours). There is one try per unit, which is used up when it starts: `403` after that, while the unit is locked, and once its own quiz is open. Answered and saved like any quiz; `/quiz/save` then returns `skip: {"passed": true, "needed": 3}`. From 60% right (exact counts) the unit is skipped; below that nothing changes.

**`GET` / `POST /courses/{course_code}/units/{unit_id}/content`**

Faculty and admins: the unit's shared cards and questions with their answers and sources, and `status` (`none`, `making`, `ready`, `failed` with an `error`). `outdated` means the unit's topics or pages were changed since. `POST` makes everything again in the background and replaces it (`202`).

**`PUT` / `DELETE /courses/{course_code}/units/{unit_id}/items/{item_id}`**, **`POST .../items/{item_id}/remake`**

Change, remove or replace one card (`question`, `answer`) or question (`question`, `options`, `correct_index`, `explanation`). Returns the unit's content. The change reaches every student who hasn't answered the item, also in rounds and quizzes under way, and closes the reports about it. `422` for something unusable, or the last card or question of a unit.

**`POST /courses/{course_code}/items/{item_id}/report`**

Students only: report a card or question they were given. Body `{"reason": "wrong_answer", "note": "..."}`; the reason is one of `wrong_answer`, `ambiguous`, `unclear`, `not_in_notes`, `typo` or `other` (which needs a note). Returns `{"status": "sent"}`, or `"fixed"` when faculty have changed or removed the item since the student got it. There is one report per student and item: another one changes nothing. `404` for an item they never got. `GET /courses/{course_code}/reports/mine` lists the ids of the items they reported.

**`GET /courses/{course_code}/reports`**, **`POST .../reports/{item_id}/dismiss`**

Faculty (own courses) and admins: the items with open reports, most reported first, each with its `unit`, the number of `reports`, `reasons` (`{reason, count}`), `notes`, and `wordings` (what some students read instead of the shared question). There is nothing about who reported or when. Edit or remove an item with the calls above; dismissing leaves it as it is. Each returns the list.

**`GET /courses/{course_code}/units`**

Faculty (own courses) and admins: all units per module, drafts included, with `started` (students who have finished a step), the topics in no unit (`topics_not_in_a_unit`), those the notes don't cover (`topics_without_notes`), and where each topic is in the notes (`topic_pages`). The calls below that change units return the same.

**`POST /courses/{course_code}/units/split`**

Make draft units from the approved syllabus and the notes. Replaces earlier drafts; published units and their topics are left alone.

**`PUT /courses/{course_code}/modules/{module_no}/units`**

Replace a module's units, in the given order. `id: null` makes a new unit. Progress is kept: see `docs/ARCHITECTURE.md`.

```json
{"units": [{"id": "unit:abc", "title": "Junctions", "topics": ["Junctions"],
            "pages": [{"document": "Notes.pdf", "first": 1, "last": 5}]}]}
```

`409` if a topic would end up in no unit or the units were changed by someone else, `422` for a topic that is in two units or not in the module, a document that is gone, or a published unit without pages.

**`POST /courses/{course_code}/modules/{module_no}/publish`**

Show a module's units to students, and make cards and a quiz in the background for those that have none. `422` if there are none or one has no pages to read.

**`GET` / `POST /courses/{course_code}/modules/{module_no}/test/paper`**

Faculty (own courses) and admins: the test at the end of a module, the same for every student, with its model answers and marking points. `status` is `none`, `making`, `ready` or `failed` (with an `error`); `published`; `locked`: a student has started; `missing`: units nothing is asked about; `outdated`: units were changed since. `POST` writes the test in the background, or writes it again (`202`); it then has to be published anew. All calls below return the same.

```json
{"status": "ready", "error": null, "published": false, "locked": false, "missing": [], "outdated": false,
 "module_no": 1, "title": "Diodes", "units": 2, "questions": 9, "marks": 20, "items": [
   {"id": "4f…", "type": "short_answer", "marks": 3, "question": "...", "answer": "the model answer", "unit": "Junctions", "topic": "PN junction",
    "points": [{"text": "...", "marks": 1}], "options": null, "correct_index": null, "difficulty": "medium",
    "source": {"document_id": "...", "document": "Notes.pdf", "page": 4}, "edited": false, "cancelled": false}]}
```

**`POST .../test/paper/publish`**, **`.../unpublish`**, **`PUT` / `DELETE .../test/paper/questions/{id}`**, **`POST .../questions/{id}/remake`**

Before the first student starts: publish the test or take it back, and change, remove or replace a question. A written question is worth the sum of its `points`. `422` if a unit or a kind of question would be left without questions, and for all of these once the test is locked.

**`POST .../test/paper/questions/{id}/key`** and **`.../cancel`**

Once a student has started: make another option the correct one (`{"correct_index": 2}`), or cancel a question. Both count for every student, also those who have handed in.

**`GET /courses/{course_code}/modules/{module_no}/test`**, **`POST .../test/start`**

Students only: the module test, with the fields of `test` on the roadmap plus `module_no`, `title` and, once it is open, `kinds` (how many questions of each type). `start` begins it, or goes on with it: `403` until every unit of the module is done or skipped. The questions are only there while it is `in_progress`, as `items` (`id`, `type`, `marks`, `question`, `options`) with `script_id` and the saved `answers` by question id (`text`, `choice`, `flagged`, `rev`). There is never a key, model answer, marking point, topic or source in this.

**`PUT .../test/answers`**, **`POST .../test/submit`**

Students only: save answers, or hand the test in with those that weren't saved yet.

```json
{"answers": [{"question_id": "4f…", "text": "...", "choice": null, "flagged": false,
              "base_rev": 3, "writer": "tab id", "seq": 12, "ms": 81000}]}
```

`base_rev` is the version (`rev`) the answer is based on; `writer` names the browser tab, `seq` counts its changes and `ms` is the time this tab has spent on the question so far. Both return `saved`: per question its `rev`, and `newer`, the stored answer, if this one was older and wasn't taken. With such a conflict `submit` doesn't hand in (`"submitted": false`). Handing in twice is harmless; `step_reward` is what it earned, once. `403` before starting, `409` for saving after it was handed in.

**`GET .../test/report`**

Students only, their own report card: `403` before handing in. While written answers are being marked it is `{"state": "marking", "written": 3, "marked": 1}`, then `"state": "ready"` with everything below. `marks` is the sum of the questions' marks. An answer that couldn't be marked yet is `unmarked`, with `marks: null`; `unmarked_marks` says how much of `total` that is.

```json
{"state": "ready", "module_no": 1, "title": "Diodes", "script_id": "test_script:…", "submitted_at": "...",
 "marks": 14, "total": 20, "unmarked": 0, "unmarked_marks": 0, "counts": {"right": 5, "partly": 2, "wrong": 2},
 "topics": [{"topic": "PN junction", "marks": 6, "of": 7, "level": "strong"}],
 "items": [{"id": "4f…", "number": 7, "type": "short_answer", "question": "...", "topic": "...", "difficulty": "medium",
   "result": "partly", "marks": 2, "of": 3, "blank": false, "text": "the student's answer", "choice": null, "options": null, "correct_index": null,
   "points": [{"text": "...", "marks": 1, "given": 1, "evidence": "words from the answer"}],
   "answer": "the model answer", "source": {"document": "Notes.pdf", "page": 4}, "ms": 93000, "pace": "slow"}]}
```

`result` is `right`, `partly`, `wrong`, `unmarked` or `cancelled`; a topic's `level` is `strong` (70% or more), `fair` or `weak` (under 50%); `pace` is `slow`, `quick` or `null`.

Written questions also say whether marks were looked at again: `recheck` (`{"status": "open" | "answered", "reason": "..."}` or `null`), `can_recheck`, and `changes`, faculty's decisions with `before`, `after`, `note` and `at`.

**`POST .../test/report/questions/{question_id}/recheck`** `{"reason": "optional, up to 500 characters"}`

Ask faculty to look at a written answer again, once per question; asking twice keeps the first request. `422` for multiple choice, blank answers, full marks and answers that aren't marked yet. Answers with the report card.

**`GET .../test/scripts`**, **`GET .../test/scripts/{script}`**

For the course's own faculty and admins; the only endpoints that show what a named student did. The list has `scripts` (open requests first; `marks` is `null` until handed in) and `rechecks`, the open requests with the question's number and the reason. A single script is the report card plus `name`, `email`, and `by` in `changes`. `404` until it is handed in.

**`PUT .../test/scripts/{script}/questions/{question_id}`** `{"points": [1, 0, 2], "note": "optional", "seen": 2}`

Faculty's decision on a written answer: marks per marking point, each from 0 to the point's marks. The same marks as before keep them. It answers an open request, also works without one, and marks an answer whose marking failed. `seen` is the marks on screen (`null` when there were none); `422` when somebody has changed them meanwhile. Answers with the script. Wrong keys of multiple choice questions are corrected on the paper, for everyone.

**`GET /students/me/revision`**

Students only: every subject with the modules of its roadmap, for the revision page. `locked` says what is left to do, or is `null` once the module test is handed in; it never locks again after that. `to_correct` and `corrected` are 0 for a locked module.

```json
{"subjects": [{"course_code": "BAECE102", "course_name": "Devices", "icon": "circuit", "modules": [
  {"module_no": 2, "title": "Rectifiers", "locked": "Finish “Filters”, then take the module test.", "unit_left": "unit:…", "test": "locked",
   "to_correct": 0, "corrected": 0}]}]}
```

**`GET /courses/{course_code}/modules/{module_no}/revision`**

Students only, like all routes below it: `403` with the reason while the module is locked, `404` when there is no such module. Every question that went wrong, was partly right or was slow, still open ones first:

```json
{"module_no": 1, "title": "Diodes", "unmarked": 0, "round": {"left": 2, "total": 5},
 "items": [{"key": "3f…", "kind": "mcq", "question": "...", "topic": "...", "source": {"document": "Notes.pdf", "page": 4},
   "why": "wrong", "corrected": false, "missed": [{"where": "quiz", "times": 2}], "said": "the student's wrong answer",
   "marks": null, "slow_ms": null, "answer": null}]}
```

`kind` is `card`, `mcq` or `written`; `why` is `wrong`, `partly` or `slow`; `where` is `flashcards`, `quiz`, `test` or `revision`. `answer` is only there once the question is corrected. `unmarked` counts test answers without marks yet, which aren't in the list.

**`GET .../revision/practice`**, **`POST .../revision/practice`** `{"keys": ["3f…"]}`

The round of practice the student is in (`{"round": null}` when there is none), or start one: with the named questions, or without `keys` with up to 10 of the most urgent. An unfinished round is gone on with, so asking twice gives the same one. An item is `open`, `answered` (the student still has to rate it), `done` or `gone` (faculty removed it). An `open` one has only `question`, `options`, `marks`, `why` and `version`.

**`POST .../revision/practice/answer`** `{"round": 1, "position": 0, "version": "9c…", "choice": 2, "text": "", "latency_ms": 8000}`

`choice` for multiple choice, which is graded; `text` (may be empty) for cards and written questions. The reply is `{"round": {...}, "rewards": ...}` with the correct answer, explanation, marking points and source of this question, and `corrected`, which is false when it was right but slow again. The first answer stays. `409` when faculty changed the question meanwhile or another round was started.

**`POST .../revision/practice/rate`** `{"round": 1, "position": 1, "known": true}` or `{"round": 1, "position": 2, "points": [true, false]}`

How the student's own answer compares: `known` for a card, for a written question which marking points they made. `409` before it was answered.

**`GET .../revision/notes`**, **`POST .../revision/notes`** (`202`)

Short notes on what went wrong, or a summary of the module when nothing did. `GET` never makes any. `POST` has them written in the background, and again only when there are `new_mistakes` or the last try failed; otherwise it changes nothing.

```json
{"status": "ready", "error": null, "made_at": "...", "new_mistakes": 0,
 "notes": {"summary": false, "sections": [{"title": "PN junction", "pages": [],
   "paragraphs": [{"text": "...", "source": {"document": "Notes.pdf", "page": 4, "quote": "..."}}]}]}}
```

`status` is `none`, `making`, `ready` or `failed`. `notes` are the last ones that were made, also during an update or after a failure. A section without usable text has `pages` to read instead.

**`GET /students/me/goals`**

Students only: every subject with its faculty (`owner_name`, or `null`) and the module the student is in, for the home screen. `goal` is `null` for a course without a roadmap. `percent` is the module's number on the roadmap. `state` is `units`, `test` (only the module test is left), `waiting` (its test isn't published) or `done` (every module is finished).

```json
{"subjects": [{"course_code": "BAECE102", "course_name": "Devices", "icon": "circuit", "owner_name": "Dr. Rao",
  "goal": {"module_no": 2, "title": "Rectifiers", "percent": 60, "state": "units", "next_unit": "Filters", "modules": 4, "modules_done": 1}}]}
```

**`GET /courses/{course_code}/exams`** and **`PUT /courses/{course_code}/exams/{name}`**

Faculty (own courses) and admins: the modules of `CAT1`, `CAT2` and `FAT`. Body: `{"modules": [1, 2], "confirmed": true}`. Confirming needs at least one module.

**`GET /courses/{course_code}/coverage`**

Get topic-level coverage metrics for a course.

**`POST /courses`**

Create a new course. Requires faculty or admin role. The caller's email is stored as `owner_email`.

Request body:
```json
{
  "course_code": "CSET101",
  "course_name": "Programming Fundamentals",
  "description": "Intro to programming using Python",
  "icon": "code"
}
```

`icon` (up to 10 characters) is a name from the icon picker (`new_frontend/src/app/components/CourseIcon.tsx`). An emoji also works; anything else shows as a book.

**`PUT /courses/{course_code}`**

Update a course. Fields are optional. Faculty may update only their own courses. `owner_email` is admin-only and must reference an existing faculty user (used to assign legacy/unowned courses).

Request body:
```json
{
  "course_name": "Updated Name",
  "description": null,
  "icon": "chart"
}
```

**`DELETE /courses/{course_code}`**

Delete a course and its enrollments. Faculty may delete only their own courses. Returns `{"status": "success"}`.

**`GET /courses/{course_code}/student-map`**

Get student progress map for a course. Requires auth.

**`GET /courses/{course_code}/guardrail-log?limit=200`**

Read-only guardrail log for the course owner (faculty) or an admin: refused (`off_subject`) and beyond-the-notes (`on_subject_unsupported`) questions, newest first, with the layer that decided, plus off-subject counts per student.

```json
{
  "course_code": "BAECE203",
  "entries": [{"student": "s@x.com", "question": "biryani recipe", "scope": "off_subject",
               "layer": "L2_subject_gate", "reason": "subject similarity 0.087 < far threshold",
               "response_preview": "I can only help with ...", "timestamp": "..."}],
  "per_student": [{"student": "s@x.com", "off_subject": 4}]
}
```

`GET /stats` documents also carry `flagged` and `flag_reasons` (instruction-like text found at ingest).

Response:
```json
{
  "student@example.com": {
    "queries": 15,
    "quizzes_taken": 3,
    "avg_score": 82.0,
    "mastery": 0.65
  }
}
```

---

### Chat Sessions

**`GET /chat-sessions`**

List the current user's chat sessions for a course, newest first. Query param: `course_code`. Sessions are derived from stored messages, so they survive browser/device changes.

```json
[{"session_id": "a1b2c3...", "title": "Explain flip-flops", "created_at": "...", "updated_at": "...", "message_count": 4}]
```

**`POST /chat-sessions`**

Create a server-generated session id. Query param: `course_code`. Returns `{"session_id": "...", "course_code": "..."}`. The session appears in the list after its first message.

**`DELETE /chat-sessions/{session_id}`**

Delete all messages in the session. Query param: `course_code`.

---

### Chat History

**`GET /chat-history`**

Get chat history for a session. Query params: `course_code`, `session_id`. Assistant messages carry
`sources`: what the answer cites, as in the socket's `cited_sources` (`source_title`, `page`, `file_url`, ...).

**`POST /chat-history`**

Add a message to chat history. Query params: `course_code`, `session_id`, `role`, `content`.

Returns `{"status": "success"}`.

**`DELETE /chat-history`**

Clear chat history for a session. Query params: `course_code`, `session_id`.

Returns `{"status": "success"}`. History entries include `id`, `helpful` (null/true/false), and `topic`.

**`POST /chat/message/{message_id}/feedback`**

Record thumbs up/down for an assistant message. Body: `{"helpful": true}`. Only the owning user can rate their messages.

Returns `{"status": "success", "helpful": true}`.

---

### Analytics

**`GET /analytics/me`**

Get current user's mastery, topic breakdown, and study progress for a course. Query param: `course_code` (default: `"BAECE102"`).

**`GET /analytics`**

Get course analytics. Query param: `course_code` (default: `"BAECE102"`). Requires `faculty` or `admin` role.

Returns aggregated, anonymous analytics (query counts, activity, etc.). `weak_topics` are syllabus topics without materials that students have asked about (most asked first); `suggested_revision` are those without materials that nobody has asked about. Includes `feedback`: overall helpful percentage and `by_topic` breakdown of rated assistant answers.

**`GET /analytics/unanswered`**

Get unanswered/hard questions, newest first, at most 500. Query param: `course_code`. Requires `faculty` or `admin` role.

**`GET /analytics/coverage`**

Get curriculum coverage metrics. Query param: `course_code`. Requires `faculty` or `admin` role.

**`GET /analytics/mastery`**

How well the class knows each topic it has practised, weakest first. Query param: `course_code`. Requires `faculty` or `admin` role.

Averages only: `topics` (`{topic, module_no, students, mastery}`) and `bloom_mastery` leave out anything practised by fewer than `min_students` (3) students. Those topics are counted in `hidden_topics`, and `practising` is `null` while only one or two students have practised.

**`GET /analytics/report/{course_code}`**

Download a JSON analytics report attachment (`analytics`, `document_coverage`, `topic_coverage`, `unanswered_questions`). With `format=csv`: every question asked in the course (time, text, in the course or not), without who asked it. Requires `faculty` or `admin` role.

**`GET /analytics/gaps`**

Detect cognitive-level (Bloom) gaps for the current student. Query params: `course_code`, optional `topic_id`.

**`GET /questions`**

Get asked questions with metadata, newest first, at most 500. Query param: `course_code`. Requires `faculty` or `admin` role.

**`GET /students/me/study-plan`**

What the current student should do next in one course, most important first. Query param: `course_code` (required). Computed on request; each topic appears once.

```json
{
  "course_code": "BAECE102",
  "items": [
    {"type": "review", "topic": "Zener diode", "reason": "Review is due today.", "action": "quiz",
     "bloom_levels": [1, 2], "mastery": 0.61, "overdue_days": 0.4}
  ]
}
```

`type`: `review` (review date passed), `learn` (prerequisites mastered; before any practice, the first topics of the syllabus), `level` (weakest Bloom level), `mistakes` (recent wrong answers not yet put right). `action`: `quiz`, `flashcards` or `chat`. `overdue_days` is only on `review` items.

**`GET /students/me/stats`**

Get current student's stats across all courses. Requires auth.

Response:
```json
{
  "courses": [...],
  "total_quizzes": 8,
  "current_streak": 3,
  "active_days": 12,
  "activity": [{"day": "2026-12-23", "asked": 2, "answered": 10}]
}
```

`activity`: the last 84 UTC days with any studying, oldest first (`asked` = questions to the tutor, `answered` = quiz and flashcard answers).

**`POST /students/me/study-time`**

Students only. The page reports active time: `{"course_code": "BAECE102", "activity": "chat", "seconds": 30}` (`activity`: `reading`, `chat`, `flashcards` or `quiz`). The seconds are taken to end now; at most 60 count per report, and time already counted for this student in any course is left out, so two open tabs count once. Returns `{"added": 30}`. `403` if not enrolled.

**`GET /students/me/study-time?days=7`**

Students only: your own active time over the last `days` UTC days (1–366, today included), most studied course first. `days=0` gives all time; `since` is then the first day with any, or `null`. Courses the student has left are included.

```json
{
  "since": "2026-12-18",
  "courses": [{"course_code": "BAECE102", "course_name": "Devices", "seconds": 5400,
               "activities": {"reading": 0, "chat": 3600, "flashcards": 600, "quiz": 1200}}]
}
```

**`GET /students/me/highlights?course_code=BAECE102`**

Students only: your own highlights in a course's documents, oldest first. Nobody else can read them.

```json
[{"id": "highlight:abc", "document": "Notes.pdf", "page": 3, "text": "A diode conducts one way.",
  "rects": [[0.12, 0.2, 0.5, 0.02]]}]
```

`rects`: one box per line of text, as left, top, width and height in fractions of the page.

**`POST /students/me/highlights`**

Save a highlight: the fields above without `id`, plus `course_code`. `text` up to 1000 characters, 1–100 `rects`. Returns the saved highlight (`201`); saving the same one twice keeps one. `403` if not enrolled, `404` if the course has no such document, `409` at 1000 highlights in the course.

**`DELETE /students/me/highlights/{highlight_id}`**

`404` if it isn't yours.

---

### User Management

**`GET /users/me`**

Get current user profile. Requires auth.

**`PUT /users/me`**

Update current user profile. Every field is optional: an omitted field is left as it is, and `""` clears a text field.

Request body:
```json
{
  "name": "Updated Name",
  "skills": ["Python", "React"],
  "github_username": "octocat",
  "reg_no": "21BCE1234",
  "bio": "Short bio, up to 500 characters"
}
```

**`POST /users/me/password`**

Change your own password. Body: `{"current_password": "...", "new_password": "..."}`. The new password must be 8+ characters, at most 72 bytes (bcrypt's limit), not only whitespace, and different from the current one; a wrong current password returns `400`. After `LOGIN_MAX_FAILURES` wrong current passwords within `LOGIN_LOCKOUT_SECONDS` the account gets `429` with `Retry-After` on this route (signing in is not affected). Every token issued before the change stops working; the response `{"access_token": "...", "token_type": "bearer"}` carries a fresh one for the calling session.

`skills` are trimmed and de-duplicated case-insensitively (at most 30, each up to 40 characters). `github_username` must be a valid GitHub handle (a leading `@` is stripped). `reg_no` is upper-cased and must be alphanumeric. An invalid value returns `422`. `GET` and `PUT` both return the profile with these fields.

---

### Collaboration

**`GET /collab/status`**

Requires auth. Returns `{"enabled": bool, "max_members": int}`. The other collab endpoints (`/projects`, `/notifications`) return `404` while `COLLAB_ENABLED` is off. See `docs/COLLAB_PORT.md`.

---

### Admin

**`GET /admin/stats`**

Get platform-wide statistics. Requires admin role. Besides the totals: `questions_per_day` (last 14 UTC days), `active_students_7d`, `courses_without_documents` (course codes) and `students_without_courses` (a count).

**`GET /admin/metrics`**

Get process-local HTTP metrics: request/error counts, latency percentiles, top path prefixes, and the 20 most recent 5xx responses. Requires admin role. Counters reset on backend restart.

```json
{
  "uptime_seconds": 120.5,
  "requests": {"total": 42, "by_status": {"2xx": 40, "3xx": 0, "4xx": 1, "5xx": 1}, "errors": 1, "error_rate": 0.0238},
  "latency_ms": {"avg": 18.2, "p50": 12.0, "p95": 45.3},
  "top_paths": [{"path": "/query", "count": 20}],
  "recent_errors": [{"time": 1730000000.0, "method": "POST", "path": "/query", "status": 500, "request_id": "a1b2c3d4", "duration_ms": 88.1}]
}
```

**`GET /admin/users`**

List users as a JSON array. Requires admin role. Without parameters: everyone, newest first. Optional query params: `q` (matches name or email, case-insensitive), `role`, `status` (`active` | `disabled`), `sort` (`newest` | `name`), `limit` (1–200) and `offset`. The `X-Total-Count` response header is the number of matches before paging.

**`POST /admin/users`**

Provision a new user (`email`, `password`, `role`, optional `name`). Requires admin role.

**`POST /admin/users/bulk`**

Create users from a CSV (multipart field `file`, UTF-8, at most 1 MB and 500 users). Requires admin role. The first line names the columns: `email` and `password` are required, `name` and `role` optional (`role` defaults to `student`). All or nothing: if any row is bad, no account is created and the response is `422` (or `409` if an email was taken while importing) with `{"detail": "...", "errors": [{"line": 3, "email": "a@b.edu", "errors": ["..."]}]}`; `email` is `null` when it isn't a valid address. An unusable file (no header, unknown column, not UTF-8) returns `400`. Success returns `201` `{"created": 2, "users": [...]}`. Passwords are never returned or logged.

**`GET /admin/users/lockouts`**

Failed sign-ins in the current throttle window, locked ones first: `{"accounts": [{email, ip, failures, locked, retry_after}], "ips": [{ip, failures, locked, retry_after}], "total_accounts", "total_ips", "limits": {per_account, per_ip, window_seconds}}`. `retry_after` is in seconds (0 = not locked). Each list holds at most 200 entries. Counters live in memory and reset on backend restart. Requires admin role.

**`POST /admin/users/lockouts/clear`**

Clear a lockout. Body: `{"email", "ip"}` for one pair, `{"email"}` for that account from every IP, `{"ip"}` for the per-IP limit only. Returns `{"cleared": <buckets>}`. Requires admin role.

**`POST /admin/users/{user_id}/sign-out`**

Sign a user out everywhere: every token issued up to now is rejected. The password is unchanged, so they can sign in again. Requires admin role.

**`PATCH /admin/users/{user_id}`**

Update a user's `role`, `is_active`, or `password`. Requires admin role. A password reset also signs that user out everywhere and clears their sign-in lockout. Admins can't remove their own admin role or deactivate themselves (`400`); another admin can.

**`GET /admin/users/{user_id}/courses`**

Get the course codes assigned to a student: `{"course_codes": ["CSET101"]}`. Requires admin role; returns `400` for non-student users.

**`PUT /admin/users/{user_id}/courses`**

Replace a student's course assignments. Request body: `{"course_codes": ["CSET101", "BAECE102"]}`. All codes must exist. Requires admin role.

---

### Chat Images

**`POST /chat-images`**

Upload a JPEG or PNG image (max 5MB) for multimodal chat. Form fields: `file`, `session_id`, `course_code`. The caller needs access to the course, and the session must not belong to another user or course (403). Records a `chat_image` ownership row. Returns `{"image_id": "...", "url": "/chat-images/...?exp=...&sig=..."}`.

**`GET /chat-images/{session_id}/{file_name}?exp=...&sig=...`**

Serve an uploaded chat image. No bearer token (it is used as `<img src>`); the signed URL is the credential: an HMAC (key derived from `JWT_SECRET`) over image id, owner, course and expiry, valid for `CHAT_IMAGE_URL_TTL_SECONDS` (default 600). Missing signature: 401; invalid, expired, or image without an ownership record: 403. Signed URLs come from the upload response, from `GET /chat-history` (`image_urls` on user messages) and from the endpoint below. WebSocket queries may only reference `image_ids` the user uploaded in the same course and session.

**`GET /chat/images/{session_id}/{file_name}/url`**

A fresh signed URL for an image the caller uploaded, for a chat left open past the expiry. Bearer token required. Returns `{"url": "/chat-images/...?exp=...&sig=..."}`; 404 if the image does not exist or belongs to someone else, 403 without access to its course.

---

### Tasks (Celery)

**`GET /tasks/{task_id}`**

Check status, result/error, and `progress` metadata of a background task.

Ingestion tasks that hit a transient error (provider 429/5xx or timeout, network error, SurrealDB connection drop)
retry automatically up to 2 times with backoff. Meanwhile `status` is `RETRY` and `progress` is
`{"stage": "retrying", "percent": 0, "message": "Temporary error (...); retrying in 31s (retry 1 of 2)"}`.
Other errors, the last failed retry, and an ingestion running longer than 50 minutes end in `FAILURE`. A `RETRY` task can still be cancelled with `DELETE`.

**`DELETE /tasks/{task_id}`**

Cancel a task that has not started (or is waiting to retry). A running task is not interrupted: `409`. Requires `faculty` or `admin` role.

**`POST /scheduler/run`**

Manually trigger the nightly spaced-repetition scheduler. Requires `admin` role.

---

### Statistics

**`GET /stats`**

Get course statistics (document list, chunk counts). Query param: `course_code` (default: `"BAECE102"`).

---

### Curriculum

**`GET /curriculum`**

List curriculum files for a course. Query param: `course`.

**`GET /courses/{course_code}/curriculum`**

The approved curriculum, readable by the course's faculty and enrolled students (never drafts): `{course_code, has_curriculum, modules[{module_no, title, hours, assessable, topics[{id, topic_name, subtopics, ...}]}], outcomes[{co_no, text, module_nos, topic_names}]}`.

**`GET /curriculum/topics`**

Get topics extracted from curriculum. Query param: `course`.

---

### Raw Data (Debug)

**`GET /chunks`**

Retrieve raw chunks for debugging. Query params: `course_code`, `query`, `top_k` (default: 5).

Returns array of:
```json
[
  {
    "chunk_id": "uuid",
    "text": "...",
    "source_title": "DLD Notes",
    "page": 42,
    "content_type": "text",
    "score": 0.892
  }
]
```

---

## Common Parameters

| Parameter | Type | Default | Constraints |
|-----------|------|---------|-------------|
| `course_code` | string | `"BAECE102"` | max 20 chars |
| `top_k` | integer | `5` | 1–20 |
| `session_id` | string | `"default"` | max 64 chars |
| `language` | string | `"English"` | max 30 chars |
| `mastery` | float | `null` | 0.0–1.0 |
| `topic` | string | — | max 200 chars |
| `count` | integer | `5` | 1–20 |

## Rate Limiting
`RATE_LIMIT_DEFAULT` (default 120/minute) per authenticated user, or per IP before login, counted separately for each URL path (via `slowapi`; in-memory in development, Redis via `RATE_LIMIT_STORAGE_URI` / `REDIS_URL` in production).

## CORS
Configured via `CORS_ORIGINS` env var (default: `http://localhost:3000`).
