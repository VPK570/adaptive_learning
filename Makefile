.PHONY: setup test test-backup lint docker-up docker-down deploy backup restore restore-drill clean

setup:
	./scripts/setup.sh

test: test-backup
	cd backend && ../backend/venv/bin/pytest tests/ -v
	cd new_frontend && npm run lint && npm run build

# Offline checks for the backup scripts (archive, checksums, retention); no Docker needed.
test-backup:
	./scripts/test_backup.sh

lint:
	cd backend && ../backend/venv/bin/ruff check .
	cd new_frontend && npx eslint .

docker-up:
	docker compose up -d --build

docker-down:
	docker compose down

deploy:
	docker compose pull
	docker compose up -d --no-build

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
