"""Chat socket: bad frames, validation messages and dependency failures never hang or drop the client."""
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import ws_limits


class _Engine:
    def __init__(self):
        self.questions = []

    async def query_stream(self, query, **_k):
        self.questions.append(query)
        yield {"type": "content", "content": "answer"}


@pytest.fixture
def chat(monkeypatch):
    import server
    ws_limits.reset()
    engine = _Engine()
    monkeypatch.setattr(server.app.state, "engine", engine, raising=False)
    user = {"email": "frames@uni.edu", "role": "student", "is_active": True}

    @contextmanager
    def connect(access=None, still_authorized=None):
        with patch("app.auth.decode_token", return_value={"sub": user["email"]}), \
             patch("app.auth.get_user_by_email", new=AsyncMock(return_value=user)), \
             patch("app.routers.query._ws_still_authorized", new=still_authorized or AsyncMock(return_value=True)), \
             patch("app.routers.query.ensure_course_access", new=access or AsyncMock()), \
             patch("app.chat_history.get_course_history", new=AsyncMock(return_value=[])), \
             patch("app.routers.query._persist_turn", new=AsyncMock(return_value="m1")), \
             TestClient(server.app).websocket_connect("/query/ws", subprotocols=["bearer", "t"]) as ws:
            assert ws.receive_json()["type"] == "auth_ok"
            yield ws

    connect.engine = engine
    yield connect
    ws_limits.reset()


def _query(ws, q, **extra):
    ws.send_json({"type": "query", "data": {"question": q, "course_code": "CS101", "session_id": "s1", **extra}})


def _last(ws):
    while True:
        msg = ws.receive_json()
        if msg["type"] in ("done", "error"):
            return msg


def test_malformed_frames_get_an_error_and_the_socket_survives(chat):
    with chat() as ws:
        for frame in ("not json", "[1, 2]", '"text"', "null"):
            ws.send_text(frame)
            assert ws.receive_json()["type"] == "error"
        ws.send_bytes(b"\xff\xfe")
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "query", "data": ["x"]})
        assert ws.receive_json()["type"] == "error"
        _query(ws, "fine")
        assert _last(ws)["type"] == "done"


def test_validation_errors_are_readable_and_reveal_nothing(chat):
    with chat() as ws:
        _query(ws, "x" * 1001)
        msg = ws.receive_json()["content"]
        assert "too long" in msg and "1000" in msg
        for bad in ({"top_k": 999}, {"image_ids": 5}):
            _query(ws, "secret question", **bad)
            msg = ws.receive_json()["content"]
            assert "pydantic" not in msg and "QueryRequest" not in msg and "secret question" not in msg


def test_blank_and_invisible_questions_are_refused(chat):
    with chat() as ws:
        for q in ("", "   ", "\u200b\u200d", "<system>"):
            _query(ws, q)
            assert "required" in ws.receive_json()["content"]
    assert chat.engine.questions == []


def test_question_cut_inside_an_emoji_is_answered(chat):
    with chat() as ws:
        ws.send_text('{"type": "query", "data": {"question": "what is a latch \\ud83d", "course_code": "CS101"}}')
        assert _last(ws)["type"] == "done"
    [q] = chat.engine.questions
    assert q.startswith("what is a latch") and q.encode("utf-8")


def test_database_failure_during_a_check_is_a_retryable_error(chat):
    access = AsyncMock(side_effect=[ConnectionError("surreal://secret-host refused"), None])
    with chat(access) as ws:
        _query(ws, "first")
        msg = ws.receive_json()
        assert msg["type"] == "error" and msg["retryable"] is True and "secret-host" not in msg["content"]
        _query(ws, "second")
        assert _last(ws)["type"] == "done"
    assert chat.engine.questions == ["second"]


def test_failing_auth_recheck_does_not_let_the_query_through(chat):
    with chat(still_authorized=AsyncMock(side_effect=ConnectionError("db"))) as ws:
        _query(ws, "q")
        assert ws.receive_json()["type"] == "error"
    assert chat.engine.questions == []


def test_regenerate_rechecks_access_and_answers_without_a_question(chat):
    access = AsyncMock(side_effect=[None, HTTPException(403, "You are not enrolled in this course")])
    with chat(access) as ws:
        ws.send_json({"type": "regenerate"})
        assert ws.receive_json()["type"] == "error"
        _query(ws, "q")
        assert _last(ws)["type"] == "done"
        ws.send_json({"type": "regenerate"})
        assert "not enrolled" in ws.receive_json()["content"]
    assert chat.engine.questions == ["q"]


def test_a_highlighted_passage_reaches_the_engine_and_is_checked(chat):
    seen = []
    engine_stream = chat.engine.query_stream

    async def query_stream(query, **kw):
        seen.append(kw.get("passage"))
        async for chunk in engine_stream(query, **kw):
            yield chunk

    chat.engine.query_stream = query_stream
    passage = {"text": "A diode conducts one way.", "document": "Notes 1.pdf", "page": 3}
    with chat() as ws:
        for bad in ({**passage, "text": "x" * 1001}, {**passage, "text": "\u200b"}, {**passage, "page": 0}, "text"):
            _query(ws, "Explain this", passage=bad)
            assert _last(ws)["type"] == "error"
        _query(ws, "Explain this", passage=passage)
        assert _last(ws)["type"] == "done"
        _query(ws, "And without one")
        assert _last(ws)["type"] == "done"
    assert seen == [passage, None]
