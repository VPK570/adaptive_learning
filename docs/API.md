# API Documentation

## Overview
RESTful API built with FastAPI. Base URL: `http://localhost:8001` (or backend container).

Auth is enforced via middleware on all routes except `/auth`, `/health`, `/healthz`, `/docs`, `/openapi.json`, `/redoc`, and `GET /chat-images/*`. JWT tokens are validated on every request.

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

> **Note:** JWT tokens are validated on every request via auth middleware. Protected routes require a valid Bearer token.

### Ingestion

**`POST /ingest`**

Upload and enqueue a PDF document for background ingestion (Multipart/form-data). Requires `faculty` or `admin` role.

Fields:
- `file` — PDF file
- `course_code` (default: `"BAECE102"`)
- `topic` (default: `""`)

Response:
```json
{
  "task_id": "celery-task-uuid",
  "status": "PENDING"
}
```
Poll `GET /tasks/{task_id}` for progress and final chunk counts.

**`POST /curriculum`**

Upload and enqueue a curriculum PDF for a course (Multipart/form-data). Requires `faculty` or `admin` role.

Fields:
- `file` — PDF file
- `course_code`
- `topic` (default: `""`)

Response: `{"task_id": "celery-task-uuid", "status": "PENDING"}`.

**`DELETE /materials/{course_code}`**

Delete an ingested material document and its text/image chunks. Query param: `filename`. Requires `faculty` or `admin` role.

**`DELETE /curriculum/{course_code}`**

Delete an ingested curriculum document, its chunks, and extracted course topics/prerequisites. Query param: `filename`. Requires `faculty` or `admin` role.

---

### Query

**`WS /query/ws`**

WebSocket endpoint for real-time Socratic chat streaming. Authenticates via `token` query param or first auth message; streams `thinking`, `content`, `metadata`, and `done` (including `message_id` and, for students, a `rewards` summary) frames.

