# API Documentation

## Overview
RESTful API built with FastAPI. Base URL: `http://localhost:8001` (or backend container).

Auth is enforced via middleware on all routes except `/auth`, `/health`, `/docs`, `/openapi.json`, `/redoc`. JWT tokens are validated on every request.

---

## Endpoints

### Health

**`GET /health`**

Check service health (SurrealDB connectivity).

Response:
```json
{
  "status": "ok",
  "version": "1.0.0",
  "dependencies": {
    "surrealdb": "ok"
  }
}
```

---

### Authentication

**`POST /auth/register`**

Register a new user.

Request body:
```json
{
  "email": "student@vit.edu",
  "password": "securepass123",
  "role": "student"
}
```
Roles: `student`, `faculty`, `admin`.

Response:
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "role": "student"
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

Upload and ingest a PDF document. (Multipart/form-data)

Fields:
- `file` — PDF file
- `course_code` (default: `"BAECE102"`)
- `topic` (default: `""`)

Response:
```json
{
  "status": "success",
  "text_chunks_created": 54,
  "image_chunks_created": 93,
  "document_title": "Digital Logic Design"
}
```

**`POST /curriculum`**

Upload a curriculum PDF for a course. (Multipart/form-data)

Fields:
- `file` — PDF file
- `course_code`

Response: curriculum ingestion result.

---

### Query

**`POST /query`**

Full RAG query → Socratic response with citations.

Request body:
```json
{
  "question": "Explain the state diagram for a modulo-6 counter",
  "course_code": "BAECE102",
  "session_id": "default",
  "top_k": 5,
  "language": "English",
  "mastery": null
}
```

Response:
```json
{
  "response": "A modulo-6 counter has 6 states... [Source: DLD Notes, Slide 42]",
  "cited_sources": ["DLD Notes, Slide 42", "DLD Notes, Slide 44"],
  "chunks_retrieved": 10,
  "text_chunks": 5,
  "image_chunks": 5
}
```

**`POST /query-stream`**

Same as `/query` but returns SSE stream of tokens.

Events:
```
data: {"type": "content", "content": "A modulo-6..."}
data: {"type": "content", "content": " counter..."}
data: {"type": "metadata", "cited_sources": [...], "chunks_retrieved": 10, ...}
```

---

### Quiz

**`POST /quiz`**

Generate quiz questions for a topic.

Request body:
```json
{
  "course_code": "BAECE102",
  "topic": "Flip-flops",
  "count": 5
}
```

Response: JSON array of question objects:
```json
[
  {
    "question": "What is the output of an SR latch when S=1, R=0?",
    "options": ["Q=1, Q'=0", "Q=0, Q'=1", "Q=1, Q'=1", "Q=0, Q'=0"],
    "correct_index": 0,
    "explanation": "When Set is active high...",
    "user_answer_index": -1,
    "is_correct": false
  }
]
```

**`GET /quiz/saved`**

List saved quizzes for a course. Query param: `course`. Requires auth.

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

---

### Flashcards

**`POST /flashcards`**

Generate flashcards for a topic.

Request body:
```json
{
  "course_code": "BAECE102",
  "topic": "Karnaugh Maps",
  "count": 5
}
```

Response: JSON array:
```json
[
  {
    "question": "What is a K-map?",
    "answer": "A graphical method to simplify boolean expressions..."
  }
]
```

**`POST /flashcards/saved/{set_id}/record`**

Record a flashcard study session. `results` is optional; when provided, each card outcome updates the student's knowledge state at that card's Bloom level.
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
  "status": "recorded"
}
```

---

### Exam Paper Generation

**`POST /generate-paper`**

Generate an exam paper with Bloom's taxonomy levels.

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

**`GET /courses`**

List all courses with stats (document count, chunk count, student count, total queries).

**`GET /courses/{course_code}`**

Get a single course with detailed stats including document list.

Response:
```json
{
  "course_code": "BAECE102",
  "course_name": "Digital Logic Design",
  "description": "...",
  "icon": "🔌",
  "doc_count": 5,
  "chunk_count": 342,
  "documents": ["DLD Notes.pdf", "Lab Manual.pdf"]
}
```

**`POST /courses`**

Create a new course.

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

Update a course. Fields are optional.

Request body:
```json
{
  "course_name": "Updated Name",
  "description": null,
  "icon": "📘"
}
```

**`DELETE /courses/{course_code}`**

Delete a course. Returns `{"status": "success"}`.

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

Record thumbs up/down for an assistant message. Body: `{"helpful": true}`. Only the owning user can rate their messages.

Returns `{"status": "success", "helpful": true}`.

---

### Analytics

**`GET /analytics`**

Get course analytics. Query param: `course_code` (default: `"BAECE102"`).

Returns aggregated analytics (query counts, activity, etc.). Includes `feedback`: overall helpful percentage and `by_topic` breakdown of rated assistant answers.

**`GET /analytics/unanswered`**

Get unanswered/hard questions. Query param: `course_code`.

**`GET /analytics/coverage`**

Get curriculum coverage metrics. Query param: `course_code`.

**`GET /questions`**

Get all asked questions with metadata. Query param: `course_code`.

**`GET /students/me/stats`**

Get current student's stats across all courses. Requires auth.

Response:
```json
{
  "total_queries": 42,
  "courses_active": 3,
  "quiz_avg_score": 75.5,
  "flashcards_studied": 12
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
  "recent_errors": [{"time": 1730000000.0, "method": "POST", "path": "/query/ask", "status": 500, "request_id": "a1b2c3d4", "duration_ms": 88.1}]
}
```

**`GET /admin/users`**

List all users. Requires admin role.

---

### Learning Path

**`GET /api/learning-path/recommendations`**

Get personalized topic recommendations. Query param: `course_code`.

**`POST /api/learning-path/update-mastery`**

Update mastery for a topic.

Request body:
```json
{
  "course_code": "BAECE102",
  "topic": "Flip-flops",
  "correct": true
}
```

---

### Tasks (Celery)

**`GET /tasks/{task_id}`**

Check status of a background task.

**`POST /tasks/trigger/ingest`**

Trigger a scheduled ingestion task.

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
60 requests/minute per IP across all routes (via `slowapi`, in-memory).

## CORS
Configured via `CORS_ORIGINS` env var (default: `*` in dev).
