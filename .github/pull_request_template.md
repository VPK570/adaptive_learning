## What

<!-- One or two sentences. Link the issue: "Closes #123". -->

## How to test

<!-- Steps a reviewer can follow, e.g. set COLLAB_ENABLED=true, log in as student@test.com, ... -->

## Checklist

- [ ] `cd backend && ruff check . && pytest tests/ -v` passes
- [ ] `cd new_frontend && npm run lint && npm run build` passes
- [ ] New backend logic has tests (use the `make_user` / `seed_project` fixtures for collab work)
- [ ] Schema changes are in a new `backend/app/migrations/NNNN_slug.py` and new tables are added to `_CLEANUP_TABLES` in `conftest.py`
- [ ] New backend route prefixes are added to `new_frontend/backend-routes.json` and the `@api` matcher in `Caddyfile` (`tests/test_route_parity.py`)
- [ ] Docs updated if behaviour, endpoints or setup changed (`docs/API.md`, `docs/ARCHITECTURE.md`, `CONTRIBUTING.md`)
- [ ] No secrets, `.env` files, Firebase config or generated files committed
- [ ] Screenshots for UI changes
