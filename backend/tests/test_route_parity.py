"""#124: Caddy and Next route the same paths to the backend, and no frontend page is shadowed."""
import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ROUTES = json.loads((REPO / "new_frontend" / "backend-routes.json").read_text())
# FastAPI's Swagger helper sits under /docs and is not worth its own entry.
# /metrics is scraped on the Docker network only; Caddy answers it with 404 (see Caddyfile).
IGNORED_BACKEND_PATHS = {"/docs/oauth2-redirect", "/metrics"}


def _routed_to_backend(path: str) -> bool:
    if path in ROUTES["exact"]:
        return True
    return any(path == p or path.startswith(p + "/") for p in ROUTES["prefixes"])


def _caddy_api_paths() -> list[str]:
    text = (REPO / "Caddyfile").read_text()
    m = re.search(r"@api \{\s*path ([^\n]+)\n", text)
    assert m, "Caddyfile has no @api path matcher"
    return m.group(1).split()


def test_caddy_matcher_matches_route_map():
    expected = [x for p in ROUTES["prefixes"] for x in (p, p + "/*")] + ROUTES["exact"]
    assert sorted(_caddy_api_paths()) == sorted(expected)


def test_caddy_blocks_api_docs_before_proxying():
    text = (REPO / "Caddyfile").read_text()
    m = re.search(r"@apidocs \{\s*path ([^\n]+)\n", text)
    assert m, "Caddyfile must 404 the API docs"
    assert {"/docs", "/redoc", "/openapi.json"} <= set(m.group(1).split())
    assert text.index("handle @apidocs") < text.index("handle @api {")


def test_next_config_reads_route_map():
    cfg = (REPO / "new_frontend" / "next.config.mjs").read_text()
    assert "backend-routes.json" in cfg
    assert "source: '/" not in cfg, "hard-coded rewrite found; add it to backend-routes.json instead"


def test_every_backend_route_is_reachable():
    import server
    paths = {r.path for r in server.app.routes if getattr(r, "path", None)}
    concrete = {re.sub(r"\{[^}]+\}", "x", p) for p in paths} - IGNORED_BACKEND_PATHS
    missing = sorted(p for p in concrete if not _routed_to_backend(p))
    assert not missing, f"backend routes not proxied: {missing}"


def _frontend_pages() -> list[str]:
    app_dir = REPO / "new_frontend" / "src" / "app"
    pages = []
    for page in app_dir.rglob("page.tsx"):
        parts = [p for p in page.parent.relative_to(app_dir).parts if not p.startswith("(")]
        pages.append("/" + "/".join("x" if p.startswith("[") else p for p in parts))
    return pages


@pytest.mark.parametrize("page", _frontend_pages())
def test_frontend_pages_are_not_sent_to_backend(page):
    assert not _routed_to_backend(page)


def test_caddy_never_proxies_metrics():
    text = (REPO / "Caddyfile").read_text()
    assert "@metrics path /metrics /metrics/*" in text
    assert text.index("handle @metrics") < text.index("handle @api {")
