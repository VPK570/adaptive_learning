.PHONY: help setup dev-infra dev-infra-down dev-backend dev-worker dev-frontend test test-backend test-backup lint check-config docker-up docker-down deploy migrate migrate-status secure-host backup restore restore-drill clean

.DEFAULT_GOAL := help

help:
	@echo "Common targets (see CONTRIBUTING.md):"
	@echo "  make setup          one-time: backend/.env, venv, npm install"
	@echo "  make dev-infra      start SurrealDB + Redis on localhost for local dev"
	@echo "  make dev-backend    run the API with reload on :8001"
	@echo "  make dev-worker     run the Celery worker (needed for PDF ingestion)"
	@echo "  make dev-frontend   run Next.js dev server on :3000"
	@echo "  make test / lint    what CI runs"
	@echo "  make docker-up      full stack in Docker, served by Caddy on http://localhost"

setup:
	./scripts/setup.sh

# Local development: databases in Docker, backend + frontend on the host.
dev-infra:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d surrealdb redis

dev-infra-down:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml stop surrealdb redis

dev-backend:
	cd backend && ./venv/bin/uvicorn server:app --reload --port 8001

# The worker doesn't import server.py, so load backend/.env into its environment here.
dev-worker:
	cd backend && set -a && . ./.env && set +a && ./venv/bin/celery -A app.tasks worker --loglevel=info

dev-frontend:
	cd new_frontend && npm run dev

test: test-backup test-backend
	cd new_frontend && npm run lint && npm run build

# Backend tests against a throwaway SurrealDB container, never your development database.
# One file or test: make test-backend ARGS="tests/test_course_access.py -k enrol"
test-backend:
	./scripts/test_backend.sh $(ARGS)

# Offline checks for the backup scripts (archive, checksums, retention); no Docker needed.
test-backup:
	./scripts/test_backup.sh

lint:
	cd backend && ../backend/venv/bin/ruff check .
	cd new_frontend && npx eslint .

# Catch deployment config drift before deploying: compose files, the Caddyfile,
# and Caddy/Next/backend route parity (backend/tests/test_route_parity.py).
check-config:
	docker compose config -q
	docker compose -f docker-compose.yml -f docker-compose.gpu.yml config -q
	docker compose -f docker-compose.yml -f docker-compose.dev.yml config -q
	docker run --rm -v "$(CURDIR)/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2-alpine caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
	cd backend && ../backend/venv/bin/pytest tests/test_route_parity.py -q

docker-up:
	docker compose up -d --build

docker-down:
	docker compose down

deploy:
	docker compose pull
	docker compose up -d --no-build

# Schema migrations (the compose `migrate` service also runs on every `up`)
migrate:
	docker compose run --rm migrate python -m app.migrate

migrate-status:
	docker compose run --rm migrate python -m app.migrate --status

# On a server: ENV=production and no default passwords. See docs/HOSTING.md "Secrets".
secure-host:
	./scripts/secure_host.sh

# Backups: see docs/HOSTING.md "Backups and restore".
backup:
	./scripts/backup.sh

restore:
	@test -n "$(BACKUP)" || { echo "usage: make restore BACKUP=backups/alp-backup-<ts>.tar.zst"; exit 2; }
	./scripts/restore.sh "$(BACKUP)"

# Restores BACKUP (default: newest in backups/) into a throwaway compose project and verifies it.
restore-drill:
	./scripts/restore.sh --drill $(if $(BACKUP),"$(BACKUP)")

# Destroys the database and Redis volumes. Guarded: needs CONFIRM=yes.
clean:
	@echo "make clean will permanently DELETE:"
	@echo "  - compose volumes (SurrealDB data, Redis, Caddy certs):"
	@docker compose config --volumes 2>/dev/null | sed 's/^/      /' || true
	@echo "  - locally built images, backend/venv, new_frontend/node_modules, new_frontend/.next"
	@echo "  (backend/storage, backend/uploads and backups/ are NOT removed)"
	@if [ "$(CONFIRM)" != "yes" ]; then \
		echo "Refusing without confirmation. Take a backup first (make backup), then run: make clean CONFIRM=yes"; \
		exit 1; \
	fi
	docker compose down -v --rmi local
	rm -rf backend/venv new_frontend/node_modules new_frontend/.next
