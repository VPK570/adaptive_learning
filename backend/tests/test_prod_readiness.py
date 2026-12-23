"""Unit tests for production readiness: self-hosted model routing, invite-only auth, and endpoint hardening."""

import asyncio
import itertools
import threading
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.auth import create_access_token
from app.config import Settings
from app.provider_router import ProviderRouter

HANDLER_DONE = "test.handler_done"


class _TrackHandlers:
    """ASGI wrapper that records in the scope when the app has finished with a connection.

    Leaving ``websocket_connect`` makes the TestClient send a disconnect and cancel the handler
    straight away, racing whatever cleanup the handler still had to do (#156). ``_ws`` closes the
    socket and waits on this signal first, so teardown never interrupts the server side.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        done = scope.setdefault(HANDLER_DONE, threading.Event())
        try:
            await self.app(scope, receive, send)
        finally:
            done.set()


def _client():
    import server
    return TestClient(_TrackHandlers(server.app))


@contextmanager
def _ws(client, token="t"):
    """Open /query/ws; on a clean exit, close it and wait until the server handler has returned."""
    with client.websocket_connect("/query/ws", subprotocols=["bearer", token]) as ws:
        yield ws
        ws.close()
        assert ws.scope[HANDLER_DONE].wait(10), "WebSocket handler still running after close"


async def _wait_for(event: threading.Event):
    """Block a fake coroutine until the test sets ``event``; stays cancellable meanwhile."""
    while not event.is_set():
        await asyncio.sleep(0.005)


class TestProductionConfig:
    def test_production_requires_strong_jwt_secret(self, monkeypatch):
        monkeypatch.setattr(Settings, "ENV", "production")
        monkeypatch.setattr(Settings, "JWT_SECRET", "short")
        with pytest.raises(RuntimeError, match="JWT_SECRET"):
            Settings()

    def test_production_drops_cors_wildcard(self, monkeypatch, caplog):
        monkeypatch.setattr(Settings, "ENV", "production")
        monkeypatch.setattr(Settings, "JWT_SECRET", "a" * 32)
        monkeypatch.setattr(Settings, "CORS_ORIGINS", "https://app.example.edu, *")
        with caplog.at_level("ERROR"):
            s = Settings()
        assert s.CORS_ORIGINS == "https://app.example.edu"
        assert "CORS_ORIGINS" in caplog.text

    def test_production_wildcard_only_falls_back_to_same_origin(self, monkeypatch):
        monkeypatch.setattr(Settings, "ENV", "production")
        monkeypatch.setattr(Settings, "JWT_SECRET", "a" * 32)
        monkeypatch.setattr(Settings, "CORS_ORIGINS", "*")
        assert Settings().CORS_ORIGINS == ""

    def test_development_allows_cors_wildcard(self, monkeypatch):
        monkeypatch.setattr(Settings, "ENV", "development")
        monkeypatch.setattr(Settings, "CORS_ORIGINS", "*")
        assert Settings().CORS_ORIGINS == "*"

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

    def test_ws_rejects_before_accept_without_token(self):
        import server
        client = TestClient(server.app)
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/query/ws"):
                pass
        assert exc.value.code == 1008

    def test_ws_rejects_before_accept_with_bad_token(self):
        import server
        client = TestClient(server.app)
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/query/ws", subprotocols=["bearer", "not-a-jwt"]):
                pass
        assert exc.value.code == 1008

    def test_ws_rejects_before_accept_for_inactive_user(self, monkeypatch):
        import server
        monkeypatch.setattr("app.auth.settings.JWT_SECRET", "test-secret-for-unit-tests-only-32chars")
        token = create_access_token({"sub": "stud@uni.edu", "role": "student"})
        user = {"email": "stud@uni.edu", "role": "student", "is_active": False}
        client = TestClient(server.app)
        with patch("app.auth.get_user_by_email", new=AsyncMock(return_value=user)), \
             pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/query/ws", subprotocols=["bearer", token]):
                pass
        assert exc.value.code == 1008

    def test_ws_accepts_valid_bearer_subprotocol(self, monkeypatch):
        monkeypatch.setattr("app.auth.settings.JWT_SECRET", "test-secret-for-unit-tests-only-32chars")
        token = create_access_token({"sub": "stud@uni.edu", "role": "student"})
        user = {"email": "stud@uni.edu", "role": "student", "is_active": True}
        with patch("app.auth.get_user_by_email", new=AsyncMock(return_value=user)):
            with _ws(_client(), token) as ws:
                assert ws.accepted_subprotocol == "bearer"  # never echo the token back
                assert ws.receive_json()["type"] == "auth_ok"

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

class TestQueryWebSocketLifecycle:
    """#118: cancelling/replacing a query must never kill the consumer loop; per-user limits.

    Deterministic by construction (#156): a "slow*" answer blocks on ``self.release`` until the
    test sets it, rather than sleeping, and ``_ws`` waits for the server handler to finish before
    the TestClient tears the connection down.
    """

    @pytest.fixture(autouse=True)
    def _fresh_limiter(self):
        from app import ws_limits
        ws_limits.reset()
        self.release = threading.Event()
        yield
        self.release.set()
        ws_limits.reset()

    def _engine(self):
        release = self.release

        class FakeEngine:
            async def query_stream(self, query, **kwargs):
                yield {"type": "content", "content": f"answer:{query}"}
                if query.startswith("fail"):
                    from app.query_engine import generation_failed_event
                    yield generation_failed_event()
                    return
                if query.startswith("slow"):
                    await _wait_for(release)
                yield {"type": "content", "content": "."}

        return FakeEngine()

    def _run(self, monkeypatch, script, two_sockets=False):
        import server

        user = {"email": "stud@uni.edu", "role": "student", "is_active": True}
        monkeypatch.setattr(server.app.state, "engine", self._engine(), raising=False)
        persisted = []
        self.stopped = []

        async def fake_persist(data, *a, **k):
            persisted.append(data["question"])
            return f"msg-{len(persisted)}"

        async def fake_persist_stopped(data, uid, partial, *a, **k):
            self.stopped.append((data["question"], partial))
            return f"stopped-{len(self.stopped)}"

        with patch("app.auth.decode_token", return_value={"sub": user["email"]}), \
             patch("app.auth.get_user_by_email", new=AsyncMock(return_value=user)), \
             patch("app.routers.query.ensure_course_access", new=AsyncMock()), \
             patch("app.chat_history.get_course_history", new=AsyncMock(return_value=[])), \
             patch("app.routers.query._persist_turn", new=fake_persist), \
             patch("app.routers.query._persist_stopped_turn", new=fake_persist_stopped):
            client = _client()
            if two_sockets:
                script(client)
                return persisted
            with _ws(client) as ws:
                assert ws.receive_json()["type"] == "auth_ok"
                script(ws)
        return persisted

    @staticmethod
    def _auth(ws):
        assert ws.receive_json()["type"] == "auth_ok"

    @staticmethod
    def _query(ws, q):
        ws.send_json({"type": "query", "data": {"question": q, "course_code": "CS101", "session_id": "s1"}})

    @staticmethod
    def _until_done(ws):
        seen = []
        while True:
            msg = ws.receive_json()
            seen.append(msg)
            if msg["type"] in ("done", "error"):
                return seen

    @staticmethod
    def _sync(ws):
        """Round-trip a ping: the server handles messages in order, so everything sent before it
        has been processed once the pong arrives."""
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

    def test_query_after_idle_replace_is_processed(self, monkeypatch):
        def script(ws):
            self._query(ws, "first")
            assert self._until_done(ws)[-1]["type"] == "done"
            ws.send_json({"type": "cancel"})  # cancel while idle
            self._query(ws, "second")  # previously cancelled the idle runner and was lost
            msgs = self._until_done(ws)
            assert msgs[-1]["type"] == "done"
            assert any("answer:second" in m.get("content", "") for m in msgs)
            ws.send_json({"type": "regenerate"})
            assert self._until_done(ws)[-1]["type"] == "done"

        assert self._run(monkeypatch, script) == ["first", "second", "second"]

    def test_generation_failure_is_a_retryable_error_not_an_answer(self, monkeypatch):
        def script(ws):
            self._query(ws, "fail-one")
            msgs = self._until_done(ws)
            err = msgs[-1]
            assert err["type"] == "error"
            assert err["code"] == "generation_failed" and err["retryable"] is True
            assert not any(m["type"] in ("done", "metadata") for m in msgs)
            self._query(ws, "fine")  # the socket and its query slot are free again
            assert self._until_done(ws)[-1]["type"] == "done"

        assert self._run(monkeypatch, script) == ["fine"]  # the failed turn is never persisted

    def test_cancel_then_query_does_not_persist_stale_answer(self, monkeypatch):
        def script(ws):
            self._query(ws, "slow-one")
            assert ws.receive_json()["content"] == "answer:slow-one"
            ws.send_json({"type": "cancel"})  # frees the running slot at once
            self._query(ws, "fast")
            msgs = self._until_done(ws)
            assert msgs[-1]["type"] == "done"
            assert not any("slow-one" in m.get("content", "") for m in msgs)
            self.release.set()  # even if the stale generation resumed, it must stay silent
            self._sync(ws)

        assert self._run(monkeypatch, script) == ["fast"]
        # Stop keeps the partial answer as a stopped turn (#165), never as a completed one.
        assert self.stopped == [("slow-one", "answer:slow-one")]

    def test_stop_saves_partial_answer_once(self, monkeypatch):
        def script(ws):
            self._query(ws, "slow-one")
            assert ws.receive_json()["content"] == "answer:slow-one"
            ws.send_json({"type": "cancel"})
            assert ws.receive_json() == {"type": "stopped", "message_id": "stopped-1"}
            ws.send_json({"type": "cancel"})  # a second Stop must not save another copy
            self.release.set()
            self._sync(ws)

        assert self._run(monkeypatch, script) == []
        assert self.stopped == [("slow-one", "answer:slow-one")]

    def test_disconnect_mid_answer_does_not_save_partial(self, monkeypatch):
        def script(ws):
            self._query(ws, "slow-one")
            assert ws.receive_json()["content"] == "answer:slow-one"
            # leaving the script closes the socket mid-answer: that is not a Stop

        assert self._run(monkeypatch, script) == []
        assert self.stopped == []

    def test_query_while_running_is_busy_and_socket_stays_open(self, monkeypatch):
        def script(ws):
            self._query(ws, "slow-one")
            assert ws.receive_json()["content"] == "answer:slow-one"
            self._query(ws, "second")
            busy = ws.receive_json()
            assert busy["type"] == "error" and busy["code"] == "busy"
            ws.send_json({"type": "regenerate"})  # regenerate counts as a query too
            assert ws.receive_json()["code"] == "busy"
            self.release.set()
            assert self._until_done(ws)[-1]["type"] == "done"  # the running answer is untouched
            self._query(ws, "third")  # slot released on finish
            assert self._until_done(ws)[-1]["type"] == "done"

        assert self._run(monkeypatch, script) == ["slow-one", "third"]

    def test_rate_limit_per_rolling_minute(self, monkeypatch):
        from app import ws_limits
        monkeypatch.setattr(ws_limits.settings, "WS_QUERIES_PER_MINUTE", 2)
        ws_limits.reset()

        def script(ws):
            for q in ("a", "b"):
                self._query(ws, q)
                assert self._until_done(ws)[-1]["type"] == "done"
            self._query(ws, "c")
            err = ws.receive_json()
            assert err["type"] == "error" and err["code"] == "rate_limited"
            assert 1 <= err["retry_after"] <= 60
            self._sync(ws)  # socket still open

        assert self._run(monkeypatch, script) == ["a", "b"]

    def test_new_connection_replaces_older_one(self, monkeypatch):
        from app import ws_limits

        def script(client):
            with _ws(client) as old:
                self._auth(old)
                self._query(old, "slow-old")
                assert old.receive_json()["content"] == "answer:slow-old"
                with _ws(client) as new:
                    self._auth(new)
                    with pytest.raises(WebSocketDisconnect) as exc:
                        while True:
                            old.receive_json()
                    assert exc.value.code == ws_limits.REPLACED_CLOSE_CODE
                    assert exc.value.reason == ws_limits.REPLACED_CLOSE_REASON
                    # The old socket's running query was released, so the new one is not "busy".
                    self._query(new, "fresh")
                    assert self._until_done(new)[-1]["type"] == "done"
            assert ws_limits.limiter.connection_count("stud@uni.edu") == 0
            assert ws_limits.limiter.running_count("stud@uni.edu") == 0

        assert self._run(monkeypatch, script, two_sockets=True) == ["fresh"]

    def test_case_variant_email_shares_one_account_limit(self, monkeypatch):
        """The per-account limits must key on the account, not on the email's spelling."""
        import server
        from app import ws_limits

        monkeypatch.setattr(server.app.state, "engine", self._engine(), raising=False)
        # cycle: the per-query auth re-check looks the user up too
        variants = itertools.cycle([{"email": "Stud@Uni.EDU", "role": "student", "is_active": True},
                                    {"email": "stud@uni.edu", "role": "student", "is_active": True}])

        async def lookup(_email):
            return next(variants)

        with patch("app.auth.decode_token", return_value={"sub": "x"}), \
             patch("app.auth.get_user_by_email", new=lookup), \
             patch("app.routers.query.ensure_course_access", new=AsyncMock()), \
             patch("app.chat_history.get_course_history", new=AsyncMock(return_value=[])), \
             patch("app.routers.query._persist_turn", new=AsyncMock(return_value=None)):
            client = _client()
            with _ws(client) as first:
                self._auth(first)
                self._query(first, "slow")
                assert first.receive_json()["content"] == "answer:slow"
                assert ws_limits.limiter.connection_count("stud@uni.edu") == 1
                with _ws(client) as second:
                    self._auth(second)
                    with pytest.raises(WebSocketDisconnect) as exc:
                        while True:
                            first.receive_json()
                    assert exc.value.code == ws_limits.REPLACED_CLOSE_CODE
                    assert ws_limits.limiter.connection_count("stud@uni.edu") == 1

    def test_open_socket_closes_once_the_account_is_disabled(self, monkeypatch):
        """Auth is re-checked per query: disabling the account (or a password change) must not
        leave an already-open socket able to ask more questions."""
        import server
        from app.cache import user_cache

        monkeypatch.setattr(server.app.state, "engine", self._engine(), raising=False)
        user = {"email": "stud@uni.edu", "role": "student", "is_active": True}
        user_cache.invalidate()
        with patch("app.auth.decode_token", return_value={"sub": user["email"]}), \
             patch("app.auth.get_user_by_email", new=AsyncMock(side_effect=lambda _e: dict(user))), \
             patch("app.routers.query.ensure_course_access", new=AsyncMock()), \
             patch("app.chat_history.get_course_history", new=AsyncMock(return_value=[])), \
             patch("app.routers.query._persist_turn", new=AsyncMock(return_value=None)):
            client = _client()
            with client.websocket_connect("/query/ws", subprotocols=["bearer", "t"]) as ws:
                self._auth(ws)
                self._query(ws, "first")
                assert self._until_done(ws)[-1]["type"] == "done"
                user["is_active"] = False
                user_cache.invalidate()
                self._query(ws, "second")
                with pytest.raises(WebSocketDisconnect) as exc:
                    while True:
                        ws.receive_json()
                assert exc.value.code == 1008
        user_cache.invalidate()

    def test_disconnect_mid_query_releases_slots(self, monkeypatch):
        from app import ws_limits

        def script(client):
            with _ws(client) as ws:
                self._auth(ws)
                self._query(ws, "slow-gone")
                assert ws.receive_json()["content"] == "answer:slow-gone"
            with _ws(client) as ws:
                self._auth(ws)
                self._query(ws, "after")
                assert self._until_done(ws)[-1]["type"] == "done"
            assert ws_limits.limiter.connection_count("stud@uni.edu") == 0
            assert ws_limits.limiter.running_count("stud@uni.edu") == 0

        assert self._run(monkeypatch, script, two_sockets=True) == ["after"]

    def test_cancel_during_persist_does_not_leave_partial_turn(self, monkeypatch):
        import server

        class FakeEngine:
            async def query_stream(self, query, **kwargs):
                yield {"type": "content", "content": "answer"}

        user = {"email": "stud@uni.edu", "role": "student", "is_active": True}
        monkeypatch.setattr(server.app.state, "engine", FakeEngine(), raising=False)
        started, finished = threading.Event(), threading.Event()
        writes = []

        async def slow_persist(data, *a, **k):
            writes.append("query_log")
            started.set()
            await _wait_for(self.release)  # the cancel lands here, between the turn's writes
            writes.append("chat_messages")
            finished.set()
            return "msg-1"

        with patch("app.auth.decode_token", return_value={"sub": user["email"]}), \
             patch("app.auth.get_user_by_email", new=AsyncMock(return_value=user)), \
             patch("app.routers.query.ensure_course_access", new=AsyncMock()), \
             patch("app.chat_history.get_course_history", new=AsyncMock(return_value=[])), \
             patch("app.routers.query._persist_turn", new=slow_persist):
            with _ws(_client()) as ws:
                assert ws.receive_json()["type"] == "auth_ok"
                self._query(ws, "q")
                assert ws.receive_json()["content"] == "answer"
                assert started.wait(10)
                ws.send_json({"type": "cancel"})
                self._sync(ws)  # the cancel has been handled while the write is mid-way
                self.release.set()
                assert finished.wait(10), "cancel aborted the turn mid-persist"
        assert writes == ["query_log", "chat_messages"]

class TestPdfCourseAccess:
    """#116: a PDF is served only to users with access to its course."""

    def _get(self, monkeypatch, tmp_path, access_exc=None):
        import server
        monkeypatch.setattr("app.auth.settings.JWT_SECRET", "test-secret-for-unit-tests-only-32chars")
        pdf = tmp_path / "CS101" / "doc.pdf"
        pdf.parent.mkdir(parents=True)
        pdf.write_bytes(b"%PDF-1.4")
        monkeypatch.setattr(server, "_pdfs_dir", tmp_path.resolve())
        token = create_access_token({"sub": "stud@uni.edu", "role": "student"})
        user = {"email": "stud@uni.edu", "role": "student", "is_active": True}
        access = AsyncMock(side_effect=access_exc)
        with patch("server.get_user_cached", new=AsyncMock(return_value=user)), \
             patch("server.ensure_course_access", new=access):
            resp = TestClient(server.app).get("/pdfs/CS101/doc.pdf", headers={"Authorization": f"Bearer {token}"})
        access.assert_awaited_once_with(user, "CS101")
        return resp

    def test_member_gets_pdf(self, monkeypatch, tmp_path):
        assert self._get(monkeypatch, tmp_path).status_code == 200

    def test_other_course_user_gets_403(self, monkeypatch, tmp_path):
        from fastapi import HTTPException
        resp = self._get(monkeypatch, tmp_path, HTTPException(403, "no"))
        assert resp.status_code == 403

def test_chat_feedback_does_not_touch_mastery(monkeypatch):
    """#110: answer feedback is logged as an event and never written to knowledge_state."""
    import server
    monkeypatch.setattr("app.auth.settings.JWT_SECRET", "test-secret-for-unit-tests-only-32chars")
    token = create_access_token({"sub": "stud@uni.edu", "role": "student"})
    user = {"email": "stud@uni.edu", "role": "student", "is_active": True}
    ks = MagicMock()
    monkeypatch.setattr(server.app.state, "knowledge_state", ks, raising=False)
    log = AsyncMock()
    with patch("server.get_user_cached", new=AsyncMock(return_value=user)), \
         patch("app.routers.query.ensure_course_access", new=AsyncMock()), \
         patch("app.routers.query.log_event", new=log):
        resp = TestClient(server.app).post(
            "/chat/feedback", headers={"Authorization": f"Bearer {token}"},
            json={"course_code": "CS101", "question": "what is x", "helpful": True},
        )
    assert resp.status_code == 200
    assert log.await_args.args[2] == "answer_feedback"
    assert not ks.method_calls


def test_limit_key_prefers_user_id_and_normalises_email():
    from app.routers.query import _limit_key
    assert _limit_key({"id": "U-1", "email": "A@B.c"}) == "u-1"
    assert _limit_key({"email": " Stud@Uni.EDU "}) == _limit_key({"email": "stud@uni.edu"}) == "stud@uni.edu"
