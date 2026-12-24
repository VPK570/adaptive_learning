# GPU Server & Hosting Runbook

Last verified: 2026-12-12. Machine-specific; do not treat as deployment policy for EC2.

## Host
- SSH: `<user>@<gpu-host>`, campus LAN behind VPN.
- Hardware: Intel i9-12900K (16c/24t), 30 GiB RAM, NVIDIA RTX A4000 16 GB (16,376 MiB).
- No sudo. Docker + nvidia-container-toolkit only.
- Checkout: `~/workspace/adaptive_learning`, branch `fix/27-paper-generation`.
- Remote: `github-vpk570` → `VPK570/adaptive_learning`.

## Deployment
- GPU host always runs both compose files:
  `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d`
  To have plain `docker compose`, `make migrate` and `make restore` include the GPU file too, put
  `COMPOSE_FILE=docker-compose.yml:docker-compose.gpu.yml` in the root `.env`.
- Never run `make deploy` (that deploys the EC2 demo; the CI `images` job publishes from `main` only, after tests pass).
- Images: `ghcr.io/vpk570/adaptive_learning-backend|frontend:${TAG:-latest}`; pin with `TAG=sha-<short>`. CI moves `latest` only after both images for a commit are pushed, so `latest` always names a matching backend/frontend pair.
- Services: caddy (host 80/443), frontend :3000 and backend :8001 (compose network only), worker (Celery, `--concurrency=4`),
  beat, redis, surrealdb (SurrealKV), chat (vLLM), embed (llama.cpp), storage-init.
- storage-init (in the base compose file, so every deployment gets it) runs as root once per `up` and
  chowns `backend/storage` and `backend/uploads` to `appuser`; backend and worker wait for it.
  Re-running is safe. Existing root-owned host directories are fixed on the next `up`.
- Run `make check-config` before deploying: it validates both compose files, the Caddyfile, and
  Caddy/Next/backend route parity.

## Local models (no cloud LLM/embedding)
- chat: vLLM `v0.34.0`; model `cyankiwi/Qwen3-VL-8B-Instruct-AWQ-4bit`; alias `local-vlm`;
  `--max-model-len 8192 --gpu-memory-utilization 0.90`; `ipc: host`; `HF_HOME=/models/hf-cache`.
- embed: llama.cpp `server`; `Qwen3-VL-Embedding-8B.Q6_K.gguf` + `mmproj-f16.gguf`;
  `--embedding --pooling last -c 4096`; alias `Qwen/Qwen3-VL-Embedding-8B`; CPU-only.
- Model files: `~/workspace/adaptive_learning/models/` (`gguf/` + `hf-cache/`). Pre-download on host.

## Networking & access
- Route map: `new_frontend/backend-routes.json` is the single list of backend paths. `next.config.mjs`
  builds its rewrites from it, and the `@api` matcher in `Caddyfile` must list the same paths
  (`backend/tests/test_route_parity.py` fails on drift, on an unproxied backend route, or on a frontend
  page routed to the backend). `/admin` is split: `/admin/metrics|stats|users` go to the backend,
  `/admin/dashboard` and `/admin/profile` stay frontend pages.
- `Caddyfile`: `SITE_ADDRESS=:80` (HTTP only); API paths → `{$BACKEND_UPSTREAM:backend:8001}` with
  `flush_interval -1` (SSE); everything else → `{$FRONTEND_UPSTREAM:frontend:3000}`. `scripts/prod.sh` runs
  this same file with local upstreams instead of generating its own.
- Next.js rewrites via `API_PROXY_TARGET=http://backend:8001`.
- API docs: Caddy answers 404 for `/docs`, `/redoc` and `/openapi.json`, whatever `ENV` is, and the
  backend disables them when `ENV=production`. The base compose file doesn't publish port 8001; for
  local development add `-f docker-compose.dev.yml`, which publishes the services on loopback, and open
  `http://localhost:8001/docs`.
- Client IP: rate limits before login and the login throttle need the real client address.
  - Caddy ignores `X-Forwarded-For` unless the peer is in `TRUSTED_PROXIES` (`backend/.env`, space-separated
    CIDRs, default loopback). Set it only if another proxy or tunnel sits in front of Caddy, to that
    proxy's address as Caddy sees it. For `cloudflared` on the Docker host that is the compose network's
    gateway. Never list a range that clients can connect from: they could then choose their own IP.
  - The backend trusts the header from `FORWARDED_ALLOW_IPS` (default loopback and private ranges, set in
    the image). Keep it covering the compose network, or every visitor shares one IP and one throttle.
  - `new_frontend/server.js` drops incoming `X-Forwarded-*` headers unless `TRUST_PROXY=true`, which
    compose sets because Caddy is in front of it.
