.PHONY: setup test lint docker-up docker-down deploy migrate migrate-status clean

setup:
	./scripts/setup.sh

test:
	cd backend && ../backend/venv/bin/pytest tests/ -v
	cd new_frontend && npm run lint && npm run build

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

# Schema migrations (the compose `migrate` service also runs on every `up`)
migrate:
	docker compose run --rm migrate python -m app.migrate

migrate-status:
	docker compose run --rm migrate python -m app.migrate --status

clean:
	docker compose down -v --rmi local
	rm -rf backend/venv new_frontend/node_modules new_frontend/.next
