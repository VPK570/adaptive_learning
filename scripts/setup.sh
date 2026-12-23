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
echo "  1. Edit backend/.env with your API keys"
echo "  2. make docker-up    (Docker)"
echo "     — or —"
echo "  2. make dev-infra, then: cd backend && venv/bin/uvicorn server:app --reload --port 8001"
echo "     and: cd new_frontend && npm run dev    (local)"
