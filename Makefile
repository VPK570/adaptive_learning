.PHONY: setup dev-infra test test-backend test-backup lint check-config docker-up docker-down deploy migrate migrate-status backup restore restore-drill clean

setup:
	./scripts/setup.sh

# SurrealDB and Redis for local development, on 127.0.0.1:8000 and :6379.
dev-infra:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d surrealdb redis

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
