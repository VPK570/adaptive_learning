# Adaptive Learning Platform

A course-grounded AI tutor. Faculty upload a course's syllabus and textbooks. Students then chat with a tutor that answers **only from that material** and cites it, take adaptive quizzes and flashcards, and see what they have mastered and what to study next. Faculty also get analytics and an exam-paper generator.

It was first built for VIT's Digital Logic Design course and now supports multiple courses with three roles: **student**, **faculty** and **admin**.

> **New to the repo?** Read [`CONTRIBUTING.md`](CONTRIBUTING.md). It covers setup, a tour of the code, and how to make your first change.

## Features

- **Tutor chat** (WebSocket streaming): Socratic by default, with citations to the course PDFs. Layered scope guardrails refuse off-subject questions and redact handed-over full solutions.
- **Curriculum extraction**: a syllabus PDF becomes modules → topics → course outcomes. Faculty review it before it goes live.
- **Knowledge tracing**: per-topic mastery (BKT plus a forgetting curve) drives due reviews and adaptive quizzes.
- **Quizzes and flashcards**: generated from course material and graded on the server.
- **Exam paper generator**: Bloom-level aware, exports to PDF or LaTeX.
- **Analytics** for faculty and admins, plus rewards for students.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16 (App Router, TypeScript, CSS modules), `new_frontend/` |
| Backend | FastAPI (Python 3.11), `backend/` |
| Database | SurrealDB 3 (documents + HNSW vectors + BM25), versioned migrations |
| Background jobs | Celery + Redis |
| LLM (chat) | Gemini (multi-key rotation) or self-hosted vLLM |
| Embeddings | OpenRouter (`openai/text-embedding-3-small`) or self-hosted llama.cpp |
| Edge | Caddy reverse proxy |
| Ops | Docker Compose, GitHub Actions → GHCR, Prometheus + Grafana |

## Quick start

You need **Docker**, **Python 3.11+**, **Node 22** (the version CI uses) and **make**. You also need two API keys: [Gemini](https://aistudio.google.com/app/apikey) for chat and [OpenRouter](https://openrouter.ai/) for embeddings.

```bash
git clone https://github.com/VPK570/adaptive_learning.git
cd adaptive_learning
make setup                 # creates backend/.env (with a JWT secret), backend/venv, node_modules
$EDITOR backend/.env       # set GEMINI_API_KEYS and OPENROUTER_API_KEYS
```

### Option A: local development (recommended for coding)

Databases run in Docker. The backend and frontend run on your machine with hot reload.

```bash
make dev-infra             # SurrealDB on 127.0.0.1:8000, Redis on 127.0.0.1:6379
make dev-backend           # terminal 2: FastAPI on :8001 (applies DB migrations on start)
make dev-frontend          # terminal 3: Next.js on :3000
```

Open **http://localhost:3000**. The API docs are at http://localhost:8001/docs.

PDF ingestion runs in a Celery worker. To test uploads locally, start one in a fourth terminal with `make dev-worker`.

### Option B: the full stack in Docker

```bash
make docker-up             # builds images, runs migrations, starts everything
```

Open **http://localhost**. Caddy on port 80 is the only published entry point and routes API paths to the backend and everything else to Next.js.

### Test accounts

For your own machine only. Created at startup when `ENV=development` and `CREATE_DEV_USERS=true`, as in `backend/.env.example`. On any
server other people can reach, run `make secure-host` once: it sets `ENV=production` and replaces these
passwords and the other defaults.

| Email | Password | Role |
|---|---|---|
| `student@test.com` | `password123` | student |
| `faculty@test.com` | `password123` | faculty |
| `admin@test.com` | `password123` | admin |

A typical first run: as **faculty**, create a course, upload its syllabus and a textbook PDF, and approve the curriculum draft (this needs the Celery worker). As **admin**, enrol `student@test.com` in the course. As **student**, chat and take a quiz.

## Common commands

```bash
make help          # list targets
make test          # backend pytest + backup-script checks + frontend lint and build (what CI runs)
make lint          # ruff + eslint
make check-config  # validate compose files, the Caddyfile and route parity
make docker-down   # stop the Docker stack
```

## Repository layout

```
backend/           FastAPI app: server.py (entry), app/ (logic), app/routers/ (HTTP), app/migrations/, tests/
new_frontend/      Next.js app: src/app/ (pages by role), src/lib/ (API client, stores), e2e/ (Playwright)
docs/              Architecture, API reference, hosting runbook; research/ holds papers and briefs
scripts/           setup, backup/restore, prod.sh (host-mode launcher)
monitoring/        Prometheus + Grafana provisioning
loadtest/          WebSocket chat load test (k6)
docker-compose.yml       full stack;  .gpu.yml = self-hosted models;  .dev.yml = local-dev ports
Caddyfile                reverse proxy; its API path list must match new_frontend/backend-routes.json
```

## Documentation

| Doc | Read it when |
|---|---|
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | You're starting to work on the code |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | You need to know how the chat pipeline, retrieval, guardrails or knowledge tracing work |
| [`docs/API.md`](docs/API.md) | You're calling or changing an endpoint (the live schema is at `/docs`) |
| [`docs/HOSTING.md`](docs/HOSTING.md) | You're deploying, doing backups, monitoring or changing the embedding model |
| [`docs/COLLAB_PORT.md`](docs/COLLAB_PORT.md) | You're porting a feature from VIT Collab Hub |
| [`docs/research/`](docs/research/) | You want the research framing or roadmap (these are snapshots and may be out of date) |
| [`AGENTS.md`](AGENTS.md) | You use an AI coding agent. It's a dense cheat sheet that humans can use too |

## CI/CD in one paragraph

Every PR runs `ruff` + `pytest` against an in-memory SurrealDB, then `eslint` and a strict Next build, then builds both Docker images. On `main`, passing builds are pushed to GHCR as `sha-<short>`, and `latest` moves only when both images built. Servers deploy with `make deploy`, which pulls and restarts. Roll back with `TAG=sha-<short> make deploy`. Details are in [`docs/HOSTING.md`](docs/HOSTING.md).
