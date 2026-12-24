"""Which document and page a generated card or question came from (#189)."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.note_sources import attach_sources, find_quote, numbered, recheck_sources
from tests.conftest import auth_headers

CC = "SRC101"
NOTES = "[Page 3] A Zener diode keeps the voltage constant. [Page 4] Its “breakdown” voltage is sharp — and\nrepeatable."


# ── Finding a quote ──

@pytest.mark.parametrize("quote, found", [
    ("a zener  diode keeps", "A Zener diode keeps"),
    ('"breakdown" voltage is sharp - and repeatable', "“breakdown” voltage is sharp — and repeatable"),
    ("voltage constant. Its", "voltage constant. Its"),              # over the page break
    ("a Zener diode raises the voltage", None),                      # made up
    ("ode keeps the volt", None),                                    # not whole words
    ("diode", None), ("", None), (None, None), (7, None), ("x " * 300, None),
])
def test_find_quote(quote, found):
    got = find_quote(quote, NOTES)
    assert (got[0] if got else None) == found


def test_passages_are_numbered_by_position():
    assert numbered([{"text": "abc"}, {"text": ""}, {"text": "def"}], max_chars=2) == "[Passage 1]\nab\n\n[Passage 3]\nde"


# ── Against the database ──

async def _notes(db) -> dict[str, str]:
    await db.query("CREATE course CONTENT { course_code: $c, course_name: 'Diodes', description: '', icon: '' }", {"c": CC})
    ids = {}
    for name, kind in (("diodes.pdf", "material"), ("syllabus.pdf", "curriculum")):
        rows = await db.query("CREATE document CONTENT { course_code: $c, filename: $f, doc_type: $k, content_hash: $f }",
                              {"c": CC, "f": name, "k": kind})
        ids[name] = str(rows[0]["id"])
    await db.query("CREATE text_chunk CONTENT { course_code: $c, source_title: 'diodes.pdf', topic: 'Zener', page: 3, "
                   "text: $t, embedding: $e, content_type: 'text' }", {"c": CC, "t": NOTES, "e": [0.1] * 1536})
    return ids


CHUNKS = [
    {"text": NOTES, "page": 3, "source_title": "diodes.pdf"},
    {"text": "Diagram from diodes.pdf, Page 9", "page": 9, "source_title": "diodes.pdf", "has_image": True},
    {"text": "Module 1 Diodes 6 hours", "page": 1, "source_title": "syllabus.pdf", "source_type": "curriculum"},
    {"text": "From a file that was deleted", "page": 2, "source_title": "gone.pdf"},
]


@pytest.mark.asyncio
@pytest.mark.parametrize("named, quote, expected", [
    (1, "Zener diode keeps the voltage", ("diodes.pdf", 3, "Zener diode keeps the voltage")),
    ("[Passage 1]", "voltage is sharp", ("diodes.pdf", 4, "voltage is sharp")),   # the page the quote is on
    (1, "a made up sentence", ("diodes.pdf", 3, None)),
    (1, "Module 1 Diodes", ("diodes.pdf", 3, None)),                              # real, but from another passage
    (None, "voltage is sharp", ("diodes.pdf", 4, "voltage is sharp")),            # the quote names the passage
    (2, "Diagram from diodes.pdf", ("diodes.pdf", 9, None)),                      # our caption, not the notes
    (3, "Module 1 Diodes", ("syllabus.pdf", 1, "Module 1 Diodes")),
    (4, "that was deleted", None), (0, None, None), (9, "made up words", None), (True, None, None), ({}, [], None),
])
async def test_attach_sources(surreal_db, named, quote, expected):
    ids = await _notes(surreal_db)
    [item] = await attach_sources([{"question": "Q", "source": named, "quote": quote}], CHUNKS, CC)
    want = {"question": "Q"}
    if expected:
        doc, page, text = expected
        want["source"] = {"document_id": ids[doc], "document": doc, "page": page, **({"quote": text} if text else {})}
    assert item == want


@pytest.mark.asyncio
async def test_recheck_trusts_nothing_the_browser_sends(surreal_db):
    ids = await _notes(surreal_db)
    good = {"document_id": ids["diodes.pdf"], "document": "diodes.pdf", "page": 4, "quote": "voltage is sharp"}
    bad = [{**good, "quote": "forged words here"}, {**good, "page": 3}, {**good, "page": 50}, {**good, "page": "x"},
           {**good, "document_id": "document:other"}, {**good, "document": "other.pdf"}, "text", None]
    got = [c.get("source") for c in await recheck_sources([{"source": s} for s in [good, *bad]], CC)]
    bare = {k: v for k, v in good.items() if k != "quote"}
    assert got == [good, bare, {**bare, "page": 3}, *[None] * 6]


# ── Through the API ──

def _reply(**fields):
    return json.dumps([{"question": "What does it keep constant?", "source": 1, **fields}])


@pytest.fixture
def api(monkeypatch):
    from app.config import settings
    from server import app
    monkeypatch.setattr(settings, "BLOOM_VALIDATION_ENABLED", False)
    monkeypatch.setattr(app.state, "rag", SimpleNamespace(retrieve_many=AsyncMock(return_value=CHUNKS)), raising=False)
    monkeypatch.setattr(app.state, "knowledge_state", SimpleNamespace(update_state=AsyncMock()), raising=False)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _student(db, make_user):
    user = await make_user("src@test.com")
    await db.query("CREATE enrollment CONTENT { student_id: $e, course_code: $c, assigned_by: '' }",
                   {"e": user["email"], "c": CC})
    return auth_headers(user)


@pytest.mark.asyncio
async def test_quiz_source_is_hidden_until_answered(surreal_db, make_user, api):
    ids = await _notes(surreal_db)
    headers = await _student(surreal_db, make_user)
    source = {"document_id": ids["diodes.pdf"], "document": "diodes.pdf", "page": 3, "quote": "keeps the voltage constant"}
    reply = _reply(options=["Voltage", "Mass"], correct_index=0, quote="keeps the voltage constant")
    async with api as ac:
        with patch("app.routers.quiz.client.chat", new=AsyncMock(return_value=reply)) as chat:
            quiz = (await ac.post("/quiz", headers=headers, json={"course_code": CC, "topic": "Zener"})).json()
        assert "[Passage 1]" in chat.await_args.args[0][0]["content"]
        assert "source" not in quiz["questions"][0] and "keeps the voltage" not in json.dumps(quiz)
        qid = quiz["quiz_id"]
        opened = (await ac.get(f"/quiz/open/{qid}", headers=headers)).json()
        assert "source" not in opened["questions"][0]

        answer = await ac.post("/quiz/answer", headers=headers, json={"quiz_id": qid, "q_index": 0, "answer_index": 1})
        assert answer.json()["source"] == source
        assert (await ac.get(f"/quiz/open/{qid}", headers=headers)).json()["questions"][0]["source"] == source

        saved = (await ac.post("/quiz/save", headers=headers, json={
            "course_code": CC, "topic": "Zener", "quiz_id": qid, "questions": [{"user_answer_index": 1}]})).json()
        assert saved["questions"][0]["source"] == source
        retake = (await ac.post(f"/quiz/saved/{saved['id']}/retake", headers=headers)).json()
        assert "source" not in retake["questions"][0]
        again = await ac.post("/quiz/answer", headers=headers,
                              json={"quiz_id": retake["quiz_id"], "q_index": 0, "answer_index": 0})
        assert again.json()["source"] == source


@pytest.mark.asyncio
async def test_card_sources_are_saved_and_old_decks_still_open(surreal_db, make_user, api):
    ids = await _notes(surreal_db)
    headers = await _student(surreal_db, make_user)
    await surreal_db.query("CREATE flashcard_set CONTENT { user_id: 'src@test.com', course_code: $c, topic: 'Old', "
                           "cards: [{ question: 'q', answer: 'a', bloom_level: 1 }] }", {"c": CC})
    async with api as ac:
        with patch("app.routers.flashcards.client.chat",
                   new=AsyncMock(return_value=_reply(answer="Voltage", quote="never written down"))):
            cards = (await ac.post("/flashcards", headers=headers, json={"course_code": CC, "topic": "Zener"})).json()
        source = {"document_id": ids["diodes.pdf"], "document": "diodes.pdf", "page": 3}
        assert cards == [{"question": "What does it keep constant?", "answer": "Voltage", "bloom_level": 1, "source": source}]
        saved = await ac.post("/flashcards/save", headers=headers, json={"course_code": CC, "topic": "Zener", "cards": cards})
        assert saved.status_code == 200
        decks = {d["topic"]: d["cards"] for d in (await ac.get("/flashcards/saved", headers=headers, params={"course": CC})).json()}
    assert decks == {"Zener": cards, "Old": [{"question": "q", "answer": "a", "bloom_level": 1}]}


@pytest.mark.asyncio
async def test_quizzes_without_a_source_still_open(surreal_db, make_user, api):
    await _notes(surreal_db)
    headers = await _student(surreal_db, make_user)
    rows = await surreal_db.query(
        "CREATE quiz_draft CONTENT { user_id: 'src@test.com', course_code: $c, topic: 'Old', answers: [-1], latencies: [NONE], "
        "questions: [{ question: 'q', options: ['a', 'b'], correct_index: 0, bloom_level: 1 }], created_at: time::now() }", {"c": CC})
    async with api as ac:
        res = await ac.post("/quiz/answer", headers=headers,
                            json={"quiz_id": str(rows[0]["id"]), "q_index": 0, "answer_index": 0})
    assert res.status_code == 200 and res.json()["source"] is None
