#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# ── .env ──
if [ ! -f "$PROJECT_DIR/backend/.env" ]; then
    cp "$PROJECT_DIR/backend/.env.example" "$PROJECT_DIR/backend/.env"
    # generate JWT_SECRET if empty
    if ! grep -q '^JWT_SECRET=.\+' "$PROJECT_DIR/backend/.env"; then
        SECRET=$(python3 -c "import secrets; print(secrets.token_hex(32))" 2>/dev/null \
            || openssl rand -hex 32)
        sed -i "s/^JWT_SECRET=$/JWT_SECRET=$SECRET/" "$PROJECT_DIR/backend/.env"
        echo "Generated JWT_SECRET"
    fi
    chmod 600 "$PROJECT_DIR/backend/.env"
    echo "Created backend/.env from .env.example"
    echo "  → Edit backend/.env and add your API keys before starting"
else
    echo "backend/.env already exists, skipping"
fi

# ── Root .env -> backend/.env ──
# docker compose reads ./.env for ${VAR} substitution (REDIS_PASSWORD, SURREAL_USER, TAG...),
# so point it at the same file the backend uses.
if [ ! -e "$PROJECT_DIR/.env" ]; then
    ln -s backend/.env "$PROJECT_DIR/.env"
    echo "Linked .env -> backend/.env (for docker compose)"
fi

# ── Python deps ──
# uvicorn is there only if a previous install got through requirements.txt.
if [ -x "$PROJECT_DIR/backend/venv/bin/uvicorn" ]; then
    echo "Python venv already exists, skipping"
else
    python3 -m venv "$PROJECT_DIR/backend/venv"
    "$PROJECT_DIR/backend/venv/bin/pip" install -q --upgrade pip
    "$PROJECT_DIR/backend/venv/bin/pip" install -q -r "$PROJECT_DIR/backend/requirements.txt" ruff==0.15.21  # ruff: same as CI
    echo "Python deps installed"
fi

# ── Node deps ──
if [ -d "$PROJECT_DIR/new_frontend/node_modules" ]; then
    echo "node_modules already exists, skipping"
else
    (cd "$PROJECT_DIR/new_frontend" && npm ci --silent)
    echo "Frontend deps installed"
fi

echo ""
echo "Setup complete. Next steps:"
echo "  1. Edit backend/.env: set GEMINI_API_KEYS and OPENROUTER_API_KEYS"
echo "  2. Local dev (3 terminals):  make dev-infra  |  make dev-backend  |  make dev-frontend"
echo "     then open http://localhost:3000"
echo "     — or full stack in Docker —"
echo "  2. make docker-up, then open http://localhost"
