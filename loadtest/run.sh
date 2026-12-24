#!/usr/bin/env bash
# Runs the k6 WebSocket load test level by level and stores one summary JSON per level.
# Prereqs: SSH tunnel up (ssh -N -L 8080:localhost:80 ...) and loadtest/host.sh running on the GPU host.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

BASE_URL="${BASE_URL:-http://localhost:8080}"
COURSE="${COURSE:-BAHUM111}"
LEVELS="${LEVELS:-5 10 15 20 30 40}"
DURATION="${DURATION:-120s}"
COOLDOWN="${COOLDOWN:-20}"
THINK="${THINK:-25}"
STOP_ON_OVERLOAD="${STOP_ON_OVERLOAD:-1}"
RUN_ID="${RUN_ID:-$(date +%Y%m%d-%H%M%S)}"
OUT="loadtest/results/$RUN_ID"

command -v k6 >/dev/null || { echo "ERROR: k6 is not installed (https://grafana.com/docs/k6/latest/set-up/install-k6/)" >&2; exit 1; }
if ! curl -sf -m 5 "$BASE_URL/health" >/dev/null; then
  echo "ERROR: $BASE_URL/health unreachable. Is the SSH tunnel up?" >&2
  echo "  ssh -N -L 8080:localhost:80 -o ServerAliveInterval=15 <user>@<gpu-host>" >&2
  exit 1
fi
mkdir -p "$OUT"

level() { # <vus> <summary file> [extra k6 args]
  local vus=$1 file=$2
  shift 2
  k6 run --quiet loadtest/query_ws.js -e BASE_URL="$BASE_URL" -e COURSE="$COURSE" -e RUN_ID="$RUN_ID" \
    -e THINK="$THINK" -e VUS="$vus" -e DURATION="$DURATION" --summary-export "$file" "$@"
}

echo "run=$RUN_ID base=$BASE_URL course=$COURSE duration=$DURATION think=${THINK}s"
echo "=== warm-up: 3 students, 1 question each (first one also embeds the course profile) ==="
level 3 "$OUT/warmup.json" -e ITERATIONS=3 -e THINK=0 -e WARMUP=1
if ! python3 loadtest/analyze.py --check "$OUT/warmup.json"; then
  echo "ERROR: the warm-up had errors, so the numbers would mean nothing. Is loadtest/host.sh running on" >&2
  echo "the GPU host? Without it the chat limits reject several connections by the same user." >&2
  exit 1
fi

for vus in $LEVELS; do
  echo "=== level: ${vus} students ==="
  level "$vus" "$OUT/vus-$vus.json" || echo "level ${vus}: thresholds failed (summary still saved)"
  if [[ $STOP_ON_OVERLOAD == 1 ]] && ! python3 loadtest/analyze.py --not-overloaded "$OUT/vus-$vus.json"; then
    echo "Overloaded at ${vus} students: skipping the higher levels (STOP_ON_OVERLOAD=0 runs them all)."
    break
  fi
  sleep "$COOLDOWN"
done

echo
python3 loadtest/analyze.py "$OUT"
echo "done: $OUT"