The `metadata` frame carries the query outcome: `verified`, `out_of_scope` (from the gatekeeper's verdict; `null` when the gatekeeper call failed), `refused`, `gatekeeper_failed` and `generation_error`. Each answered question is stored in `query_log` and as a `chat_question` learning event.

**`POST /chat/feedback`**

Record topic-level feedback (`course_code`, `question`, `helpful`). Also writes a `chat_feedback` learning event.

**`GET /pdfs/{course_code}/{filename}`**

Serve an uploaded course PDF file (requires auth).

---

### Quiz

Quizzes are held and graded on the server. The client never sees the answer key until it has answered a question.

**`POST /quiz`**

Generate a quiz for a topic and store it (`status: "in_progress"`). Accepts optional `bloom_levels` list (`1`–`6`).

Request body:
```json
{
  "course_code": "BAECE102",
  "topic": "Flip-flops",
  "count": 5
}
```

Response (no `correct_index` or `explanation`):
```json
{
  "quiz_id": "quiz:abc123",
  "status": "in_progress",
  "topic": "Flip-flops",
  "questions": [
    {
      "question": "What is the output of an SR latch when S=1, R=0?",
      "options": ["Q=1, Q'=0", "Q=0, Q'=1", "Q=1, Q'=1", "Q=0, Q'=0"],
      "bloom_level": 3
    }
  ]
}
```

**`POST /quiz/{quiz_id}/answer`**

Submit one answer. The server checks it against the stored key, timestamps it, writes a `quiz_question_answered` learning event (plus `question_log` and knowledge-state updates), and returns the key for that question. Only the first answer to a question counts; re-sending returns the stored result with `recorded: false`. Returns `409` once the quiz is completed.

```json
{ "question_index": 0, "selected_index": 1, "client_ts": "2026-12-19T10:00:00Z", "client_latency_ms": 5400 }
```

Response:
```json
{ "question_index": 0, "selected_index": 1, "is_correct": false, "correct_index": 0, "explanation": "When Set is active high...", "recorded": true }
```

**`POST /quiz/save`**

Finalize a quiz: the score comes from the stored answers (unanswered questions count as wrong), `status` becomes `"completed"`, and one `quiz_completed` event is written. Safe to call more than once.

```json
{ "quiz_id": "quiz:abc123" }
```

Response:
```json
{ "id": "quiz:abc123", "status": "saved", "score": 4, "total": 5, "answered": 5, "first_completion": true }
```

**`POST /quiz/{quiz_id}/retake`**

Start a new in-progress quiz with the same questions (`retake_of` points to the original). Same response shape as `POST /quiz`.

**`GET /quiz/saved`**

List completed quizzes for a course (in-progress ones are left out). Query param: `course`. Requires auth.

Response: JSON array:
```json
[
  {
    "id": "uuid",
    "course_code": "BAECE102",
    "topic": "Flip-flops",
    "score": 4,
    "total": 5,
    "questions": [...],
    "bloom_levels": [3, 4, 2, 5, 3],
    "created_at": "2026-08-01T..."
  }
]
```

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

Response: JSON array (each includes `bloom_level`):
```json
[
  {
    "question": "What is a K-map?",
    "answer": "A graphical method to simplify boolean expressions...",
    "bloom_level": 2
  }
]
```

**`POST /flashcards/save`**

Save a generated flashcard set for the current user.

**`GET /flashcards/saved`**

List saved flashcard sets for a course. Query param: `course`.

**`DELETE /flashcards/saved/{set_id}`**

Delete a saved flashcard set owned by the current user.

**`POST /flashcards/saved/{set_id}/review`**

Log one card review as a `flashcard_reviewed` learning event and update the knowledge state at the card's Bloom level. A second review of the same card with the same `session_id` is ignored (`recorded: false`).
```json
{ "card_index": 2, "rating": "good", "session_id": "fc-3f2a...", "latency_ms": 2100, "client_ts": "2026-12-19T10:00:00Z" }
```

Response:
```json
{ "card_index": 2, "recorded": true, "attempt_no": 1, "rating": "good", "session_id": "fc-3f2a..." }
```

**`POST /flashcards/saved/{set_id}/record`**

Update the set's study totals (`times_studied`, `best_recall`, `last_recall`). Per-card data should go through `/review`. The older `results` array is still accepted and is logged as one review per card.
```json
{
  "known_count": 4,
  "total": 5,
  "session_id": "fc-3f2a..."
}
```

Response:
```json
{
  "id": "set_id",
  "times_studied": 3,
  "best_recall": 80,
  "last_recall": 80,
  "status": "recorded"
}
```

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

List courses visible to the caller with stats (document count, chunk count, enrolled student count, total queries).

**`GET /courses/{course_code}`**

Get a single course with detailed stats including document list. Returns `403` if the course is not visible to the caller.

Response:
```json
{
  "course_code": "BAECE102",
  "course_name": "Digital Logic Design",
  "description": "...",
  "icon": "🔌",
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
  "icon": "🐍"
}
```

**`PUT /courses/{course_code}`**

Update a course. Fields are optional. Faculty may update only their own courses. `owner_email` is admin-only and must reference an existing faculty user (used to assign legacy/unowned courses).

Request body:
```json
{
  "course_name": "Updated Name",
  "description": null,
  "icon": "📘"
}
```

**`DELETE /courses/{course_code}`**

Delete a course and its enrollments. Faculty may delete only their own courses. Returns `{"status": "success"}`.

**`GET /courses/{course_code}/student-map`**

Get student progress map for a course. Requires auth.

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

Get chat history for a session. Query params: `course_code`, `session_id`.

**`POST /chat-history`**

Add a message to chat history. Query params: `course_code`, `session_id`, `role`, `content`.

Returns `{"status": "success"}`.

**`DELETE /chat-history`**

Clear chat history for a session. Query params: `course_code`, `session_id`.

Returns `{"status": "success"}`. History entries include `id`, `helpful` (null/true/false), and `topic`.

**`POST /chat/message/{message_id}/feedback`**

Record thumbs up/down for an assistant message. Body: `{"helpful": true}`. Only the owning user can rate their messages. Writes a `chat_feedback` learning event; feedback does not change mastery or earn XP.

Returns `{"status": "success", "helpful": true}`.

---

### Analytics

**`GET /analytics/me`**

Get current user's mastery, topic breakdown, and study progress for a course. Query param: `course_code` (default: `"BAECE102"`).

**`GET /analytics`**

Get course analytics. Query param: `course_code` (default: `"BAECE102"`). Requires `faculty` or `admin` role.

Returns aggregated analytics (query counts, activity, etc.). Includes `feedback`: overall helpful percentage and `by_topic` breakdown of rated assistant answers.

**`GET /analytics/unanswered`**

Get unanswered/hard questions. Query param: `course_code`. Requires `faculty` or `admin` role.

**`GET /analytics/coverage`**

Get curriculum coverage metrics. Query param: `course_code`. Requires `faculty` or `admin` role.

**`GET /analytics/report/{course_code}`**

Download a JSON analytics report attachment (`analytics`, `document_coverage`, `topic_coverage`, `unanswered_questions`). Requires `faculty` or `admin` role.

**`GET /analytics/gaps`**

Detect cognitive-level (Bloom) gaps for the current student. Query params: `course_code`, optional `topic_id`.

**`GET /questions`**

Get all asked questions with metadata. Query param: `course_code`. Requires `faculty` or `admin` role.

**`GET /students/me/stats`**

Get current student's stats across all courses. Requires auth.

Response:
```json
{
  "courses": [...],
  "total_quizzes": 8,
  "current_streak": 3,
  "active_days": ["2026-12-10", "2026-12-11", "2026-12-12"]
}
```

---

### User Management

**`GET /users/me`**

Get current user profile. Requires auth.

**`PUT /users/me`**

Update current user profile.

Request body:
```json
{
  "name": "Updated Name"
}
```

---

### Admin

**`GET /admin/stats`**

Get platform-wide statistics. Requires admin role.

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

List all users. Requires admin role.

**`POST /admin/users`**

Provision a new user (`email`, `password`, `role`, optional `name`). Requires admin role.

**`PATCH /admin/users/{user_id}`**

Update a user's `role`, `is_active`, or `password`. Requires admin role.

**`GET /admin/users/{user_id}/courses`**

Get the course codes assigned to a student: `{"course_codes": ["CSET101"]}`. Requires admin role; returns `400` for non-student users.

**`PUT /admin/users/{user_id}/courses`**

Replace a student's course assignments. Request body: `{"course_codes": ["CSET101", "BAECE102"]}`. All codes must exist. Requires admin role.

---

### Chat Images

**`POST /chat-images`**

Upload a JPEG or PNG image (max 5MB) for multimodal chat. Form fields: `file`, `session_id`. Returns `{"image_id": "..."}`.

**`GET /chat-images/{session_id}/{file_name}`**

Serve an uploaded chat image (public).

---

### Tasks (Celery)

**`GET /tasks/{task_id}`**

Check status, result/error, and `progress` metadata of a background task.

**`DELETE /tasks/{task_id}`**

Revoke/terminate a running background task. Requires `faculty` or `admin` role.

**`POST /scheduler/run`**

Manually trigger the nightly spaced-repetition scheduler. Requires `admin` role.

---

### Rewards

XP, streaks, badges and leaderboards for students (issue #99). Always on; there is no opt-out from the leaderboard. Rewards never gate content.

XP is awarded server-side only, idempotently per source:

| Action | XP | Limit |
|---|---|---|
| Correct quiz answer (`POST /quiz/{id}/answer`) | `5 × bloom_level` (5 if unknown) | First correct answer per question, ever (retakes earn nothing) |
| Flashcard review (`POST /flashcards/saved/{id}/review` or `record` with `results`) | 1 | Once per card per UTC day |
| Tutor question (WebSocket `/query/ws`) | 2 | 10 XP/day; nothing for out-of-scope, refused or failed answers |
| Streak bonus | 10 / 25 / 50 / 100 at 3 / 7 / 14 / 30 days | Not counted toward the daily cap |

Each student can earn at most **200 XP per course per UTC day** (bonuses excluded). An action that would go over the cap gets the remainder; once capped, the source is not used up and can earn on a later day. Thumbs-up/down feedback never earns XP.

The **streak** counts consecutive UTC days with any qualifying activity (answering a quiz question, reviewing a flashcard, recording a flashcard session, asking an on-syllabus question). Missing a day restarts it at 1 with no penalty.

Quiz answer/save, flashcard review/record responses and the chat `done` frame include `rewards` (or `null` for non-students):
```json
{ "xp_awarded": 10, "xp_total": 130, "level": 3, "streak_days": 4,
  "new_badges": [{ "code": "first_quiz", "name": "First Steps", "description": "Complete your first quiz.", "icon": "flag" }],
  "duplicate": false, "capped": false }
```

**`GET /rewards/me?course_code=`** — students only. XP total, `level`, `xp_into_level`, `xp_for_next_level`, `progress` (0–1), `streak_days`, `best_streak`, `active_today`, `xp_today`, `daily_cap`, earned `badges`, `badges_total`, and the 10 most recent `recent_events`.

**`GET /rewards/badges?course_code=`** — students only. The full catalog (10 badges) with `earned` / `earned_at` per badge. Badges are per course: `first_quiz`, `quiz_10`, `perfect_quiz` (all correct, 3+ questions), `streak_7`, `streak_30`, `flashcards_50`, `topic_mastered` (mastery ≥ 0.7 on any topic), `course_explorer` (tutor questions on 5 topics), `curious_mind` (25 tutor questions), `level_5`.

**`GET /rewards/leaderboard?course_code=&period=week|all`** — anyone with access to the course (enrolled students, the owning faculty, admins). Top 20 by XP for the ISO week (Monday 00:00 UTC) or all time, with competition ranking (1, 2, 2, 4). Entries carry `display_name` (the user's name, or the part of their email before `@`), never the email:
```json
{ "course_code": "BAECE102", "period": "week", "week_start": "2026-12-14T00:00:00+00:00",
  "entries": [{ "rank": 1, "display_name": "Ada Lovelace", "xp": 240, "is_me": true }],
  "me": { "rank": 1, "display_name": "Ada Lovelace", "xp": 240, "is_me": true },
  "participants": 12 }
```

---

### Statistics

**`GET /stats`**

Get course statistics (document list, chunk counts). Query param: `course_code` (default: `"BAECE102"`).

---

### Curriculum

**`GET /curriculum`**

List curriculum files for a course. Query param: `course`.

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
60 requests/minute per IP across all routes (via `slowapi`; in-memory in development, Redis via `RATE_LIMIT_STORAGE_URI` / `REDIS_URL` in production).

## CORS
Configured via `CORS_ORIGINS` env var (default: `http://localhost:3000`).