- Request size: 15 MB for file uploads and 2 MB for anything else, counted while the body streams in, so a
  request without `Content-Length` is cut off too (413). Caddy refuses anything over 20 MB first.
- Content-Security-Policy: pages get theirs from `new_frontend/next.config.mjs`, API responses from the
  `Caddyfile`. A new external script, font, image host or API origin has to be added there.
- When SurrealDB is unreachable the API answers 503 with `Retry-After` and users stay signed in (a 401
  would sign them out). A failed model provider call gives 502. If Redis is down, rate limits are counted
  in memory until it is back.
- CORS: Caddy serves app and API from one origin, so no CORS is needed. `CORS_ORIGINS` should list
  explicit origins. **Upgrade note:** with `ENV=production`, a `*` entry is now dropped at startup
  (logged at ERROR, `CORS_ORIGINS contains '*'`) and only the explicit origins are allowed; with `*`
  alone, cross-origin requests stop working and same-origin traffic through Caddy is unaffected. The
  backend still starts. Replace `*` in `backend/.env` with the real origin(s) to clear the error.
- Local access: `ssh -L 8080:localhost:80 <user>@<gpu-host>` → `http://localhost:8080`.
- Temporary external share: `cloudflared tunnel --url http://localhost:8080` (random trycloudflare.com URL;
  keep SSH session and cloudflared alive; no auth in front of the login page).
- Development accounts exist only with `ENV=development` and `CREATE_DEV_USERS=true`. Never set those on a server.

## Ingestion (BAHUM111 example)
- Corpus: 24 PDFs → 1,111 chunks (174 text + 937 image). PDFs in `backend/storage/pdfs/<course_code>/`.
- Upload via UI or `POST /ingest`; Celery worker processes. Health/stats via `GET /stats?course_code=`.
- Config (`backend/app/config.py`): `IMAGE_MAX_BATCH_SIZE=1`, `IMAGE_MAX_PER_PDF=50`,
  text embed timeout 60 s, image 180 s, `RAG_TOP_K=5`.
- Progress: Celery `PROGRESS` meta → `GET /tasks/{task_id}` (`stage/done/total/percent`).
- Retries: a failed ingest retries up to 2 times (backoff ~30 s, then ~120 s, ±20 % jitter), but only for
  transient errors: provider 429/5xx/timeouts, network errors, SurrealDB connection drops (`is_transient` in
  `app/tasks.py`). While waiting the task is `RETRY` (stage `retrying`, with a message) and keeps its upload;
  bad PDFs and other errors fail at once. Cancelling during the wait still removes the upload.
- `IMAGE_MAX_PER_PDF` silently drops images beyond the first 50 per PDF.

## Performance snapshot (A4000, 2026-12-12)
- One RAG query: prompt ~510 tok/s, generation 60–63 tok/s, KV 10.6 %→18.3 %, 2,001 streamed
  deltas / 7,651 chars in ~31 s.
- GPU during generation: 100 % util, 84–92 °C, ~140 W, 12.3 / 16.4 GB VRAM. Idle: 26–29 W, 64–75 °C.
- Capacity estimate: ~8–12 concurrent chats (20–30 tok/s each), ~25 active users, 40-user burst degraded.
- Load test 2026-12-15: good for 5 students, overloaded at 8. KV cache (23,552 tokens) was full with 3–9 requests
  running. The embedding server reads about 50 tokens/s on the CPU.
- Since then: vLLM may use 97 % of the GPU, chat requests go before background ones, and the off-subject check
  embeds a 600-character excerpt of each answer. Not load-tested yet: see `loadtest/README.md`.

## Known quirks / troubleshooting
- GPU-host containers have no DNS/outbound: bake caches at build (`tiktoken cl100k_base`, nltk) and
  pre-download models. Runtime downloads will fail.
- No sudo: no apt/modprobe. CPU reaches 90–100 °C during bulk image embedding; PL2 powercap not applied
  (RAPL files root-owned; optional privileged sidecar or `cpus:`/llama.cpp thread limits).
- Campus VPN blocks port 80 → always use the SSH `-L` tunnel.
- Celery `result_expires=3600`: expired task IDs return `PENDING` forever in the UI.
- Embed server is shared: query embeddings get slow (~7 s) while bulk image ingestion runs.
- `httpx.ReadTimeout` / `[embed_text_batch] failed after 3 retries` logs during 4-way image ingestion are
  non-fatal (text falls back per-chunk, image batch skipped). `embed | stop: cancel task` is llama.cpp cancel noise.
