#!/usr/bin/env bash
# Host-side telemetry during the load test. Run on the GPU host from the repo root:
#   ./loadtest/monitor-host.sh [output-file]
# Samples GPU temp/util/VRAM/power plus vLLM queue, KV cache and throughput every 2s.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
OUT="${1:-$HOME/loadtest-metrics.log}"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.gpu.yml)

echo "writing $OUT (Ctrl-C to stop)"
while true; do
  {
    printf '%s ' "$(date +%T)"
    nvidia-smi --query-gpu=temperature.gpu,utilization.gpu,memory.used,power.draw --format=csv,noheader | head -1
    "${COMPOSE[@]}" exec -T chat python3 - <<'PY' 2>/dev/null \
      | grep -E 'vllm:(num_requests_running|num_requests_waiting|kv_cache_usage_perc|prefix_cache_hit_rate|avg_prompt_throughput_toks_per_s|avg_generation_throughput_toks_per_s|request_success_total)' \
      | tr '\n' ' '
import urllib.request
print(urllib.request.urlopen('http://localhost:8000/metrics', timeout=5).read().decode())
PY
    echo
  } || true
  sleep 2
done | tee -a "$OUT"
