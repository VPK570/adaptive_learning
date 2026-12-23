# Adaptive Learning Platform

A RAG-based adaptive learning platform for curriculum content, quiz generation, and personalized learning paths. Built for VIT's "Digital Logic Design" course (BAECE102).

## Features

- **RAG Content Engine** — Ingests educational PDFs, generates structured curriculum and quizzes
- **Hybrid Search** — BM25 full-text + vector similarity with RRF fusion
- **Multi-stage Pipeline** — Gatekeeper → Enrichment → Retrieval → Generation → Verification → Citation
- **Interactive Chat** — AI Socratic tutoring with streaming and citation validation
- **Flashcards & Quizzes** — AI-generated study aids
- **Exam Paper Generation** — Configurable with Bloom's taxonomy levels

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | Next.js 16 (TypeScript, CSS custom properties) — `new_frontend/` |
| Backend | FastAPI (Python 3.11) |
| Database | SurrealDB |
| LLM (chat) | Gemini via `generativelanguage.googleapis.com` (or self-hosted vLLM via `LLM_PROVIDER=self_hosted`) |
| Embeddings | OpenRouter (default `openai/text-embedding-3-small`) or self-hosted llama.cpp (`EMBEDDING_PROVIDER=self_hosted`) |
| Auth | JWT + bcrypt |
| Background | Celery + Redis |
| Containers | Docker Compose (`surrealdb`, `redis`, `migrate`, `backend`, `worker`, `beat`, `frontend`, `caddy`, `prometheus`, `grafana`, one-shot init jobs; plus `docker-compose.gpu.yml` for self-hosted `chat` + `embed`) |

## Prerequisites

