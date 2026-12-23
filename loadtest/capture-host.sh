#!/usr/bin/env bash
# Host-side capture: EVERYTHING into one file, for later filtering.
#   all container logs (backend, chat, worker, embed, caddy, surrealdb, redis, ...)
#   GPU temp/util/VRAM/power/clocks every 2s
#   full vLLM /metrics every 5s (queue, KV, TTFT histograms, throughput)
#   docker stats every 10s
#
# Run on the GPU host from the repo root:
#   ./loadtest/capture-host.sh [output-file]
# Stop with Ctrl-C. Default: ~/loadtest-full-<YYYYmmdd-HHMMSS>.log
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
OUT="${1:-$HOME/loadtest-full-$(date +%Y%m%d-%H%M%S).log}"
COMPOSE=(docker compose)
for f in ${COMPOSE_FILES:-docker-compose.yml docker-compose.gpu.yml}; do COMPOSE+=(-f "$f"); done

{
  echo "=== capture start $(date -Is) ==="
  "${COMPOSE[@]}" ps
  nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
  echo
} >>"$OUT" 2>&1

# 1) all service logs, with docker timestamps and service-name prefixes
"${COMPOSE[@]}" logs -f --tail=200 -t >>"$OUT" 2>&1 &
P1=$!

# 2) GPU + load average
(
  while true; do
    printf 'GPU %s ' "$(date +%T)"
    nvidia-smi --query-gpu=temperature.gpu,utilization.gpu,memory.used,power.draw,clocks.sm --format=csv,noheader | head -1
    printf 'SYS %s ' "$(date +%T)"
    uptime | sed 's/^ *//'
    sleep 2
  done
) >>"$OUT" 2>&1 &
P2=$!

# 3) full vLLM metrics (prefixed with VLLM <time>)
(
  while true; do
    "${COMPOSE[@]}" exec -T chat python3 -c \
      "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/metrics',timeout=5).read().decode())" \
      2>/dev/null | sed -u "s/^/VLLM $(date +%T) /" >>"$OUT"
    sleep 5
  done
) >>"$OUT" 2>&1 &
P3=$!

# 4) per-container CPU/mem/net
(
  while true; do
    printf 'STATS %s\n' "$(date +%T)"
    docker stats --no-stream --format '{{.Name}} cpu={{.CPUPerc}} mem={{.MemUsage}} net={{.NetIO}}'
    sleep 10
  done
) >>"$OUT" 2>&1 &
P4=$!

cleanup() {
  kill "$P1" "$P2" "$P3" "$P4" 2>/dev/null
  wait 2>/dev/null
  {
    echo
    echo "=== capture stop $(date -Is) ==="
    "${COMPOSE[@]}" ps
  } >>"$OUT" 2>&1
  echo "saved: $OUT ($(du -h "$OUT" | cut -f1))"
}
trap cleanup INT TERM

echo "capturing to $OUT (Ctrl-C to stop)"
wait
