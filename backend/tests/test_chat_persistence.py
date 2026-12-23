"""#165: a reloaded chat shows the same citations, banner and Stopped label as the live one."""
import pytest

from app.chat_history import add_message, answer_meta, get_course_history
from app.db import get_db

COURSE, SID, UID = "CS165", "sess-165", "student@test.com"

SOURCES = [{"source_title": "Op-amp Notes", "page": "3", "content_type": "text", "has_image": False,
            "file_url": "/documents/opamp.pdf"}]


@pytest.mark.asyncio
async def test_completed_answer_keeps_sources_and_verification(surreal_db):
    from app.routers.query import _persist_turn

    meta = {"topic": "Op-amps", "verified": False, "verification_reason": "Not grounded in the notes.",
            "cited_sources": SOURCES, "guard": {"redacted": True}}
    answer_id = await _persist_turn({"course_code": COURSE, "session_id": SID, "question": "What is gain?"},
                                    UID, "Gain is Vout/Vin [Source: Op-amp Notes, Page 3]", meta, [],
                                    add_message, get_db)
    history = await get_course_history(COURSE, SID, user_id=UID)
    question, answer = history
    assert answer["id"] == answer_id and answer["role"] == "assistant"
    assert answer["sources"] == SOURCES
    assert answer["verified"] is False and answer["verification_reason"] == "Not grounded in the notes."
    assert answer["redacted"] is True and answer["stopped"] is False
    assert question["role"] == "user" and question["sources"] == [] and question["verified"] is None


@pytest.mark.asyncio
async def test_verified_answer_round_trips(surreal_db):
    await add_message(COURSE, SID, "assistant", "ok", user_id=UID,
                      meta=answer_meta({"verified": True, "cited_sources": SOURCES}))
    (answer,) = await get_course_history(COURSE, SID, user_id=UID)
    assert answer["verified"] is True and answer["verification_reason"] is None
    assert answer["sources"] == SOURCES and answer["redacted"] is False


@pytest.mark.asyncio
async def test_stopped_answer_is_saved_with_flag_and_no_query_log(surreal_db):
    from app.routers.query import _persist_stopped_turn

    answer_id = await _persist_stopped_turn({"course_code": COURSE, "session_id": SID, "question": "Explain gain"},
                                            UID, "Gain is the ratio of", {}, [], add_message)
    question, answer = await get_course_history(COURSE, SID, user_id=UID)
    assert '"Explain gain"' in question["content"]
    assert answer["id"] == answer_id and answer["content"] == "Gain is the ratio of"
    assert answer["stopped"] is True and answer["sources"] == [] and answer["verified"] is None
    db = await get_db()
    assert await db.query("SELECT * FROM query_log WHERE course_code = $c", {"c": COURSE}) == []
    assert await db.query("SELECT * FROM learning_event WHERE course_code = $c", {"c": COURSE}) == []


@pytest.mark.asyncio
async def test_old_messages_without_metadata_still_load(surreal_db):
    await add_message(COURSE, SID, "assistant", "legacy answer", user_id=UID)
    (answer,) = await get_course_history(COURSE, SID, user_id=UID)
    assert answer["sources"] == [] and answer["verified"] is None and answer["stopped"] is False


@pytest.mark.asyncio
async def test_redacted_answer_never_restores_as_verified(surreal_db):
    # Grounding ran on the full answer before redaction, so its "verified" is stale for the stored text.
    meta = {"verified": True, "cited_sources": SOURCES, "guard": {"redacted": True}}
    assert "verified" not in answer_meta(meta)
    await add_message(COURSE, SID, "assistant", "Try the first step yourself.", user_id=UID, meta=answer_meta(meta))
    # A row written before this check (or by hand) with a stale label is also corrected on load.
    await add_message(COURSE, SID, "assistant", "older", user_id=UID,
                      meta={"verified": True, "redacted": True})
    for answer in await get_course_history(COURSE, SID, user_id=UID):
        assert answer["redacted"] is True and answer["verified"] is None


@pytest.mark.asyncio
async def test_stopped_answer_restores_stopped_and_not_verified(surreal_db):
    from app.routers.query import _persist_stopped_turn

    # Stop pressed after the final metadata arrived: the partial text was never what got verified.
    meta = {"topic": "Op-amps", "verified": True, "cited_sources": SOURCES}
    await _persist_stopped_turn({"course_code": COURSE, "session_id": SID, "question": "Explain gain"},
                                UID, "Gain is", meta, [], add_message)
    await add_message(COURSE, SID, "assistant", "stale", user_id=UID, meta={"verified": True, "stopped": True})
    answers = [m for m in await get_course_history(COURSE, SID, user_id=UID) if m["role"] == "assistant"]
    assert len(answers) == 2
    for answer in answers:
        assert answer["stopped"] is True and answer["verified"] is None and answer["verification_reason"] is None


@pytest.mark.asyncio
async def test_verified_answer_without_flags_restores_verified(surreal_db):
    await add_message(COURSE, SID, "assistant", "Gain is Vout/Vin", user_id=UID,
                      meta=answer_meta({"verified": True, "verification_reason": "", "guard": {"redacted": False}}))
    (answer,) = await get_course_history(COURSE, SID, user_id=UID)
    assert answer["verified"] is True and answer["redacted"] is False and answer["stopped"] is False
