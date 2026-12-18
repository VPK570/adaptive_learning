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
| LLM (chat) | Gemini via `generativanguage.googleapis.com` (or self-hosted vLLM via `LLM_PROVIDER=self_hosted`) |
| Embeddings | OpenRouter (default `openai/text-embedding-3-small`) or self-hosted llama.cpp (`EMBEDDING_PROVIDER=self_hosted`) |
| Auth | JWT + bcrypt |
| Background | Celery + Redis |
| Containers | Docker Compose (`surrealdb`, `surrealdb-init`, `redis`, `backend`, `worker`, `beat`, `frontend`, `caddy`; plus `docker-compose.gpu.yml` for self-hosted `chat` + `embed`) |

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

# Install Node.js 18+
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

# Install Node.js 18+
brew install node
```

</details>

<details>
<summary><b>Linux (Debian/Ubuntu)</b></summary>

```bash
# Install Python 3.11+
sudo apt update && sudo apt install -y python3.11 python3.11-venv python3-pip

# Install Node.js 18+
curl -fsSL https://deb.nodesource.com/setup_18.x | sudo -E bash -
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
| Frontend | http://localhost:3000 |
| Backend API | http://localhost:8001 |
| SurrealDB | ws://localhost:8000/rpc |

### 2b. Local development

Start only the databases, then run backend and frontend separately:

```bash
# Start SurrealDB + Redis
docker compose up -d surrealdb redis

# Terminal 1 — Backend
cd backend
../backend/venv/bin/uvicorn server:app --reload --port 8001

# Terminal 2 — Frontend
cd new_frontend
npm run dev
```

### Default users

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
├── docker-compose.gpu.yml # Optional self-hosted GPU stack (vLLM + llama.cpp)
├── Caddyfile              # Reverse proxy config
├── Makefile               # Common commands
└── scripts/setup.sh       # Idempotent setup script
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
make test           # Run backend tests + frontend lint/build
make lint           # Lint backend (ruff) + frontend (eslint)
make deploy         # Pull published images & restart (server-side)
make clean          # Stop containers, remove venv/node_modules
```

## CI/CD

GitHub Actions (public repo — free minutes). One workflow, `.github/workflows/ci.yml`, runs on PRs, pushes to `main`, and manual dispatch:

| Job | Needs | Runs |
|-----|-------|------|
| `backend` | — | `ruff` + `pytest` against an in-memory SurrealDB container. |
| `frontend` | — | `eslint` + production build (strict type check). |
| `images` | `backend`, `frontend` | Builds both Docker images. On PRs it only builds. On `main` it pushes each to GHCR tagged `sha-<short>` only. |
| `promote` | `images` | `main` only: retags both `sha-<short>` images as `latest` (`docker buildx imagetools create`). Runs only if every image built, so `latest` is never a mix of old and new. |

A failing check means no image is published. A newer push to `main` cancels the older run, so an older run can't overwrite `latest`. Pushing needs `packages: write`, which is granted only to the `images` and `promote` jobs.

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

Both `backend` and `frontend` define compose healthchecks; verify with `docker compose ps`. If the GHCR packages are private, run `docker login ghcr.io` with a `read:packages` token first.

### E2E tests (manual)

The Playwright suite (`new_frontend/e2e`) is intentionally not wired into CI. To run it locally, start the stack via the local development flow (`surrealdb` + `redis` in Docker, backend on `:8001`, frontend `npm run dev`), set `ALLOW_SELF_REGISTRATION=true` and `EMBEDDING_DIM=1536` in `backend/.env`, then:

```bash
cd new_frontend
npx playwright install chromium
npx playwright test
```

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
