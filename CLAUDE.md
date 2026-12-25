# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

The above (`AGENTS.md`) is the primary guide. The notes below add only what it leaves out.

## Additional commands

```bash
make setup        # copies backend/.env.example -> backend/.env, generates JWT_SECRET, creates backend/venv, npm install
make test         # backend pytest + frontend lint + build
make lint         # ruff + eslint

# Single backend test (Makefile uses backend/venv)
cd backend && ../backend/venv/bin/pytest tests/test_course_access.py::test_name -v

# Frontend E2E (Playwright; expects the app at http://localhost:3000, uses e2e/global-setup.ts)
cd new_frontend && npx playwright test e2e/auth.spec.ts

# Local dev: SurrealDB + Redis published on localhost via docker-compose.dev.yml
make dev-infra && make dev-backend   # + make dev-worker, make dev-frontend
```

CI runs SurrealDB `v3.1.5` on SurrealKV, the storage engine of `docker-compose.yml`, in a tmpfs, with `root/root`. Don't use `memory` for tests: it sometimes accepts duplicate ids and unique keys under simultaneous writes.

## Architecture notes not in AGENTS.md

- **Backend layout:** `backend/app/routers/*` are thin HTTP layers; the logic lives in flat modules under `backend/app/` (`rag.py`, `query_engine.py`, `planner.py`, `tutor_policy.py`, `guardrails.py`, `adaptive.py`, `citation.py`, `chunker.py`, `pdf_extractor.py`, `knowledge_state.py`, `learning_path.py`, `paper_generator.py`, `provider_router.py`, `llm_json.py`). Shared services are put on `app.state` (`rag`, `engine`, `curriculum`, `knowledge_state`) in `server.py` at startup.
- **Course access control:** courses are scoped by owner (faculty) and student enrollment. Use the helpers in `backend/app/courses.py` (`get_visible_courses`, `ensure_course_access`, `set_enrollments`, `build_course_context`) rather than querying courses directly in routers. Covered by `tests/test_course_access.py`.
- **LLM JSON output:** parse model JSON responses through `app/llm_json.py`, not ad-hoc `json.loads`.
- **Production frontend server:** `npm start` runs `new_frontend/server.js`, not `next start`. It's an `http-proxy` front on `:3000` that forwards HTTP to the Next standalone server (`:3001`, `NEXT_INTERNAL_PORT`) and **WebSocket upgrades straight to the backend** (`API_PROXY_TARGET`, default `http://localhost:8001`). This handles chat WebSockets (`/query/ws`), which Next rewrites can't proxy. In `npm run dev`, only the `next.config.mjs` rewrites apply.
- **Env files:** the backend reads `backend/.env` (made from `backend/.env.example`). `make setup` symlinks root `.env` -> `backend/.env` so compose `${VAR}` substitution uses the same values (see root `.env.example`).

## Docs

`docs/API.md` (endpoint reference), `docs/ARCHITECTURE.md` (system design), `docs/HOSTING.md` (deployment), `CONTRIBUTING.md` (human onboarding and common tasks), `docs/research/` (research briefs and roadmap; snapshots, may be stale).
