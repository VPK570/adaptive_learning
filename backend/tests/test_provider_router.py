"""Provider layer: key rotation, streaming failover, malformed responses, embeddings alignment."""
import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app import provider_router as pr
from app.provider_router import KeyRing, ProviderRouter, ProviderTransientError


def _sse(*deltas, done=True) -> bytes:
    lines = [f"data: {json.dumps(d if 'choices' in d or 'error' in d else {'choices': [{'delta': d}]})}\n\n" for d in deltas]
    return ("".join(lines) + ("data: [DONE]\n\n" if done else "")).encode()


def _key(request: httpx.Request) -> str:
    return request.headers["authorization"].removeprefix("Bearer ")


@pytest.fixture
def sleeps(monkeypatch):
    calls = []

    async def no_sleep(s):
        calls.append(s)

    monkeypatch.setattr("app.provider_router.asyncio.sleep", no_sleep)
    return calls


@pytest.fixture
def make_router(monkeypatch, sleeps):
    monkeypatch.setattr("app.llm_calls.record_llm_call", AsyncMock(return_value="llm_call:x"))

    def _make(handler, keys=("k1", "k2")) -> ProviderRouter:
        r = ProviderRouter()
        r._llm_provider, r._embedding_provider = "gemini", "openrouter"
        r._gemini_base = r._or_base = "http://p"
        r._gemini_keys, r._or_keys = KeyRing(list(keys)), KeyRing(list(keys))
        r._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return r

    return _make


async def _text(r: ProviderRouter) -> str:
    return "".join([c["content"] async for c in r.stream([{"role": "user", "content": "q"}]) if c["type"] == "content"])


@pytest.mark.asyncio
async def test_stream_rotates_to_the_next_key_on_429(make_router, sleeps):
    seen = []

    def handler(request):
        seen.append(_key(request))
        return httpx.Response(429) if _key(request) == "k1" else httpx.Response(200, content=_sse({"content": "hi"}))

    assert await _text(make_router(handler)) == "hi"
    assert seen == ["k1", "k2"]
    assert sleeps == []  # another key was ready: no waiting


@pytest.mark.asyncio
@pytest.mark.parametrize("status,body", [(401, "bad key"), (403, "revoked"), (400, "API key not valid. API_KEY_INVALID")])
async def test_rejected_key_is_skipped_not_fatal(make_router, status, body):
    seen = []

    def handler(request):
        seen.append(_key(request))
        if _key(request) == "k1":
            return httpx.Response(status, text=body)
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"embedding": [1.0], "index": 0}]})
        return httpx.Response(200, content=_sse({"content": "ok"}))

    r = make_router(handler)
    assert await _text(r) == "ok"
    assert await _text(r) == "ok"
    assert seen == ["k1", "k2", "k2"]  # the bad key stays out of rotation
    assert await r.embed_text("q") == [1.0]


@pytest.mark.asyncio
async def test_bad_request_is_not_retried(make_router):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, text="context too long")

    with pytest.raises(ValueError):
        await _text(make_router(handler))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_stream_retries_5xx_and_dropped_connection_before_first_byte(make_router):
    n = 0

    def handler(request):
        nonlocal n
        n += 1
        if n == 1:
            return httpx.Response(503)
        if n == 2:
            raise httpx.RemoteProtocolError("server disconnected", request=request)
        return httpx.Response(200, content=_sse({"content": "fine"}))

    assert await _text(make_router(handler)) == "fine"


@pytest.mark.asyncio
async def test_dropped_connection_is_retried_and_transient(make_router):
    def handler(request):
        raise httpx.ReadError("reset", request=request)

    r = make_router(handler)
    with pytest.raises(ProviderTransientError):
        await r.embed_text("q")


@pytest.mark.asyncio
async def test_error_inside_the_stream_is_a_failure_not_a_short_answer(make_router):
    body = _sse({"content": "The first half"}, {"error": {"message": "overloaded"}})
    with pytest.raises(ProviderTransientError):
        await _text(make_router(lambda _r: httpx.Response(200, content=body)))


@pytest.mark.asyncio
async def test_null_fields_in_stream_and_empty_choices(make_router):
    body = _sse({"choices": []}, {"choices": [{"delta": None}]}, {"content": "a", "extra_content": None}, done=False)
    assert await _text(make_router(lambda _r: httpx.Response(200, content=body))) == "a"
    r = make_router(lambda _r: httpx.Response(200, json={"choices": []}))
    assert await r.chat([{"role": "user", "content": "q"}]) == ""


