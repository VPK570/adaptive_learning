# Load test — chat capacity

Tests the real student path: WebSocket `/query/ws` with JWT auth, streaming generation, verifier.
One k6 VU = one student: query → stream to `done` → think time → repeat. This answers "how many
people can it handle" as VUs with realistic think time, not raw QPS.

## Prerequisites

1. SSH tunnel up (tmux recommended):
   `ssh -N -L 8080:localhost:80 -o ServerAliveInterval=15 <user>@<gpu-host>`
2. Stack healthy, **no ingestion running** (Celery shares the chat/embed servers).
3. On the GPU host, in another terminal, capture everything into one file:
   `./loadtest/capture-host.sh` → `~/loadtest-full-<ts>.log` (all container logs + GPU + full
   vLLM metrics + docker stats). `./loadtest/monitor-host.sh` is the lighter GPU/vLLM-only loop.
   The host needs this folder: `scp -r loadtest user@host:~/workspace/adaptive_learning/`.
4. Every VU signs in as the same user, and the API allows one chat connection, one running query and
   20 queries a minute per user. For the test, set `WS_MAX_CONNECTIONS_PER_USER=0`,
   `WS_MAX_RUNNING_QUERIES_PER_USER=0` and `WS_QUERIES_PER_MINUTE=0` in the host's `backend/.env` and
   recreate the backend; put them back afterwards.
5. Off-peak / users warned. The test writes `query_log` and chat-history rows for
   `faculty@test.com` (~300–600 rows per full run, session prefix `lt-`).

## Run

```bash
./loadtest/run.sh
```

Defaults: levels `1 5 10 15 20 30 40` VUs, 90 s per level, 30 s cooldown, 25 s think time.
Override with env, e.g.:

```bash
LEVELS="5 10 20" DURATION=120s THINK=30 COURSE=BAHUM111 ./loadtest/run.sh
```

Other knobs: `BASE_URL`, `TEST_USER`, `TEST_PASS`, `RUN_ID`, `QUERY_TIMEOUT_MS`.

Results: `loadtest/results/<run>/vus-<N>.json` (k6 summary) + a table printed by
`loadtest/analyze.py` at the end (rerun any time with `python3 loadtest/analyze.py <dir>`).

## Pass criteria (edit in analyze.py if you disagree)

| Verdict | Rule |
|---|---|
| good | error rate ≤ 2 %, p95 TTFT ≤ 10 s, median ≥ 15 tok/s |
| usable | error rate ≤ 10 %, p95 TTFT ≤ 30 s |
| overload | anything worse, or zero completed queries |

`run.sh` continues when a level fails its thresholds (k6 exits non-zero by design).

## Stop early if

- GPU temperature > 95 °C or power throttling (watch `monitor-host.log`).
- Error rate > 10 % or timeouts at a level — no point pushing higher; note the level and Ctrl-C.
- Backend logs show repeated 5xx (`docker compose ... logs -f backend`).

## Notes

- Each VU opens a fresh WS connection per query (the UI keeps one per session); query metrics
  exclude connect/auth time.
- Each VU keeps one session id for the whole run, so its history grows like a real student's.
- The HTTP rate limit (`RATE_LIMIT_DEFAULT`) does not apply to WebSocket messages; login happens once in `setup()`.
- `k6/ws` is the native k6 WebSocket module.
- After the run, compare `~/loadtest-metrics.log` peaks: `num_requests_waiting`, KV %, TTFT.
- Optional tuning (needs a chat restart): `--enable-chunked-prefill`, `--max-num-seqs 16`,
  `--gpu-memory-utilization 0.95`; re-run levels 10/20/30 to compare.