- Ingestion classification also calls the chat model; expect chat latency spikes during bulk ingest.

## Schema migrations
- The schema lives in numbered migrations under `backend/app/migrations/` (`0001_baseline.py`, ...).
  Applied ones are recorded in the `schema_migration` table with a checksum; the HNSW dimension is in
  `schema_meta:embedding`.
- The one-shot `migrate` service (`python -m app.migrate`) runs on every `up` before backend, worker and
  beat start (`service_completed_successfully`). It holds the `schema_lock:migrate` record while it works,
  so parallel runs queue instead of racing. The holder renews the lock every minute, so a long
  reindex is not mistaken for a crashed run.
- backend/worker/beat never change the schema (compose forces `AUTO_MIGRATE=false`). On first DB connect
  they check the version and the embedding dimension and exit with a clear error if the DB is behind,
  newer than the image, has an edited migration, or was indexed at a different dimension.
- Status: `docker compose -f docker-compose.yml -f docker-compose.gpu.yml run --rm migrate python -m app.migrate --status`
- Crashed runner left the lock behind (locks older than 30 min are broken automatically):
  `docker compose -f docker-compose.yml -f docker-compose.gpu.yml run --rm migrate python -m app.migrate unlock`
- Adding a schema change: add `NNNN_slug.py` with a `SQL` string (next number). Never edit an applied
  migration; its checksum is verified on every start.
- Rolling back an image to one older than the DB schema fails closed ("schema is newer than this code").
  Roll back the DB too (`make restore` from the backup taken before the upgrade) or roll forward.

## Changing the embedding model / dimension (reindex)
Changing `EMBEDDING_DIM` or the embedding model makes every stored vector and HNSW index stale. Services
refuse to start until the DB is reindexed. Procedure:

