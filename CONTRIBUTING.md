# Contributing

This guide gets you from a fresh clone to a merged PR. For what the product does, see the [README](README.md). For how it works inside, see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## 1. Set up (once)

Requirements: Docker, Python 3.11+, Node 22, make. You also need a Gemini key and an OpenRouter key; ask the maintainer if you don't want to make your own.

```bash
make setup               # backend/.env (+ JWT secret), .env -> backend/.env symlink, venv, node_modules
$EDITOR backend/.env     # GEMINI_API_KEYS=..., OPENROUTER_API_KEYS=...
```

`make setup` is idempotent and skips anything that already exists. To redo a step, delete what it made (for example `rm -rf backend/venv`) and run it again.

## 2. Run it

```bash
make dev-infra           # SurrealDB (127.0.0.1:8000) + Redis (127.0.0.1:6379) in Docker
make dev-backend         # http://localhost:8001  (API docs at /docs)
make dev-frontend        # http://localhost:3000  <- open this
```

Optional, needed for PDF/syllabus ingestion:

```bash
make dev-worker          # Celery worker (loads backend/.env)
```

Log in with `student@test.com`, `faculty@test.com` or `admin@test.com` (password `password123`). They are created when `backend/.env` has `CREATE_DEV_USERS=true`, as in `.env.example`.

**Things that commonly go wrong**

| Symptom | Cause and fix |
|---|---|
| Backend exits with an embedding-dimension mismatch | The DB was built with a different `EMBEDDING_DIM` or model. For a throwaway local DB: `docker compose down -v` (deletes local data), then `make dev-infra` again. |
| Backend hangs or fails at startup probing embeddings | `OPENROUTER_API_KEYS` is missing or invalid. Set `EMBEDDING_DIM=1536` to skip the probe. |
| `Cannot connect to ws://localhost:8000/rpc` | You started SurrealDB with plain `docker compose up`, which doesn't publish ports. Use `make dev-infra`. |
| Port 8000 or 6379 is already in use | Stop whatever holds it, or pick other ports: `SURREAL_HOST_PORT=18000 REDIS_HOST_PORT=16379 make dev-infra` (or put those in `backend/.env`), and change the ports in `SURREAL_URL`, `REDIS_URL` and `CELERY_*` in `backend/.env` to match. |
| Every API call 404s from the frontend | The route prefix isn't in `new_frontend/backend-routes.json` (see [Adding a backend endpoint](#adding-a-backend-endpoint)). |
| Uploads stay "queued" | No Celery worker is running (`make dev-worker`). An older `backend/.env` may lack `CELERY_BROKER_URL`/`CELERY_RESULT_BACKEND`; copy them from `.env.example`. |

## 3. Find your way around

```
backend/
  server.py              app factory: middleware (JWT auth, logging, rate limit), startup, router mounts
  app/routers/*.py       thin HTTP layer: validate input, check role/access, call into app/*
  app/*.py               the actual logic (flat modules, see the table below)
  app/migrations/        numbered schema migrations (0001_baseline.py, ...)
  tests/                 pytest; conftest.py has the fixtures and test DB setup
  scripts/               create_admin.py, calibrate_subject_gate.py
new_frontend/
  src/app/student|faculty|admin/   pages per role (App Router; page.tsx + page.module.css)
  src/app/components/              shared UI components (each with its own .module.css)
  src/app/globals.css              design tokens (CSS custom properties). No Tailwind.
  src/lib/api/*.ts                 one typed API module per backend area, all on client.ts (axios)
  src/lib/store/authStore.ts       zustand auth store, persisted to localStorage key "uniauth"
  backend-routes.json              which URL paths go to the backend (Next dev rewrites + Caddy)
  server.js                        production server: proxies HTTP to Next, WebSockets to the backend
  e2e/                             Playwright specs (manual, not in CI)
```

**Backend modules worth knowing**

| Module | Does |
|---|---|
| `query_engine.py` | Chat orchestration: plan → learner snapshot → policy → retrieve → generate → guardrails → cite |
| `planner.py`, `tutor_policy.py` | Intent/topic/Bloom classification, and the deterministic choice of teaching strategy |
| `scope.py`, `subject_gate.py`, `gatekeeper.py`, `guardrails.py` | Layered "stay on subject" checks and output redaction |
| `rag.py`, `chunker.py`, `pdf_extractor.py`, `citation.py` | Ingestion, hybrid BM25 + vector retrieval, citations |
| `knowledge_state.py`, `adaptive.py`, `learning_path.py` | Mastery tracking, due reviews, recommendations |
| `syllabus_parser.py`, `curriculum_extract.py`, `curriculum.py` | Syllabus PDF → modules/topics/outcomes |
| `courses.py` | Course visibility and enrolment. **Always use it for access checks** |
| `provider_router.py` | All LLM and embedding calls (Gemini/OpenRouter/self-hosted, key rotation) |
| `llm_json.py` | Parsing JSON out of LLM replies. Use it instead of `json.loads` |
| `db.py` | `get_db()` → pooled SurrealDB client |
| `tasks.py` | Celery tasks (ingestion, nightly cleanup) |
| `rewards.py`, `collab.py` | XP/badges; collab projects (behind `COLLAB_ENABLED`, see [`docs/COLLAB_PORT.md`](docs/COLLAB_PORT.md)) |

