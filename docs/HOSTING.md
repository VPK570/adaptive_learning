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
- Never run `make deploy` (that deploys the EC2 demo; `publish.yml` publishes from `main` only).
- Images: `ghcr.io/vpk570/adaptive_learning-backend|frontend:${TAG:-latest}`; pin with `TAG=sha-<short>`.
- Services: caddy (host 80/443), frontend :3000, backend :8001, worker (Celery, `--concurrency=4`),
  beat, redis, surrealdb (SurrealKV), chat (vLLM), embed (llama.cpp), storage-init.
- storage-init (in the base compose file, so every deployment gets it) runs as root once per `up` and
  chowns `backend/storage` and `backend/uploads` to `appuser`; backend and worker wait for it.
  Re-running is safe. Existing root-owned host directories are fixed on the next `up`.
- Run `make check-config` before deploying: it validates both compose files, the Caddyfile, and
  Caddy/Next/backend route parity.

## Health probes
- `/healthz`: liveness. Always 200 while the process runs; used by the image's HEALTHCHECK.
- `/readyz`: readiness. 503 unless SurrealDB and the Redis broker each answer within 2 s. Point load
  balancers and uptime monitors here. The compose `backend` healthcheck uses it, so
  `docker compose ps` shows the backend unhealthy while a dependency is down.
- `/health`: human-readable dependency report, always 200, includes LLM/embedding providers. Provider
  probes are cached for 30 s, so a public endpoint cannot be used to hammer external APIs. Provider
  outages are deliberately not part of readiness.
- `worker`: `celery inspect ping` against its own node every 60 s. `beat`: runs with
  `app.beat_heartbeat:HeartbeatScheduler`, which touches `/tmp/celery-beat-heartbeat` on every tick
  (`--max-interval 30`); the healthcheck (`python -m app.beat_heartbeat`) fails when the file is
  missing or older than 120 s (`BEAT_HEARTBEAT_MAX_AGE_S`), so a hung or dead beat shows unhealthy.
- `/readyz` probes only the existing SurrealDB connection. If there is none, it starts one shared
  background reconnect and answers 503; its 2 s timeout never cancels a reconnect in progress.
- `/health` refreshes the provider cache single-flight: concurrent requests share one probe.
- Not covered yet (#123): metrics export, alerting rules and a runbook.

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
  `flush_interval -1` (SSE); everything else → `{$FRONTEND_UPSTREAM:frontend:3000}`. `prod.sh` runs
  this same file with local upstreams instead of generating its own.
- Next.js rewrites via `API_PROXY_TARGET=http://backend:8001`.
- API docs: Caddy answers 404 for `/docs`, `/redoc` and `/openapi.json`, whatever `ENV` is, and the
  backend disables them when `ENV=production`. Open them on the host at `http://localhost:8001/docs`.
- CORS: Caddy serves app and API from one origin, so no CORS is needed. `CORS_ORIGINS` should list
  explicit origins. **Upgrade note:** with `ENV=production`, a `*` entry is now dropped at startup
  (logged at ERROR, `CORS_ORIGINS contains '*'`) and only the explicit origins are allowed; with `*`
  alone, cross-origin requests stop working and same-origin traffic through Caddy is unaffected. The
  backend still starts. Replace `*` in `backend/.env` with the real origin(s) to clear the error.
- Local access: `ssh -L 8080:localhost:80 <user>@<gpu-host>` → `http://localhost:8080`.
- Temporary external share: `cloudflared tunnel --url http://localhost:8080` (random trycloudflare.com URL;
  keep SSH session and cloudflared alive; no auth in front of the login page).
- Dev accounts (host `ENV=development`): student/faculty/admin@test.com, password `password123`.

## Ingestion (BAHUM111 example)
- Corpus: 24 PDFs → 1,111 chunks (174 text + 937 image). PDFs in `backend/storage/pdfs/<course_code>/`.
- Upload via UI or `POST /ingest`; Celery worker processes. Health/stats via `GET /stats?course_code=`.
- Config (`backend/app/config.py`): `IMAGE_MAX_BATCH_SIZE=1`, `IMAGE_MAX_PER_PDF=50`,
  text embed timeout 60 s, image 180 s, `RAG_TOP_K=5`.
- Progress: Celery `PROGRESS` meta → `GET /tasks/{task_id}` (`stage/done/total/percent`).
- `IMAGE_MAX_PER_PDF` silently drops images beyond the first 50 per PDF.

## Performance snapshot (A4000, 2026-12-12)
- One RAG query: prompt ~510 tok/s, generation 60–63 tok/s, KV 10.6 %→18.3 %, 2,001 streamed
  deltas / 7,651 chars in ~31 s.
- GPU during generation: 100 % util, 84–92 °C, ~140 W, 12.3 / 16.4 GB VRAM. Idle: 26–29 W, 64–75 °C.
- Capacity estimate: ~8–12 concurrent chats (20–30 tok/s each), ~25 active users, 40-user burst degraded.
- Levers: 4k max context, gpu-util 0.95, chunked prefill, `--max-num-seqs`, lower `RAG_TOP_K`,
  sample/skip verifier (verifier = 2nd LLM call per answer).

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

## Useful commands
```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml ps
docker compose -f docker-compose.yml -f docker-compose.gpu.yml logs -f backend worker chat embed
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --force-recreate backend worker
curl -s http://localhost:8080/stats?course_code=BAHUM111 -H "Authorization: Bearer <token>"
```

## Secrets
- `backend/.env` (host-only, gitignored): JWT_SECRET, provider keys, Redis/Surreal creds. Never commit.
- This document intentionally contains no passwords or keys.
