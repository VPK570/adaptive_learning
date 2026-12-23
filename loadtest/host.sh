#!/usr/bin/env bash
# Run on the GPU host for the length of a load test, from the repo root:
#   ./loadtest/host.sh
# Turns the per-user chat limits off (docker-compose.loadtest.yml), prints what vLLM has to work with
# and records logs and metrics. Ctrl-C stops recording and turns the limits back on.
# With other compose files: COMPOSE_FILES="docker-compose.yml docker-compose.gpu.yml ..." ./loadtest/host.sh
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
# shellcheck disable=SC2206  # split on purpose: a list of file names
FILES=(${COMPOSE_FILES:-docker-compose.yml docker-compose.gpu.yml})
BASE=(docker compose)
for f in "${FILES[@]}"; do BASE+=(-f "$f"); done

backend() { "$@" up -d --no-build --no-deps --wait backend; }
restore() {
  echo "Turning the per-user chat limits back on ..."
  if backend "${BASE[@]}"; then
    echo "Done."
  else
    echo "FAILED: the chat limits are still off. Run: ${BASE[*]} up -d --no-deps backend" >&2
  fi
}

trap restore EXIT
trap 'exit 130' INT TERM
echo "Turning the per-user chat limits off for the test ..."
backend "${BASE[@]}" -f docker-compose.loadtest.yml || { echo "backend did not become healthy" >&2; exit 1; }

echo "--- GPU"
nvidia-smi --query-gpu=name,memory.used,memory.total,temperature.gpu --format=csv,noheader
echo "--- KV cache (Dec-15 baseline: 23552 tokens, room for 2.9 full-length requests)"
"${BASE[@]}" exec -T chat python3 -c "
import re, urllib.request
m = urllib.request.urlopen('http://localhost:8000/metrics', timeout=5).read().decode()
print(dict(re.findall(r'(kv_cache_size_tokens|kv_cache_max_concurrency|gpu_memory_utilization|cache_dtype)=\"([^\"]*)\"', m)))"
echo "--- Background tasks (should be empty: ingestion shares the chat and embedding servers)"
"${BASE[@]}" exec -T worker celery -A app.tasks inspect active --timeout 5 2>/dev/null | tail -5

echo
echo "Ready. Start ./loadtest/run.sh on your machine; press Ctrl-C here when it has finished."
trap : INT TERM   # Ctrl-C ends the recording below, then this script goes on to restore
COMPOSE_FILES="${FILES[*]}" ./loadtest/capture-host.sh "$@"
