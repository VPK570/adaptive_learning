import pytest

from app.chat_history import add_message, get_course_history
from app.routers.chat import delete_exchange


@pytest.mark.asyncio
async def test_delete_exchange_removes_last_question_and_answer(surreal_db):
    code, sid, uid = "CS101", "sess-regen", "student@test.com"
    await add_message(code, sid, "user", "first q", user_id=uid)
    await add_message(code, sid, "assistant", "first a", user_id=uid)
    await add_message(code, sid, "user", "second q", user_id=uid)
    answer_id = await add_message(code, sid, "assistant", "second a", user_id=uid)

    assert await delete_exchange(answer_id, uid) is True

    history = await get_course_history(code, sid, user_id=uid)
    assert [m["content"] for m in history] == ["first q", "first a"]


@pytest.mark.asyncio
async def test_delete_exchange_rejects_other_users_and_user_messages(surreal_db):
    code, sid, uid = "CS101", "sess-regen-2", "student@test.com"
    question_id = await add_message(code, sid, "user", "q", user_id=uid)
    answer_id = await add_message(code, sid, "assistant", "a", user_id=uid)

    assert await delete_exchange(answer_id, "someone@else.com") is False
    assert await delete_exchange(question_id, uid) is False
    assert len(await get_course_history(code, sid, user_id=uid)) == 2


@pytest.mark.asyncio
async def test_delete_exchange_bad_ids_are_not_found(surreal_db):
    for bad in ["", "chat_message:", "chat_message:a-b", "x'; DELETE chat_message; --", "a" * 200]:
        assert await delete_exchange(bad, "student@test.com") is False


@pytest.mark.asyncio
async def test_delete_exchange_keeps_older_question_when_own_question_missing(surreal_db):
    from app.db import get_db

    code, sid, uid = "CS101", "sess-regen-3", "student@test.com"
    await add_message(code, sid, "user", "first q", user_id=uid)
    await add_message(code, sid, "assistant", "first a", user_id=uid)
    q2 = await add_message(code, sid, "user", "second q", user_id=uid)
    answer_id = await add_message(code, sid, "assistant", "second a", user_id=uid)
    db = await get_db()
    await db.query("DELETE type::record('chat_message', $id)", {"id": q2.split(":", 1)[1]})

    assert await delete_exchange(answer_id, uid) is True
    history = await get_course_history(code, sid, user_id=uid)
    assert [m["content"] for m in history] == ["first q", "first a"]
