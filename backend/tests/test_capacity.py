"""What keeps chat usable when the self-hosted GPU and the CPU embedding server are busy."""
import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from app import subject_gate as sg
from app.config import settings
from app.provider_router import KeyRing, ProviderRouter, router
from app.query_engine import build_tutor_system_prompt

MESSAGES = [{"role": "user", "content": "q"}]


@pytest.fixture
def sent(monkeypatch):
    """A self-hosted router whose request bodies are recorded."""
    monkeypatch.setattr("app.llm_calls.record_llm_call", AsyncMock(return_value="llm_call:x"))
    bodies: list[dict] = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "local" in str(request.url) and body["messages"][-1]["content"] == "fail":
            return httpx.Response(400, text="bad")
        if body.get("stream"):
            return httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"a"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    r = ProviderRouter()
    r._llm_provider, r._self_hosted_base, r._gemini_base = "self_hosted", "http://local", "http://cloud"
    r._self_hosted_chat_model = "local-vlm"
    r._self_hosted_keys, r._gemini_keys = KeyRing([]), KeyRing(["k"])
    r._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return r, bodies


@pytest.mark.asyncio
async def test_chat_goes_before_background_work(sent, monkeypatch):
    r, bodies = sent
    monkeypatch.setattr(settings, "LLM_PRIORITY_ENABLED", True)
    await r.chat_with_schema(MESSAGES, {"type": "object"}, purpose="planner")
    await r.chat(MESSAGES, purpose="gatekeeper")
    [_ async for _ in r.stream(MESSAGES, purpose="tutor")]
    await r.chat_with_schema(MESSAGES, {"type": "object"}, purpose="verifier")
    await r.chat_with_schema(MESSAGES, {"type": "object"}, purpose="paper")
    await r.chat(MESSAGES)
    assert [b["priority"] for b in bodies] == [0, 0, 1, 1, 2, 2]


@pytest.mark.asyncio
async def test_no_priority_unless_enabled(sent):
    r, bodies = sent
    await r.chat(MESSAGES, purpose="paper")
    assert "priority" not in bodies[0]  # vLLM rejects it without priority scheduling


@pytest.mark.asyncio
async def test_the_cloud_fallback_gets_no_priority(sent, monkeypatch):
    r, bodies = sent
    monkeypatch.setattr(settings, "LLM_PRIORITY_ENABLED", True)
    monkeypatch.setattr("app.provider_router.asyncio.sleep", AsyncMock())
    r._self_hosted_fallback = True
    fail = [{"role": "user", "content": "fail"}]
    await r.chat(fail, purpose="tutor")
    await r.chat_with_schema(fail, {"type": "object"}, purpose="planner")
    [_ async for _ in r.stream(fail, purpose="tutor")]
    cloud = [b for b in bodies if b["model"] != "local-vlm"]
    assert len(cloud) == 3 and not any("priority" in b for b in cloud)


def test_tutor_prompts_share_everything_but_the_student_part():
    a = build_tutor_system_prompt("DLD", "C1", policy_prompt="STRATEGY A")
    b = build_tutor_system_prompt("DLD", "C1", policy_prompt="STRATEGY B")
    assert a.endswith("STRATEGY A") and b.endswith("STRATEGY B")
    assert a.removesuffix("A") == b.removesuffix("B")


def test_answer_excerpt_covers_the_whole_answer():
    answer = "START" + "a" * 2000 + "MIDDLE" + "b" * 2000 + "END"
    excerpt = sg.answer_excerpt(answer, 600)
    assert len(excerpt) <= 600
    assert excerpt.startswith("START") and "MIDDLE" in excerpt and excerpt.endswith("END")
    assert sg.answer_excerpt("  short ", 600) == "short"
    assert len(sg.answer_excerpt(answer, 50)) <= 50


@pytest.mark.asyncio
async def test_answer_checks_leave_room_for_questions(monkeypatch):
    running = peak = 0

    async def embed(_text):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return [1.0, 0.0]

    monkeypatch.setattr(router, "embed_text", embed)
    profile = sg.SubjectProfile("C1", ["t"], [[1.0, 0.0]], "t")
    scores = await asyncio.gather(*(sg.assess_answer("answer", profile) for _ in range(8)))
    assert scores == [1.0] * 8 and peak == settings.OUTPUT_CHECK_CONCURRENCY


@pytest.mark.asyncio
async def test_profile_survives_a_restart_but_not_a_new_syllabus_or_model(monkeypatch):
    batch = AsyncMock(side_effect=lambda ts: [[1.0, 0.0] for _ in ts])
    monkeypatch.setattr(router, "embed_text_batch", batch)
    ctx = {"course_name": "Digital Logic", "topic_names": [f"Topic {i}" for i in range(39)]}

    async def load(**changes):
        sg.invalidate_profile()  # what a restart does to the in-memory copy
        batch.reset_mock()
        return await sg.get_profile("P1", {**ctx, **changes})

    first = await load()
    assert [len(c.args[0]) for c in batch.await_args_list] == [16, 16, 8]  # never one huge request
    assert (await load()).vectors == first.vectors and batch.await_count == 0
    await load(course_name="Analog")
    assert batch.await_count == 3
    monkeypatch.setattr(settings, "EMBEDDING_MODEL", "another/model")
    await load(course_name="Analog")
    assert batch.await_count == 3
    sg._profile_file("P1").write_text("not json")
    assert (await load()).vectors == first.vectors
    sg.invalidate_profile()