### All platforms
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (includes Docker Compose)
- API keys: [Gemini](https://aistudio.google.com/app/apikey) (chat) + [OpenRouter](https://openrouter.ai/) (embeddings, free tier available)

### For local development (without Docker)

<details>
<summary><b>Windows</b></summary>

```powershell
# Install Python 3.11+
winget install Python.Python.3.11

# Install Node.js 22 (LTS)
winget install OpenJS.NodeJS.LTS

# Install Make (optional, for make commands)
winget install GnuWin32.Make
```

</details>

<details>
<summary><b>macOS</b></summary>

```bash
# Install Python 3.11+
brew install python@3.11

# Install Node.js 22 (LTS)
brew install node@22
```

</details>

<details>
<summary><b>Linux (Debian/Ubuntu)</b></summary>

```bash
# Install Python 3.11+
sudo apt update && sudo apt install -y python3.11 python3.11-venv python3-pip

# Install Node.js 22 (LTS)
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt install -y nodejs

# Install Make
sudo apt install -y make
```

</details>

<details>
<summary><b>Linux (Fedora/RHEL)</b></summary>

```bash
sudo dnf install -y python3.11 python3.11-virtualenv nodejs make
```

</details>

## Quick Start

### 1. Clone and configure

```bash
git clone <repo-url> && cd adaptive_learning
make setup
```

This copies `backend/.env.example` → `backend/.env`, generates a JWT secret, and installs dependencies.

**Edit `backend/.env`** and add your API keys:
```
GEMINI_API_KEYS=your-key-here
OPENROUTER_API_KEYS=sk-or-v1-your-key-here
```

### 2a. Docker (recommended)

```bash
make docker-up
```

| Service | URL |
|---------|-----|
| App and API (through Caddy) | http://localhost |
| Grafana | http://localhost:3002 |
| Prometheus | http://localhost:9090 |

Caddy is the only service open to the network; Grafana and Prometheus listen on `127.0.0.1`. To reach
the others from the host, for example the API docs at http://localhost:8001/docs, add the development
override, which publishes them on `127.0.0.1` too:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
```

### 2b. Local development

Start only the databases, then run backend and frontend separately:

```bash
# Start SurrealDB + Redis
make dev-infra

# Terminal 1 — Backend
cd backend
venv/bin/uvicorn server:app --reload --port 8001

# Terminal 2 — Frontend
cd new_frontend
npm run dev
```

The app is at http://localhost:3000. Ingestion (PDF and syllabus uploads) also needs the worker:
`cd backend && venv/bin/celery -A app.tasks worker --loglevel=info`.

### Default users

Created at startup when `ENV=development` (the default). Set `ENV=production` on any server other people
can reach.

| Email | Password | Role |
|-------|----------|------|
| student@test.com | password123 | student |
| faculty@test.com | password123 | faculty |
| admin@test.com | password123 | admin |

## Services

```
┌──────────┐     ┌──────────┐     ┌───────────┐     ┌───────┐
│ Frontend │────▶│ Backend  │────▶│ SurrealDB │     │ Redis │
│ Next.js  │     │ FastAPI  │     │           │     │       │
│ :3000    │     │ :8001    │     │ :8000     │     │ :6379 │
└──────────┘     └────┬─────┘     └───────────┘     └───┬───┘
                      │                                  │
                      ▼                                  ▼
                ┌──────────┐                      ┌──────────┐
                │ Gemini   │                      │  Worker  │
                │ (chat)   │                      │ (Celery) │
                └──────────┘                      └──────────┘
```

## Project Structure

```
├── backend/
│   ├── app/               # Core modules (rag, query_engine, chunker, routers, auth)
│   ├── server.py          # FastAPI entry point
│   ├── .env               # Your local config (git-ignored)
│   ├── .env.example       # Config template
│   ├── requirements.txt   # Python dependencies
│   └── tests/             # Test suite
├── new_frontend/
│   ├── src/app/           # App Router pages (TypeScript)
│   ├── e2e/               # Playwright E2E suite
│   ├── next.config.mjs    # API proxy rewrites
│   └── package.json
├── docs/
│   ├── API.md             # Full API reference
│   ├── ARCHITECTURE.md    # System design
│   ├── OVERVIEW_REPORT.md # Stakeholder overview & status
│   └── DEVELOPMENT_ROADMAP.md # Planned R&D features
├── docker-compose.yml     # Service orchestration
├── docker-compose.dev.yml # Publishes service ports on 127.0.0.1 for development
├── docker-compose.gpu.yml # Optional self-hosted GPU stack (vLLM + llama.cpp)
├── Caddyfile              # Reverse proxy config
├── Makefile               # Common commands
├── monitoring/            # Prometheus and Grafana config
└── scripts/               # Setup, backup/restore, test runner
```

## API Overview

See [`docs/API.md`](docs/API.md) for the full reference.

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/health` / `/healthz` | Health check |
| `POST` | `/auth/login` | Login (returns JWT) |
| `POST` | `/auth/register` | Register user (when `ALLOW_SELF_REGISTRATION=true`) |
| `POST` | `/ingest` | Enqueue PDF ingestion (faculty/admin) |
| `WS` | `/query/ws` | Interactive chat (WebSocket streaming) |
| `POST` | `/quiz` | Generate quiz |
| `POST` | `/flashcards` | Generate flashcards |
| `GET` | `/courses` | List courses |
| `POST` | `/generate-paper` | Generate exam paper (faculty/admin) |
| `POST` | `/export-paper` | Export exam paper as PDF or LaTeX |
| `GET` | `/tasks/{task_id}` | Background task status & progress |
| `GET` | `/analytics` | Course-wide analytics (faculty/admin) |
| `GET` | `/analytics/me` | Per-user progress |
| `GET` | `/admin/metrics` | Request & latency metrics (admin) |

## Development Commands

```bash
make setup          # One-time setup (env, deps)
make docker-up      # Build & start the full stack
make docker-down    # Stop all services
make dev-infra      # SurrealDB + Redis on 127.0.0.1 for local development
make test           # Backup-script tests, backend tests, frontend lint + build
make test-backend   # Backend tests only, against a throwaway SurrealDB (needs Docker)
make test-backend ARGS="tests/test_course_access.py -v"
make lint           # Lint backend (ruff) + frontend (eslint)
make check-config   # Validate compose files, Caddyfile and route map
make backup         # Back up the database and uploads (see docs/HOSTING.md)
make deploy         # Pull published images & restart (server-side)
make clean CONFIRM=yes  # DELETES the database volumes, venv and node_modules
```

## CI/CD

GitHub Actions (public repo — free minutes). One workflow, `.github/workflows/ci.yml`, runs on PRs, pushes to `main`, `staging` and `dev`, and manual dispatch:

| Job | Needs | Runs |
|-----|-------|------|
| `backend` | — | `ruff` + `pytest` against an in-memory SurrealDB container. |
| `frontend` | — | `eslint` + production build (strict type check). |
| `images` | `backend`, `frontend` | Builds both Docker images. On PRs it only builds. On `main` it pushes each to GHCR tagged `sha-<short>` only. |
| `scripts`, `config` | — | `shellcheck` and backup-script tests; validates the compose files and the Caddyfile. |
| `audit` | — | `pip-audit` and `npm audit`. Informational, never fails the run. |
| `promote` | `images` | `main` only: retags both `sha-<short>` images as `latest` (`docker buildx imagetools create`). Runs only if every image built, so `latest` is never a mix of old and new. |

A failing check means no image is published. Runs on `main` go one at a time, so an older run can't overwrite `latest`; if several pushes queue up, only the newest of them runs. Pushing needs `packages: write`, which is granted only to the `images` and `promote` jobs.

Images:
- `ghcr.io/vpk570/adaptive_learning-backend` (also used by `worker` and `beat`)
- `ghcr.io/vpk570/adaptive_learning-frontend`

**One-time repo setup:** protect `main` (require PR + `backend`/`frontend`/`images` checks, squash merges) and enable CodeQL default setup in Settings → Code security.

### Deploying (pull-based)

On the server:

```bash
make deploy          # docker compose pull && docker compose up -d --no-build
```

Auto-pull: add a cron entry or systemd timer running `make deploy`. To roll back, pin a previously published image tag:

```bash
TAG=sha-abc1234 make deploy
```

Every long-running service has a healthcheck; verify with `docker compose ps`. If the GHCR packages are private, run `docker login ghcr.io` with a `read:packages` token first.

### E2E tests (manual)

The Playwright suite (`new_frontend/e2e`) is intentionally not wired into CI. Start the app with the local development flow above, set `EMBEDDING_DIM=1536` in `backend/.env`, then:

```bash
cd new_frontend
npx playwright install chromium
npx playwright test
E2E_BASE_URL=http://localhost:3100 npx playwright test   # frontend on another address
```

Every request goes through the frontend, so `E2E_BASE_URL` (default `http://localhost:3000`) is the only address to set. The setup signs in as the development admin (`E2E_ADMIN_EMAIL` / `E2E_ADMIN_PASSWORD` for another one) and creates a student, a faculty member and two courses for the run. The courses are deleted afterwards; the `e2e-*@test.edu` accounts stay, so don't point it at production. Model answers are mocked, so no API key is needed.

## Environment Variables

See [`backend/.env.example`](backend/.env.example) for all variables with comments.

| Variable | Purpose | Required |
|----------|---------|----------|
| `GEMINI_API_KEYS` | Gemini API keys (comma-separated for rotation) | Yes |
| `OPENROUTER_API_KEYS` | OpenRouter keys for embeddings | Yes |
| `JWT_SECRET` | Auth token signing key | Auto-generated by `make setup` |
| `SURREAL_URL` | SurrealDB WebSocket URL | `ws://localhost:8000/rpc` |
| `SURREAL_NS` / `SURREAL_DB` | SurrealDB namespace/database | Defaults provided |

## Docs

- [`docs/API.md`](docs/API.md) — Full API reference
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — System design and data models
- [`AGENTS.md`](AGENTS.md) — AI agent guide (architecture, commands, gotchas)