1. **Backup.** `make backup` (#121). Note the backup name; it is the rollback.
2. **Quiesce.** Stop ingestion and API traffic so nothing writes vectors mid-reindex:
   `docker compose -f docker-compose.yml -f docker-compose.gpu.yml stop worker beat backend frontend`
3. **Configure.** Set the new embedding model and `EMBEDDING_DIM=<N>` in `backend/.env` (and in
   `docker-compose.gpu.yml` for `migrate`, `backend`, `worker`). Make sure the `embed` service serves
   the new model.
4. **Dry run.** `docker compose -f docker-compose.yml -f docker-compose.gpu.yml run --rm migrate python -m app.migrate reindex --dim <N>` prints what it will do.
5. **Reindex.** `docker compose -f docker-compose.yml -f docker-compose.gpu.yml run --rm migrate python -m app.migrate reindex --dim <N> --confirm`
   It checks the provider really returns N-d vectors, takes the migration lock, drops the HNSW indexes,
   re-embeds every `text_chunk`, `image_chunk`, `curriculum_chunk` row and the cached `course_topic`
   vectors, recreates the indexes at N dims and records N in `schema_meta`. Search is down meanwhile.
   Image chunks are re-embedded from their stored text description (image bytes are not kept in the DB);
   re-upload a PDF to get multimodal image vectors back for it.
6. **Verify.** The command fails unless row counts are unchanged, no vector has the wrong length, every
   index reports N dims and an HNSW search returns hits. Then `... python -m app.migrate --status`, start
   the stack (`docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d`), and run a chat query against an ingested course.
7. **Rollback.** If the reindex or verification fails, or answers look wrong: stop the stack, put the old
   model/`EMBEDDING_DIM` back in `backend/.env`, `make restore` the backup from step 1, and `up -d`.
   A partly reindexed DB is not usable with either config, so always restore rather than resume.

## Useful commands
```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml ps
docker compose -f docker-compose.yml -f docker-compose.gpu.yml logs -f backend worker chat embed
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --force-recreate backend worker
curl -s http://localhost:8080/stats?course_code=BAHUM111 -H "Authorization: Bearer <token>"
```

## Secrets
- `backend/.env` (host-only, gitignored): JWT_SECRET, provider keys, Redis/Surreal creds. Never commit.
- Compose itself reads `SURREAL_USER`, `SURREAL_PASS` and `REDIS_PASSWORD` from the root `.env` to configure
  the database and Redis containers. The Surreal values must match `backend/.env`.
- This document intentionally contains no passwords or keys.
- **Every server: run `make secure-host` once**, after the first start (and after updating an older one). It takes a
  backup, sets `ENV=production`, replaces the default database, Redis and Grafana passwords, and gives every account
  that still has the README's password a new one, written to `~/vbook-logins-<time>.txt`. About a minute of downtime.
  `./scripts/secure_host.sh --rotate` replaces the three service passwords again later.
- Don't change `SURREAL_PASS` by hand: SurrealDB reads it only when the database is created, so the app would be
  locked out. The script changes it inside the database first.
- With `ENV=production` nobody can sign in with the README's password, whoever's account it is.
- First admin on a new server: `docker compose exec backend python -m app.accounts create-admin you@example.edu`.
  Locked out: the same with `reset-password`.

## Backups and restore

### Targets

| | Target | How |
|---|---|---|
| **RPO** (max data loss) | 24 h | nightly `make backup` from cron |
| **RTO** (time to restore service) | 1 h | `make restore` into a clean stack on the same or a replacement host; the import itself takes minutes at pilot scale |

The operator who runs the server owns the backups: the nightly cron job, a
monthly `make restore-drill`, and keeping a copy of the secrets (below).

### What is covered

| Data | Where it lives | Backed up? |
|---|---|---|
| SurrealDB (users, courses, chunks + embeddings, knowledge state, logs) | `surreal_data` volume | Yes. Logical `surreal export` through the running server, never a copy of the live SurrealKV files |
| Uploaded PDFs | `backend/storage` (bind mount) | Yes |
| Chat images | `backend/uploads` (bind mount) | Yes |
| Redis | `redis_data` volume | **No.** It holds only the Celery broker and task results. A restored stack starts with an empty Redis; an ingestion that was running at backup time must be uploaded again |
| `backend/.env`, root `.env` (API keys, `JWT_SECRET`, DB/Redis passwords) | repo checkout | **No, on purpose.** Keep them in a password manager or another sealed copy. Without the same `JWT_SECRET`, existing logins are invalidated but no data is lost |
| Caddy certificates | `caddy_data` volume | No. Caddy re-issues them |

### Backup

```bash
make backup                      # = scripts/backup.sh
```

The stack must be running (at least `surrealdb`). One run does the following:

1. Exports the app namespace/database with `surreal export`. Row counts per table are taken before and after the export. If rows changed during the export, it retries once and otherwise records `counts_consistent: false`.
2. Tars `backend/storage` and `backend/uploads` and records a sha256 for every file. If the current user can't read those root-owned directories, a throwaway `alpine` container with read-only mounts does it instead.
3. Writes `manifest.json` (git sha, SurrealDB version, backend image, row counts per table, migration tables, one sample PDF and one sample chat image) and `SHA256SUMS`.
4. Packs everything into `backups/alp-backup-<UTC ts>.tar.zst` with a `.sha256` sidecar. It then re-extracts the archive and checks it before counting the backup as done.
5. Applies retention, rsyncs to the off-host target if one is set, then writes `backups/last_success` (Unix epoch).

If any step fails, the script exits non-zero and leaves `last_success` unchanged. A retention problem, such as a corrupt old archive, doesn't stop the off-host copy of the new backup, and that week's other archives are then kept. There is no alerting yet. A future metrics exporter can report backup age from `last_success`.

DB credentials come from the environment or from `.env` (`SURREAL_USER`/`SURREAL_PASS`, default `root/root`) and `backend/.env` (`SURREAL_NS`/`SURREAL_DB`). They are passed to `docker compose exec` as environment variables, never on the command line, and never logged.

| Variable | Default | Meaning |
|---|---|---|
| `BACKUP_DIR` | `backups` (repo-relative) | Local destination; created with mode 700 |
| `BACKUP_KEEP_DAILY` | `7` | Newest daily archives kept as-is |
| `BACKUP_KEEP_WEEKS` | `8` | Weekly archives kept |
| `BACKUP_RSYNC_TARGET` | unset (skip) | `user@host:/path` for the off-host copy. SSH keys and host config come from the operator's `~/.ssh`. Runs with `BatchMode=yes` |
| `BACKUP_RSYNC_MAX_DELETE` | `10` | Most files one run may delete off-host. Protects the remote copies if the local directory is emptied or lost |

**Retention.** The newest 7 dailies (`.tar.zst`) are kept unchanged. Older
archives are grouped by ISO week. The newest one in each week becomes that
week's weekly and is recompressed with `xz -9` (`.tar.xz`). All other archives
in that week are deleted. Only the newest 8 weeklies are kept, so the archives
reach back about 9 weeks. The rsync runs after pruning with `--delete`. That
deletion applies only to `alp-backup-*` files, so the remote mirrors local
retention and nothing else in the remote directory is touched.

**Nightly cron** (crontab of a user in the `docker` group, on the server):

```cron
30 2 * * * cd /path/to/adaptive_learning && BACKUP_RSYNC_TARGET=backup@nas.example:/srv/backups/adaptive_learning make backup >> /var/log/adaptive-backup.log 2>&1
```

### Restore drill (monthly, and after any change to these scripts)

```bash
make restore-drill                        # newest archive in backups/
make restore-drill BACKUP=backups/alp-backup-20261218T023000Z.tar.zst
```

The drill restores into a throwaway compose project (`alp-drill-<ts>`). That project has fresh volumes, its own container names and a temporary copy of the files, so it cannot touch production data. Only `surrealdb`, `redis` and `backend` are started, and no ports are published. The drill then checks:

1. The archive sidecar and every component checksum, before anything is touched.
2. `surreal import` into an empty database, then row counts per table against the manifest. A mismatch fails the drill unless the backup was flagged `counts_consistent: false`.
3. Every restored file against `files.sha256`.
4. Backend health: `/healthz`, the backend container can read the sample PDF, and the sample chat image is served byte-for-byte through a signed URL (images from before signed URLs are compared on disk).

The drill stack is torn down afterwards (`--keep` on `scripts/restore.sh` leaves it up for inspection). The drill uses the production `backend/.env`. Set `EMBEDDING_DIM` there, otherwise backend startup makes one embedding call to probe the dimension.

### Restore into production

`make restore` refuses to run if the target database already has tables or if `backend/storage` / `backend/uploads` are not empty. Make the stack clean first:

```bash
docker compose down                                          # stop everything
docker volume rm <project>_surreal_data <project>_redis_data # <project> = repo dir name unless COMPOSE_PROJECT_NAME is set
sudo mv backend/storage backend/storage.old-$(date +%F)      # keep the old files until the restore is verified
sudo mv backend/uploads backend/uploads.old-$(date +%F)
mkdir backend/storage backend/uploads
make restore BACKUP=backups/alp-backup-20261218T023000Z.tar.zst
```

On a replacement host, first check out the repo at the `git_sha` in the
manifest (or the image tag you deploy), put the saved `.env` files back, and
copy the archive and its `.sha256` sidecar from the off-host target.

The restore runs the same checks as the drill. It starts `surrealdb` and
`redis`, imports the database, checks row counts, extracts and checks the
files, starts the full stack, and then checks `/healthz`, the PDF and the chat
image. If the bind-mount directories are root-owned, the files are extracted
through a helper container.

**Schema version.** The backup records tables whose name contains
`migration` (see #120) in `manifest.json` under
`database.migration_tables`. The restore prints them. Deploy the code version
from the manifest's `git_sha` (or newer, if its migrations upgrade
cleanly), so the schema the backend expects matches the restored data.

### Destructive `make clean`

`make clean` runs `docker compose down -v`, which deletes the SurrealDB and
Redis volumes. It now prints what will be destroyed and refuses unless you pass
`CONFIRM=yes`. Run `make backup` first. `backend/storage`, `backend/uploads`
and `backups/` are never removed by it.

### Testing the scripts

`make test-backup` (also part of `make test` and CI) runs
`scripts/test_backup.sh`. It is offline and needs no Docker. It covers archive
creation, sidecar and component checksum verification (including corrupted and
tampered archives), file extraction, and retention pruning, using fake dated
archives.

## Health checks and monitoring

### Which probe to use

| Endpoint | Meaning | Calls dependencies? | Use it for |
|---|---|---|---|
| `GET /healthz` | Liveness: the API process is up and serving. Always 200. | No | Restart decisions (the image `HEALTHCHECK`), "is the process wedged?" |
| `GET /readyz` | Readiness: SurrealDB and the Redis broker each answered within `READINESS_TIMEOUT` (2 s). **503** when either fails. | SurrealDB `RETURN 1` on its own connection (a busy pool still counts as ready), Redis `PING` | Load balancer / proxy routing, compose `depends_on`, uptime monitors |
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

`redis` (an authenticated `PING`), `surrealdb`, `frontend`, `caddy`, `prometheus`, `grafana` and, on the GPU host, `embed` (healthy only once the model has loaded) have checks as well.

On `docker compose stop`, backend and surrealdb get 30 s and the worker 2 min to finish what they are doing before they are killed.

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

Access lines for `/healthz`, `/readyz` and `/metrics` are only logged when they fail. Uvicorn's own access log is off: it repeated these lines and included query strings, which hold chat-image signatures.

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