@pytest.mark.asyncio
async def test_reasoning_split_over_deltas_is_never_shown(make_router):
    body = _sse({"content": "<thi"}, {"content": "nk>the answer is 42"}, {"content": " so hint</th"},
                {"content": "ink>What is x"}, {"content": " if x <"}, {"content": " 5?"})
    assert await _text(make_router(lambda _r: httpx.Response(200, content=body))) == "What is x if x < 5?"


@pytest.mark.asyncio
async def test_self_hosted_stream_falls_back_to_gemini(make_router):
    def handler(request):
        if request.url.host == "gpu":
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, content=_sse({"content": "from gemini"}))

    r = make_router(handler)
    r._llm_provider, r._self_hosted_base, r._self_hosted_fallback = "self_hosted", "http://gpu", True
    assert await _text(r) == "from gemini"
    r._self_hosted_fallback = False
    with pytest.raises(ProviderTransientError):
        await _text(r)


@pytest.mark.asyncio
async def test_embedding_fallback_only_to_the_same_model(make_router):
    """Another model's vectors are meaningless in this index."""
    def handler(request):
        if request.url.host == "gpu":
            return httpx.Response(400, text="down")
        return httpx.Response(200, json={"data": [{"embedding": [0.5]}]})

    r = make_router(handler)
    r._embedding_provider, r._self_hosted_embed_base, r._self_hosted_fallback = "self_hosted", "http://gpu", True
    r._embedding_model = "openai/text-embedding-3-small"
    r._self_hosted_embed_model = "qwen3-vl-embedding"
    with pytest.raises(ValueError):
        await r.embed_text("q")
    r._self_hosted_embed_model = "text-embedding-3-small"
    assert await r.embed_text("q") == [0.5]


@pytest.mark.asyncio
async def test_batch_embeddings_keep_input_order_and_count(make_router, monkeypatch):
    monkeypatch.setattr(pr, "EMBED_BATCH_SIZE", 2)
    sizes = []

    def handler(request):
        inputs = json.loads(request.content)["input"]
        sizes.append(len(inputs))
        rows = [{"index": i, "embedding": [float(t)]} for i, t in enumerate(inputs)]
        return httpx.Response(200, json={"data": rows[::-1]})

    r = make_router(handler)
    assert await r.embed_text_batch(["1", "2", "3"]) == [[1.0], [2.0], [3.0]]
    assert sizes == [2, 1]
    assert await r.embed_text_batch([]) == []
    short = make_router(lambda _r: httpx.Response(200, json={"data": [{"embedding": [1.0]}]}))
    with pytest.raises(ValueError):
        await short.embed_text_batch(["1", "2"])


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["[1, 2]", "no json at all", '{"a": 1} {"b": 2}'])
async def test_chat_with_schema_rejects_non_objects(make_router, content):
    r = make_router(lambda _r: httpx.Response(200, json={"choices": [{"message": {"content": content}}]}))
    with pytest.raises(ValueError):
        await r.chat_with_schema([{"role": "user", "content": "q"}], {"type": "object"})


def test_simultaneous_429s_back_off_once():
    ring = KeyRing(["a", "b"])
    for _ in range(5):
        ring.report_429("a")
    assert ring._backoffs["a"] == 20.0
    assert ring.has_ready_key()


def test_log_label_does_not_reveal_the_key():
    assert KeyRing(["secret-key-value"]).label("secret-key-value") == "#1/1"


@pytest.mark.asyncio
async def test_timed_out_call_is_logged_as_cancelled():
    r = ProviderRouter()
    record = AsyncMock(return_value=None)

    async def hang(*_a, **_k):
        await asyncio.sleep(30)

    with patch("app.llm_calls.record_llm_call", new=record), patch.object(r, "_api_post", new=hang):
        for call in (r.chat([{"role": "user", "content": "q"}]),
                     r.chat_with_schema([{"role": "user", "content": "q"}], {"type": "object"})):
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(call, 0.01)
        await asyncio.sleep(0)
    assert [c.kwargs["error"] for c in record.call_args_list] == ["cancelled", "cancelled"]
