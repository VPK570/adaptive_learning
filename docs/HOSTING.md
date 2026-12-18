# GPU Server & Hosting Runbook

## Health checks and monitoring

### Which probe to use

| Endpoint | Meaning | Calls dependencies? | Use it for |
|---|---|---|---|
| `GET /healthz` | Liveness: the API process is up and serving. Always 200. | No | Restart decisions (the image `HEALTHCHECK`), "is the process wedged?" |
| `GET /readyz` | Readiness: SurrealDB and the Redis broker each answered within `READINESS_TIMEOUT` (2 s). **503** when either fails. | SurrealDB `RETURN 1`, Redis `PING` | Load balancer / proxy routing, compose `depends_on`, uptime monitors |
| `GET /health` | Human-readable dependency report including LLM and embedding providers. Always 200, `status: ok/degraded`. | DB ping, plus the provider cache | Debugging only; do not route on it |
| `GET /metrics` | Prometheus scrape. Internal only (see below). | DB/Redis pings, Redis counters | Prometheus |

- A proxy should route on `/readyz` and restart on `/healthz`. Pulling an instance out of rotation when the DB is down is right; restarting it is not, because a restart will not fix the DB.
- Provider (LLM/embedding) health **never gates readiness**. An outage at Gemini/OpenRouter or the local vLLM should show as "degraded", not take the API offline. Provider probes are cached for `PROVIDER_HEALTH_TTL` (60 s), single-flight, so no number of `/health`, `/readyz` or `/metrics` requests causes more than one provider call per TTL. `/readyz` only reports the last cached result (`providers: unknown` until the first probe) and never waits on a provider.
- Bodies contain only `ok`/`error` per dependency: no URLs, keys or error text.
- Caddy routes `/readyz` and `/health*` to the backend; `/metrics` returns 404 on the public site.

### Compose healthchecks

| Service | Check | Detects |
|---|---|---|
| `backend` | `/readyz` every 30 s | DB or Redis unreachable (frontend waits for this before starting) |
| `worker` | `python -m app.healthcheck worker`: a Celery ping to `celery@$HOSTNAME` through the broker | Worker stalled, not consuming, or broker down |
| `beat` | `python -m app.healthcheck beat --max-age 120`: age of `BEAT_HEARTBEAT_FILE`, touched on every scheduler tick (at least every 30 s) | Beat hung or dead |

Beat also schedules a `heartbeat_task` every 30 s. The worker that runs it records the time in Redis, so `celery_worker_last_heartbeat_timestamp_seconds` proves the whole beat → Redis → worker path. Docker only marks a container unhealthy; it does not restart it. Check with `docker compose ps`.

### Metrics and dashboards

`docker compose up -d` also starts **Prometheus** (`prom/prometheus:v3.5.0`, 30-day retention, volume `prometheus_data`) and **Grafana** (`grafana/grafana:12.1.0`). Both bind to `127.0.0.1` only. Reach them over SSH:

```bash
ssh -L 3002:localhost:3002 -L 9090:localhost:9090 <gpu-host>
# Grafana: http://localhost:3002 (admin / $GRAFANA_ADMIN_PASSWORD, default "changeme": set it in the root .env)
# Prometheus: http://localhost:9090
```

The Prometheus datasource and the **Adaptive Learning - Operations** dashboard are provisioned from `monitoring/`. Edit `monitoring/grafana/dashboards/adaptive-learning.json` and restart Grafana to change it (UI edits are not saved).

`/metrics` access: allowed for a direct request from a loopback or private (RFC 1918 / ULA) address that has **no** `X-Forwarded-For` / `X-Real-IP` / `Forwarded` header. That covers Prometheus on the compose network. Anything that came through Caddy or the Next proxy carries those headers and gets 403. To scrape from elsewhere, set `METRICS_TOKEN` and send `Authorization: Bearer <token>`. `METRICS_ALLOW_PRIVATE_NETWORKS=false` makes the token mandatory. The JWT auth middleware skips `/metrics` (it is in `PUBLIC_PREFIXES` in `backend/server.py`) because the handler does this check itself. The JSON `/admin/metrics` stays admin-only.

Core signals:

| Metric | What |
|---|---|
| `http_requests_total{method,route,status}`, `http_request_duration_seconds` | Rate, errors, latency. `route` is the template (`/courses/{course_code}`); requests rejected before routing (e.g. 401) are `unmatched` |
| `dependency_up{dependency}` | 1/0 from the last readiness check (`surrealdb`, `redis`) |
| `provider_up{provider}` | Cached LLM/embedding probe; informational |
| `db_pool_size`, `db_pool_connections_open`, `db_pool_in_flight` | SurrealDB pool usage |
| `db_query_duration_seconds`, `db_pool_wait_seconds`, `db_connection_errors_total` | DB call latency (including pool wait), queueing, reconnects |
| `celery_queue_length{queue}` | Messages waiting in Redis |
| `celery_tasks_total{task,state}` | `success` / `failure` (after all retries) / `retry`, counted by workers in Redis so they survive restarts |
| `ingestion_failures_total` | Failed `ingest_pdf_task` + `ingest_curriculum_task` |
| `celery_worker_last_heartbeat_timestamp_seconds{worker}`, `celery_beat_last_heartbeat_timestamp_seconds` | Worker / beat liveness |
| `backup_last_success_timestamp` | Unix time from `BACKUP_STATUS_FILE` (unix seconds or ISO-8601; otherwise the file mtime). Absent when the file is missing |
| `process_*`, `python_*` | API process memory, CPU, GC |

Backup age: set `BACKUP_STATUS_FILE` in `backend/.env` to the `last_success` file the backup job writes (#121), and mount its directory read-only into the `backend` service (for example `- /srv/backups:/backups:ro` with `BACKUP_STATUS_FILE=/backups/last_success`). Until then the backup panel shows "No data".

### Logs and request IDs

Every request gets an ID: the caller's `X-Request-ID` if it is 1 to 64 characters of `[A-Za-z0-9._-]`, otherwise a fresh 12-hex-char ID. It is returned in the `X-Request-ID` response header, attached to every log line for that request, and carried into Celery tasks the request enqueues. In compose, `LOG_FORMAT=json` writes one JSON object per line (`ts`, `level`, `logger`, `request_id`, `msg`, plus `method`/`path`/`status`/`duration_ms` on access lines):

```bash
docker compose logs backend worker | grep '"request_id": "3f9c0a1b2d4e"'
```

Access lines for `/healthz`, `/readyz` and `/metrics` are only logged when they fail.

### SurrealDB connection pool

The API keeps up to `SURREAL_POOL_SIZE` (default 8) SurrealDB websocket connections. Each DB call borrows one, so concurrent requests no longer queue on a single socket. Connections open lazily. A connection whose socket closed, or that raised a connection-level error, is discarded and the next call reconnects. If every connection is busy, callers wait up to `SURREAL_POOL_ACQUIRE_TIMEOUT` (30 s). Multi-statement transactions must stay inside one `query()` string, because consecutive calls can use different connections. Measured locally (20 concurrent `sleep(100ms)` queries): 1 connection 2.04 s, 4 connections 0.61 s, 8 connections 0.42 s.

### Runbook: suggested thresholds (dashboard guidance only)

There is **no alerting** (no Alertmanager, no notifier). The stat panels turn orange/red at these levels. Check the dashboard daily during the pilot and before each class.

| Signal | Look | Act | First steps |
|---|---|---|---|
| Readiness (`dependency_up` = 0, or `up{job="backend"}` = 0) | any 0 | 0 for 2 min | `docker compose ps`; `docker compose logs --tail=100 surrealdb redis backend`. Check disk (`df -h`) and memory. Restart the failed dependency, not the backend |
| 5xx ratio | > 1 % for 10 min | > 5 % for 10 min | Dashboard "Top routes by 5xx", then grep backend logs for `"level": "ERROR"` and follow the `request_id` |
| p95 latency, non-chat routes | > 1 s | > 2 s for 10 min | Check DB pool in-flight vs size and pool-wait p95. If saturated, raise `SURREAL_POOL_SIZE` |
| p95 latency, `/query`/`/chat` | > 10 s | > 20 s for 10 min | GPU (`nvidia-smi`), vLLM logs, `provider_up` |
| DB pool in flight ≥ size, or pool-wait p95 | > 100 ms | > 1 s | Raise `SURREAL_POOL_SIZE`; look for slow queries in SurrealDB logs |
| `db_connection_errors_total` | any increase | sustained | SurrealDB restarts or OOM (`mem_limit: 4g`) |
| Celery queue depth | > 20 for 15 min | > 50, or growing with worker healthy | Worker logs; `celery -A app.tasks inspect active` in the worker container |
| Worker heartbeat age | > 90 s | > 300 s | `docker compose ps worker beat`; restart the unhealthy one |
| Ingestion failures | any | > 20 % of ingests in 24 h | Worker logs by `request_id` of the upload; re-upload after fixing |
| Backup age | > 26 h | > 48 h | Backup job logs (#121); run a manual backup |
| Provider down (`provider_up` = 0) | any | > 10 min during class | Check the vLLM / embedding containers (`docker-compose.gpu.yml`) or the cloud provider status |
