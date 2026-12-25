#!/usr/bin/env bash
# Runs the backend tests against a throwaway SurrealDB on a free port, so they never touch a
# development database. Arguments go to pytest (default: the whole suite).
#
#   scripts/test_backend.sh
#   scripts/test_backend.sh tests/test_course_access.py -k enrol
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="surrealdb/surrealdb:v3.1.5"  # same version as docker-compose.yml
# Also the same storage engine, kept in RAM: with `memory`, 3.1.5 sometimes accepts two simultaneous
# writes that its unique indexes and record ids should reject, so race tests failed at random.
STORE="surrealkv:///data/test.db"
TMPFS="/data:mode=1777"
PYTEST="$ROOT/backend/venv/bin/pytest"
[[ -x $PYTEST ]] || { echo "backend/venv is missing; run 'make setup' first" >&2; exit 1; }

ready=""
PORT=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
NAME="alp-test-surreal-$PORT"
INNER_PORT=8000
if [[ $(uname -s) == Linux ]]; then
  INNER_PORT=$PORT
  # Host networking: also works where Docker's port publishing doesn't.
  docker run -d --rm --name "$NAME" --tmpfs "$TMPFS" --network host "$IMAGE" \
    start --bind "127.0.0.1:$PORT" --user root --pass root "$STORE" >/dev/null
else
  docker run -d --rm --name "$NAME" --tmpfs "$TMPFS" -p "127.0.0.1:$PORT:8000" "$IMAGE" \
    start --user root --pass root "$STORE" >/dev/null
fi
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT

for _ in $(seq 1 60); do
  if docker exec "$NAME" /surreal isready --endpoint "http://127.0.0.1:$INNER_PORT" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 0.5
done
[[ -n $ready ]] || { echo "SurrealDB did not start:" >&2; docker logs "$NAME" >&2; exit 1; }

cd "$ROOT/backend"
(($#)) || set -- tests/
SURREAL_URL="ws://127.0.0.1:$PORT/rpc" SURREAL_USER=root SURREAL_PASS=root "$PYTEST" "$@"
