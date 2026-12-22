"""End-to-end chat pipeline with a mocked LLM: scope gate, policy, guardrails, failures."""
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio

from app.config import settings
from app.query_engine import GENERIC_FAILURE, QueryEngine


def _schema_router(plan: dict, verdict: dict | None = None):
    """chat_with_schema mock: planner vs verifier told apart by the schema they ask for."""
    async def _call(messages, response_schema, **kwargs):
        if "search_queries" in response_schema["properties"]:
            return plan
        return verdict or {"grounded": True, "reason": None, "full_solution": False}
    return _call


def _stream_of(text: str, fail: bool = False):
    async def _gen(*args, **kwargs):
        for i in range(0, len(text), 8):
            yield {"type": "content", "content": text[i:i + 8]}
        if fail:
            raise ValueError("upstream 500: secret provider detail")
    return _gen


async def _collect(engine: QueryEngine, query: str, **kw):
    out = []
    async for c in engine.query_stream(query=query, course_code="PIPE101", student_id="s@test.com", **kw):
        out.append(c)
    return out


@pytest_asyncio.fixture
async def course(surreal_db):
    await surreal_db.query("CREATE course CONTENT { course_code: 'PIPE101', course_name: 'Digital Logic', description: 'gates', icon: 'x' }")
    from app.cache import course_context_cache
    course_context_cache.invalidate()
    yield


PLAN = {"relevant": True, "refusal": None, "intent": "concept", "topic": "general", "bloom_level": 2,
        "search_queries": ["what is a k-map"]}


@pytest.mark.asyncio
async def test_off_topic_is_refused_without_generation(course, monkeypatch):
    monkeypatch.setattr(settings, "GATEKEEPER_ENABLED", True)
    from app.scope import refusal_text
    plan = {**PLAN, "relevant": False, "intent": "off_topic"}
    stream = AsyncMock()
    # Constant stub embeddings put every question in L2's pass zone, so the planner's
    # disagreement sends it to the gatekeeper, which refuses.
    with patch("app.provider_router.router.chat_with_schema", new=_schema_router(plan)), \
         patch("app.provider_router.router.chat", new=AsyncMock(return_value='{"label": "off_subject"}')), \
         patch("app.provider_router.router.stream", new=stream):
        out = await _collect(QueryEngine(), "who won the cricket match")
    stream.assert_not_called()
    assert out[0] == {"type": "content", "content": refusal_text("Digital Logic", [])}
    assert out[-1]["out_of_scope"] is True and out[-1]["scope_layer"] == "L3_gatekeeper"


@pytest.mark.asyncio
async def test_answer_seeking_is_buffered_and_redacted(course):
    leaky = "Step 1: table.\nStep 2: group.\nStep 3: read.\nStep 4: combine.\nThe final answer is F = AB + C"
    plan = {**PLAN, "intent": "answer_seeking"}
    with patch("app.provider_router.router.chat_with_schema", new=_schema_router(plan)), \
         patch("app.provider_router.router.stream", new=_stream_of(leaky)):
        out = await _collect(QueryEngine(), "just give me the final answer for question 3")
    contents = [c for c in out if c["type"] == "content"]
    assert len(contents) == 1, "buffered answers are sent once, after the guard"
    assert "AB + C" not in contents[0]["content"]
    meta = out[-1]
    assert meta["strategy"] == "integrity_scaffold" and meta["guard"]["redacted"] is True
    assert "AB + C" not in meta["final_text"]


@pytest.mark.asyncio
async def test_concept_streams_and_flags_no_material(course):
    with patch("app.provider_router.router.chat_with_schema", new=_schema_router(PLAN)), \
         patch("app.provider_router.router.stream", new=_stream_of("A K-map is a grid for simplifying logic.")):
        out = await _collect(QueryEngine(), "what is a k-map")
    assert out[0]["type"] == "thinking" and "explain then check" in out[0]["content"]
    assert sum(1 for c in out if c["type"] == "content") > 1, "concept answers stream"
    meta = out[-1]
    assert meta["verified"] is False and "general knowledge" in meta["verification_reason"]
    assert meta["trace"]["policy"]["strategy"] == "explain_then_check"


@pytest.mark.asyncio
async def test_exam_refusal_skips_llm_generation(course):
    plan = {**PLAN, "intent": "exam_help"}
    stream = AsyncMock()
    with patch("app.provider_router.router.chat_with_schema", new=_schema_router(plan)), \
         patch("app.provider_router.router.stream", new=stream):
        out = await _collect(QueryEngine(), "i am in the exam right now what is a mux")
    stream.assert_not_called()
    assert "exam" in "".join(c.get("content", "") for c in out if c["type"] == "content").lower()


@pytest.mark.asyncio
async def test_llm_failure_hides_provider_error(course):
    with patch("app.provider_router.router.chat_with_schema", new=_schema_router(PLAN)), \
         patch("app.provider_router.router.stream", new=_stream_of("", fail=True)):
        out = await _collect(QueryEngine(), "what is a k-map")
    assert out[-1] == {"type": "error", "code": "generation_failed", "retryable": True, "content": GENERIC_FAILURE}
    assert not any(c["type"] == "metadata" for c in out)  # not an answer: nothing to save
    assert "secret" not in str(out)


@pytest.mark.asyncio
async def test_policy_uses_quiz_mastery(course):
    from app.knowledge_state import KnowledgeStateManager
    ks = KnowledgeStateManager()
    for _ in range(4):
        await ks.update_state("s@test.com", "PIPE101", "Karnaugh Maps", 2, True)
    from app.cache import course_context_cache
    course_context_cache.invalidate()
    plan = {**PLAN, "topic": "Karnaugh Maps"}
    with patch("app.courses._build_course_context", new=AsyncMock(return_value={
            "course_name": "Digital Logic", "documents": [], "topic_names": ["Karnaugh Maps"],
            "topic_prerequisites": {}})), \
         patch("app.provider_router.router.chat_with_schema", new=_schema_router(plan)), \
         patch("app.provider_router.router.stream", new=_stream_of("Good question.")):
        out = await _collect(QueryEngine(ks), "how do k-maps handle don't cares")
    policy = out[-1]["trace"]["policy"]
    assert policy["evidence"] == 4 and policy["strategy"] in ("socratic", "challenge")


@pytest.mark.asyncio
async def test_db_reconnects_after_socket_dies(surreal_db):
    from app.db import SurrealDBManager
    pool = SurrealDBManager._instance
    dead = [c for c in pool._idle if getattr(c, "recv_task", None) is not None]
    assert dead
    for conn in dead:  # simulate SurrealDB restart killing every websocket reader
        conn.recv_task.cancel()
        try:
            await conn.recv_task
        except BaseException:
            pass
    rows = await surreal_db.query("RETURN 1")
    assert rows == 1
    assert not any(c in pool._idle for c in dead), "dead connections must be discarded, not reused"


def test_rate_limit_key_is_per_user():
    from types import SimpleNamespace

    from server import _rate_limit_key
    req = SimpleNamespace(state=SimpleNamespace(user={"email": "a@x.com"}), client=SimpleNamespace(host="1.2.3.4"),
                          headers={})
    assert _rate_limit_key(req) == "u:a@x.com"
