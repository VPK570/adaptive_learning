"""Unit tests for production readiness: self-hosted model routing, invite-only auth, and endpoint hardening."""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.auth import create_access_token
from app.config import Settings
from app.provider_router import ProviderRouter


class TestProductionConfig:
    def test_production_requires_strong_jwt_secret(self, monkeypatch):
        monkeypatch.setattr(Settings, "ENV", "production")
        monkeypatch.setattr(Settings, "JWT_SECRET", "short")
        with pytest.raises(RuntimeError, match="JWT_SECRET"):
            Settings()

    def test_production_accepts_strong_jwt_secret(self, monkeypatch):
        monkeypatch.setattr(Settings, "ENV", "production")
        monkeypatch.setattr(Settings, "JWT_SECRET", "a" * 32)
        s = Settings()
        assert s.ENV == "production"


class TestSelfHostedProviderRouter:
    @pytest.mark.asyncio
    async def test_self_hosted_chat_without_api_key(self, monkeypatch):
        monkeypatch.setattr("app.provider_router.settings.LLM_PROVIDER", "self_hosted")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_BASE_URL", "http://gpu.local:8000/v1")
        monkeypatch.setenv("SELF_HOSTED_API_KEYS", "")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_API_KEY", "")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_CHAT_MODEL", "qwen-2.5-32b")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_FALLBACK", False)

        router = ProviderRouter()
        mock_resp = MagicMock()
        mock_resp.is_success = True
        mock_resp.json.return_value = {"choices": [{"message": {"content": "Hello from local GPU"}}]}

        with patch.object(router._client, "post", new=AsyncMock(return_value=mock_resp)) as mock_post:
            out = await router.chat([{"role": "user", "content": "hi"}])

        assert out == "Hello from local GPU"
        call_url = mock_post.call_args.args[0]
        call_headers = mock_post.call_args.kwargs["headers"]
        call_json = mock_post.call_args.kwargs["json"]
        assert call_url == "http://gpu.local:8000/v1/chat/completions"
        assert "Authorization" not in call_headers
        assert call_json["model"] == "qwen-2.5-32b"
        await router.aclose()

    @pytest.mark.asyncio
    async def test_self_hosted_multimodal_and_text_only_embed(self, monkeypatch):
        monkeypatch.setattr("app.provider_router.settings.EMBEDDING_PROVIDER", "self_hosted")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_BASE_URL", "http://gpu.local:8000/v1")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_EMBED_URL", "http://embed.local:8001/v1")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_EMBED_MODEL", "bge-vl")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_MULTIMODAL_EMBED", False)
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_API_KEY", "secret-gpu-key")

        router = ProviderRouter()
        mock_resp = MagicMock()
        mock_resp.is_success = True
        mock_resp.json.return_value = {"data": [{"embedding": [0.1, 0.2, 0.3]}]}

        with patch.object(router._client, "post", new=AsyncMock(return_value=mock_resp)) as mock_post:
            res = await router.embed_images([{"text": "diagram caption", "image_b64": "AAAA", "mime_type": "image/png"}])

        assert res["embeddings"] == [[0.1, 0.2, 0.3]]
        assert mock_post.call_args.args[0] == "http://embed.local:8001/v1/embeddings"
        assert mock_post.call_args.kwargs["json"]["input"] == ["diagram caption"]
        assert mock_post.call_args.kwargs["headers"]["Authorization"] == "Bearer secret-gpu-key"
        await router.aclose()

    @pytest.mark.asyncio
    async def test_self_hosted_multimodal_image_uses_content_arrays(self, monkeypatch):
        monkeypatch.setattr("app.provider_router.settings.EMBEDDING_PROVIDER", "self_hosted")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_BASE_URL", "http://gpu.local:8000/v1")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_EMBED_URL", "http://embed.local:8001/v1")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_EMBED_MODEL", "Qwen/Qwen3-VL-Embedding-8B")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_MULTIMODAL_EMBED", True)
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_API_KEY", "")

        router = ProviderRouter()
        mock_resp = MagicMock()
        mock_resp.is_success = True
        mock_resp.json.return_value = {"data": [{"embedding": [0.1] * 4096}]}

        with patch.object(router._client, "post", new=AsyncMock(return_value=mock_resp)) as mock_post:
            res = await router.embed_images([{"text": "diagram caption", "image_b64": "AAAA", "mime_type": "image/png"}])

        assert len(res["embeddings"][0]) == 4096
        sent = mock_post.call_args.kwargs["json"]["input"]
        assert len(sent) == 1
        assert sent[0]["content"][0] == {"type": "text", "text": "diagram caption"}
        assert sent[0]["content"][1] == {
            "type": "image_url",
            "image_url": {"url": "data:image/png;base64,AAAA"},
        }
        await router.aclose()

    @pytest.mark.asyncio
    async def test_embed_images_reports_batch_progress(self):
        router = ProviderRouter()
        progress = []
        batches = AsyncMock(side_effect=lambda batch: [[0.1] for _ in batch])
        with patch.object(router, "_embed_image_batch", new=batches):
            res = await router.embed_images(
                [{"text": f"img{i}", "image_b64": "A" * 100, "mime_type": "image/png"} for i in range(5)],
                max_batch_size=2,
                on_progress=lambda done, total: progress.append((done, total)),
            )

        assert progress == [(2, 5), (4, 5), (5, 5)]
        assert len(res["embeddings"]) == 5
        await router.aclose()

    @pytest.mark.asyncio
    async def test_self_hosted_fallback_to_gemini(self, monkeypatch):
        monkeypatch.setattr("app.provider_router.settings.LLM_PROVIDER", "self_hosted")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_BASE_URL", "http://gpu.local:8000/v1")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_CHAT_MODEL", "local-model")
        monkeypatch.setattr("app.provider_router.settings.SELF_HOSTED_FALLBACK", True)
        monkeypatch.setenv("GEMINI_API_KEYS", "gem-key-1")
        monkeypatch.setattr("app.provider_router.settings.GEMINI_MODEL", "gemini-flash")

        router = ProviderRouter()
        fallback_resp = MagicMock()
        fallback_resp.is_success = True
        fallback_resp.json.return_value = {"choices": [{"message": {"content": "Fallback ok"}}]}

        side_effects = [
            httpx.ConnectError("down"),
            httpx.ConnectError("down"),
            httpx.ConnectError("down"),
            fallback_resp,
        ]
        with patch.object(router._client, "post", new=AsyncMock(side_effect=side_effects)):
            out = await router.chat([{"role": "user", "content": "hi"}])

        assert out == "Fallback ok"
        await router.aclose()


