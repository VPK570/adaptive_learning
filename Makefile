.PHONY: setup test lint check-config docker-up docker-down deploy migrate migrate-status clean

setup:
	./scripts/setup.sh

test:
	cd backend && ../backend/venv/bin/pytest tests/ -v
	cd new_frontend && npm run lint && npm run build

lint:
	cd backend && ../backend/venv/bin/ruff check .
	cd new_frontend && npx eslint .

# Catch deployment config drift before deploying: compose files, the Caddyfile,
# and Caddy/Next/backend route parity (backend/tests/test_route_parity.py).
check-config:
	docker compose config -q
	docker compose -f docker-compose.yml -f docker-compose.gpu.yml config -q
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

clean:
	docker compose down -v --rmi local
	rm -rf backend/venv new_frontend/node_modules new_frontend/.next
