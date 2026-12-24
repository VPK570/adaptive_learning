# Load test — chat capacity

Tests the real student path: WebSocket `/query/ws` with JWT auth, streaming generation, verifier.
One k6 VU = one student: query → stream to `done` → think time → repeat. This answers "how many
people can it handle" as VUs with realistic think time, not raw QPS.

## Run it (about 15 minutes)

1. **GPU host**, repo root, stack up and healthy, nobody uploading PDFs:
   `./loadtest/host.sh`
   It turns the per-user chat limits off, prints the GPU memory and KV cache size, and records everything
   to `~/loadtest-full-<ts>.log`. Leave it running.
2. **Your machine**, tunnel in one terminal:
   `ssh -N -L 8080:localhost:80 -o ServerAliveInterval=15 <user>@<gpu-host>`
3. **Your machine**, in another: `./loadtest/run.sh`
4. When it has finished, press Ctrl-C on the host. That turns the chat limits back on.

`run.sh` warms up first and stops if that shows errors. Then it goes through 5, 10, 15, 20, 30 and 40 students,
120 s each, and stops at the first overloaded level. The table at the end has the December results beside it.

Settings: `LEVELS="10 12 14"`, `DURATION=180s` (more answers, steadier p95), `THINK=30`, `COURSE`,
`STOP_ON_OVERLOAD=0`, `BASE_URL`, `TEST_USER`, `TEST_PASS`, `RUN_ID`, `QUERY_TIMEOUT_MS`.

Compare two runs: `python3 loadtest/analyze.py loadtest/results/<new> loadtest/results/<old>`.

A server has no `password123` accounts: pass `TEST_USER` and `TEST_PASS` of a faculty member who owns the course.

The test writes chat history and `query_log` rows for `faculty@test.com` (session prefix `lt-`).

## Verdicts (in `analyze.py`)

| Verdict | Rule |
|---|---|
| good | errors ≤ 2 %, refused ≤ 5 %, p95 first word ≤ 10 s, median ≥ 15 tok/s |
| usable | errors < 10 %, p95 first word ≤ 30 s |
| overload | anything worse, or no finished answers |

Every question is about the course, so **refused** should be near 0: a rise under load means the off-subject
check timed out. A rise in **unverified** means the grounding check did.

Stop early if the GPU passes 95 °C or throttles.

## What to try next

Change one thing, run again and compare. December's limits were KV cache space (23,552 tokens, about 3 full
requests) and the CPU embedding server (about 50 tokens/s).

| If you see | Try |
|---|---|
| `Waiting` requests and KV usage near 100 % in the vLLM log lines | `VLLM_KV_DTYPE=fp8` (about twice the tokens; compare answer quality) |
| Slow first words while the GPU isn't full, `embed` near 800 % CPU | `docker-compose.gpu-embed.yml` (embeddings computed on the GPU; costs KV cache) |
| The chat container runs out of GPU memory | `VLLM_GPU_UTIL=0.93` |

With an extra compose file, start the host side as
`COMPOSE_FILES="docker-compose.yml docker-compose.gpu.yml docker-compose.gpu-embed.yml" ./loadtest/host.sh`.

## Notes

- Each VU opens a fresh WS connection per query (the UI keeps one per session); query metrics
  exclude connect/auth time.
- Each VU keeps one session id for the whole run, so its history grows like a real student's.
- The HTTP rate limit (`RATE_LIMIT_DEFAULT`) does not apply to WebSocket messages; login happens once in `setup()`.
- `k6/ws` is the native k6 WebSocket module.
