# Docs

| Doc | What's in it |
|---|---|
| [`../CONTRIBUTING.md`](../CONTRIBUTING.md) | **Start here.** Setup, code tour, workflow, recipes for endpoints, migrations and pages |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | System design: services, storage, chat pipeline, scope guardrails, curriculum extraction, knowledge tracing |
| [`API.md`](API.md) | HTTP and WebSocket endpoint reference (the live OpenAPI schema is at `http://localhost:8001/docs` in dev) |
| [`HOSTING.md`](HOSTING.md) | Deployment runbook: GPU host, Caddy, health checks, Prometheus/Grafana, backups and restore, changing the embedding model |
| [`COLLAB_PORT.md`](COLLAB_PORT.md) | How to port VIT Collab Hub features onto the collab base (`COLLAB_ENABLED`) |
| [`research/`](research/) | Research briefs, roadmap, stakeholder overview, compiled LaTeX documentation. These are **snapshots** and may lag the code |

**Keeping docs honest:** if your PR changes behaviour, an endpoint, a setting or the setup steps, update the matching doc in the same PR. When the code and a doc disagree, the code wins. Fix the doc.