class TestAuthAndEndpointHardening:
    def test_register_blocked_when_self_registration_disabled(self, monkeypatch):
        import server
        monkeypatch.setattr("app.routers.auth.settings.ALLOW_SELF_REGISTRATION", False)
        client = TestClient(server.app)
        resp = client.post("/auth/register", json={"email": "new@uni.edu", "password": "password123", "role": "admin"})
        assert resp.status_code == 403

    def test_register_ignores_requested_role(self, monkeypatch):
        import server
        monkeypatch.setattr("app.routers.auth.settings.ALLOW_SELF_REGISTRATION", True)
        client = TestClient(server.app)
        with patch("app.routers.auth.get_user_by_email", new=AsyncMock(return_value=None)), \
             patch("app.routers.auth._create_user", new=AsyncMock()):
            resp = client.post("/auth/register", json={"email": "new@uni.edu", "password": "password123", "role": "admin"})
        assert resp.status_code == 200
        assert resp.json()["role"] == "student"

    def test_tasks_and_pdfs_require_auth(self):
        import server
        client = TestClient(server.app)
        assert client.get("/tasks/some-id").status_code == 401
        assert client.delete("/tasks/some-id").status_code == 401
        assert client.get("/pdfs/CS101/file.pdf").status_code == 401

    def test_ws_requires_auth_first_frame(self):
        import server
        client = TestClient(server.app)
        with client.websocket_connect("/query/ws") as ws:
            ws.send_json({"type": "query", "data": {}})
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
        assert exc.value.code == 4001

    def test_middleware_rejects_unknown_user(self):
        import server
        token = create_access_token({"sub": "gone@uni.edu", "role": "admin"})
        client = TestClient(server.app)
        with patch("server.get_user_cached", new=AsyncMock(return_value=None)):
            resp = client.get("/tasks/some-id", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 401

    def test_admin_create_user_requires_admin_role(self, monkeypatch):
        import server
        monkeypatch.setattr("app.auth.settings.JWT_SECRET", "test-secret-for-unit-tests-only-32chars")
        student_token = create_access_token({"sub": "stud@uni.edu", "role": "student"})
        client = TestClient(server.app)
        user = {"email": "stud@uni.edu", "role": "student", "is_active": True}
        with patch("server.get_user_cached", new=AsyncMock(return_value=user)):
            resp = client.post(
                "/admin/users",
                headers={"Authorization": f"Bearer {student_token}"},
                json={"email": "other@uni.edu", "password": "password123", "role": "admin"},
            )
        assert resp.status_code == 403



class TestImageEmbeddingAlignment:
    """#115: a failed batch must not shift vectors onto other images."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("fail_batch", [0, 1, 2])
    async def test_failed_batch_keeps_positions(self, fail_batch):
        router = ProviderRouter()
        items = [{"text": f"img{i}", "image_b64": "A" * 100, "mime_type": "image/png"} for i in range(5)]
        calls = {"n": 0}

        async def batches(batch):
            n = calls["n"]
            calls["n"] += 1
            if n == fail_batch:
                raise RuntimeError("boom")
            return [[float(items.index(b))] for b in batch]

        with patch.object(router, "_embed_image_batch", new=AsyncMock(side_effect=batches)):
            res = await router.embed_images(items, max_batch_size=2)

        embs = res["embeddings"]
        assert len(embs) == 5
        failed = set(range(fail_batch * 2, min(fail_batch * 2 + 2, 5)))
        for i, e in enumerate(embs):
            assert (e is None) if i in failed else (e == [float(i)])
        assert res["skipped"] == len(failed)
        await router.aclose()

    @pytest.mark.asyncio
    async def test_short_batch_response_is_treated_as_failure(self):
        router = ProviderRouter()
        items = [{"text": f"img{i}", "image_b64": "A" * 100, "mime_type": "image/png"} for i in range(2)]
        with patch.object(router, "_embed_image_batch", new=AsyncMock(return_value=[[0.1]])):
            res = await router.embed_images(items, max_batch_size=2)
        assert res["embeddings"] == [None, None]
        assert res["skipped"] == 2
        await router.aclose()