Shared services (`rag`, `engine`, `curriculum`, `knowledge_state`) are created once at startup and hung on `request.app.state`. Routers read them from there.

## 4. Make a change

### Workflow

1. Branch from an up-to-date `main`. Name it `feat/<issue>-<slug>` or `fix/<issue>-<slug>`, for example `fix/165-chat-persistence`.
2. Commit with conventional messages: `feat(quiz): ...`, `fix(chat): ...`, `docs: ...`.
3. Run `make lint` and `make test` before pushing. CI runs the same checks.
4. Open a PR against `main` and fill in the template. Use `Closes #N` to link the issue.
5. PRs are squash-merged. Paths listed in `.github/CODEOWNERS` (DB, auth, config, migrations, compose, Caddy, CI) need the maintainer's review.

Never commit `backend/.env`, keys, `*.pem` or generated output. `.gitignore` covers the usual ones.

### Running tests

Backend tests need SurrealDB running. `make dev-infra` is enough, because tests use their own `test_ns`/`test_db` namespace and don't touch your dev data. Embeddings are stubbed and no API keys are needed.

```bash
cd backend
./venv/bin/pytest tests/ -v                                    # all
./venv/bin/pytest tests/test_course_access.py -v               # one file
./venv/bin/pytest tests/test_course_access.py::test_name -v    # one test
./venv/bin/ruff check .                                        # lint (line length 120)

cd new_frontend
npm run lint
npm run build            # strict TypeScript check. CI fails on type errors.
```

E2E (optional): with the app running and `ALLOW_SELF_REGISTRATION=true` and `EMBEDDING_DIM=1536` in `backend/.env`, run `cd new_frontend && npx playwright install chromium && npx playwright test`.

### Adding a backend endpoint

1. Put the logic in a module under `backend/app/` and the route in `backend/app/routers/<area>.py`. A new router also has to be mounted in `server.py`.
2. Protect it with `Depends(require_role("faculty", "admin"))` or `Depends(get_current_user_from_request)`. For course data, call `ensure_course_access(user, course_code)` from `app/courses.py`. Every non-public route already requires a JWT.
3. **If the path prefix is new** (not already in the list), add it to `new_frontend/backend-routes.json` **and** to the `@api` matcher in `Caddyfile`. `tests/test_route_parity.py` fails if they drift, or if a prefix would shadow a frontend page.
4. Add a function in `new_frontend/src/lib/api/<area>.ts` and types in `types.ts`.
5. Write a test in `backend/tests/`. Update [`docs/API.md`](docs/API.md).

### Changing the database schema

- Add a new file `backend/app/migrations/NNNN_slug.py` (the next number) with a module docstring and a `SQL = """..."""` string. Use `DEFINE ... IF NOT EXISTS` so it is idempotent. See `0002_rewards.py`.
- **Never edit a migration that has been merged.** Checksums are verified and services refuse to start if one changed.
- Add new tables to `_CLEANUP_TABLES` in `backend/tests/conftest.py` so tests start clean.
- Locally, `AUTO_MIGRATE=true` applies it when the backend starts. In Docker, the one-shot `migrate` service applies it, and `make migrate-status` shows the state.

### Adding a frontend page

- Create `new_frontend/src/app/<role>/<page>/page.tsx` and `page.module.css`. Reuse components from `src/app/components/` and colours and spacing from `globals.css`.
- Call the backend only through `src/lib/api/*`. The axios client adds the token and logs out on 401.
- This is **Next.js 16**, which has breaking changes from older versions. Check `node_modules/next/dist/docs/` before relying on what you remember (see `new_frontend/AGENTS.md`).

### Calling an LLM

Go through `provider_router.py`. Don't create clients directly. Parse structured output with `llm_json.py`. The API runs as **one** uvicorn worker on purpose: in-process caches, knowledge-tracing locks and the `LLM_MAX_CONCURRENCY` cap depend on it. Don't add `--workers`.

## 5. Where to read more

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): the chat pipeline, scope guardrails, curriculum extraction, knowledge tracing, services
- [`docs/API.md`](docs/API.md): endpoint reference
- [`docs/HOSTING.md`](docs/HOSTING.md): deploy, backups and restore, monitoring, embedding-model changes
- [`AGENTS.md`](AGENTS.md): a dense list of conventions and gotchas (written for AI agents, also useful for humans)
- `backend/.env.example`: every setting, with comments
