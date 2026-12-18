#!/usr/bin/env bash
# Runs the k6 WebSocket load test level by level and stores one summary JSON per level.
# Prereqs: SSH tunnel up (ssh -N -L 8080:localhost:80 ...), stack healthy, no ingestion running.
set -uo pipefail
cd "$(dirname "$0")/.."

BASE_URL="${BASE_URL:-http://localhost:8080}"
COURSE="${COURSE:-BAHUM111}"
LEVELS="${LEVELS:-1 5 10 15 20 30 40}"
DURATION="${DURATION:-90s}"
COOLDOWN="${COOLDOWN:-30}"
THINK="${THINK:-25}"
RUN_ID="${RUN_ID:-$(date +%Y%m%d-%H%M%S)}"
OUT="loadtest/results/$RUN_ID"
mkdir -p "$OUT"

if ! curl -sf -m 5 "$BASE_URL/health" >/dev/null; then
  echo "ERROR: $BASE_URL/health unreachable. Is the SSH tunnel up?" >&2
  echo "  ssh -N -L 8080:localhost:80 -o ServerAliveInterval=15 <user>@<gpu-host>" >&2
  exit 1
fi

echo "run=$RUN_ID base=$BASE_URL course=$COURSE duration=$DURATION think=${THINK}s"
echo "Start loadtest/monitor-host.sh on the GPU host now (separate terminal)."
echo "Results: $OUT"
sleep 3

for vus in $LEVELS; do
  echo "=== level: ${vus} VUs ==="
  k6 run --quiet loadtest/query_ws.js \
    -e BASE_URL="$BASE_URL" \
    -e COURSE="$COURSE" \
    -e RUN_ID="$RUN_ID" \
    -e THINK="$THINK" \
    -e VUS="$vus" \
    -e DURATION="$DURATION" \
    --summary-export "$OUT/vus-$vus.json" \
    || echo "level ${vus}: thresholds failed (summary still saved)"
  sleep "$COOLDOWN"
done

echo
python3 loadtest/analyze.py "$OUT"
echo "done: $OUT"
