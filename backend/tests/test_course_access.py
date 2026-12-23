import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.auth import _create_user, hash_password
from app.courses import (
    create_course,
    ensure_course_access,
    get_visible_courses,
    set_enrollments,
)


@pytest.mark.asyncio
async def test_course_visibility_and_enrollment(surreal_db):
    await _create_user("t1@test.com", hash_password("password123"), "faculty", name="T1")
    await _create_user("t2@test.com", hash_password("password123"), "faculty", name="T2")
    await _create_user("s1@test.com", hash_password("password123"), "student", name="S1")
    await _create_user("a@test.com", hash_password("password123"), "admin", name="A")

    course_one = await create_course("C101", "Course One", "d", owner_email="t1@test.com")
    await create_course("C102", "Course Two", "d", owner_email="t2@test.com")
    await create_course("C103", "Legacy Course", "d")

    t1 = {"email": "t1@test.com", "role": "faculty"}
    t2 = {"email": "t2@test.com", "role": "faculty"}
    student = {"email": "s1@test.com", "role": "student"}
    admin = {"email": "a@test.com", "role": "admin"}

    assert course_one["owner_email"] == "t1@test.com"
    assert [c["course_code"] for c in await get_visible_courses(t1)] == ["C101"]
    assert [c["course_code"] for c in await get_visible_courses(t2)] == ["C102"]
    assert len(await get_visible_courses(admin)) == 3
    assert await get_visible_courses(student) == []

    with pytest.raises(HTTPException) as exc:
        await ensure_course_access(t1, "C102")
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await ensure_course_access(student, "C101")
    assert exc.value.status_code == 403

    with pytest.raises(ValueError):
        await set_enrollments("s1@test.com", ["NOPE99"], assigned_by="a@test.com")

    await set_enrollments("s1@test.com", ["C101"], assigned_by="a@test.com")
    assert [c["course_code"] for c in await get_visible_courses(student)] == ["C101"]
    await ensure_course_access(student, "C101")
    await ensure_course_access(admin, "C103")


@pytest.mark.asyncio
async def test_no_enrolment_until_course_has_faculty(surreal_db):
    from app.db import get_db

    await _create_user("own@test.com", hash_password("password123"), "faculty", name="Own")
    await _create_user("stu@test.com", hash_password("password123"), "student", name="Stu")
    await create_course("U101", "Unowned", "d")
    await create_course("O101", "Owned", "d", owner_email="own@test.com")

    with pytest.raises(ValueError, match="faculty owner"):
        await set_enrollments("stu@test.com", ["U101"], assigned_by="a@test.com")

    await set_enrollments("stu@test.com", ["O101"], assigned_by="a@test.com")
    # Owner removed later: the existing enrolment survives a re-save of the list.
    db = await get_db()
    await db.query("UPDATE course SET owner_email = NONE WHERE course_code = 'O101'")
    assert await set_enrollments("stu@test.com", ["O101"], assigned_by="a@test.com") == ["O101"]
    assert await set_enrollments("stu@test.com", [], assigned_by="a@test.com") == []
    with pytest.raises(ValueError):
        await set_enrollments("stu@test.com", ["O101"], assigned_by="a@test.com")


@pytest.mark.asyncio
async def test_failed_enrollment_save_rolls_back_and_raises(surreal_db):
    """A statement failing inside the transaction keeps the old enrolments and is reported."""
    from app.courses import TransactionError, get_enrolled_course_codes

    for code in ("T101", "T102", "T103"):
        await create_course(code, code, "d", owner_email="own@test.com")
    await set_enrollments("stu@test.com", ["T101"], assigned_by="a@test.com")

    # T102 is inserted before T103 throws, so both the delete and that insert must be undone.
    await surreal_db.query(
        'DEFINE EVENT OVERWRITE fail_enrol ON TABLE enrollment WHEN $event = "CREATE" AND $after.course_code = "T103"'
        ' THEN { THROW "boom" }')
    try:
        with pytest.raises(TransactionError, match="boom"):
            await set_enrollments("stu@test.com", ["T102", "T103"], assigned_by="a@test.com")
    finally:
        await surreal_db.query("REMOVE EVENT IF EXISTS fail_enrol ON TABLE enrollment")
    assert await get_enrolled_course_codes("stu@test.com") == ["T101"]

    await set_enrollments("stu@test.com", ["T102", "T103"], assigned_by="a@test.com")
    assert sorted(await get_enrolled_course_codes("stu@test.com")) == ["T102", "T103"]


@pytest.mark.asyncio
async def test_concurrent_enrollment_saves_leave_one_complete_list(surreal_db):
    from app.courses import get_enrolled_course_codes

    for code in ("P101", "P102", "P103", "P104"):
        await create_course(code, code, "d", owner_email="own@test.com")
    lists = (["P101", "P102"], ["P103", "P104"])
    await asyncio.gather(*(set_enrollments("stu@test.com", codes) for codes in lists))
    assert sorted(await get_enrolled_course_codes("stu@test.com")) in lists


@pytest.mark.asyncio
async def test_run_transaction_retries_conflicts_only():
    from app.courses import TransactionError, run_transaction

    def failed(message):
        return {"result": [{"status": "ERR", "result": message}]}

    ok = {"result": [{"status": "OK", "result": None}]}
    db = AsyncMock()
    db.query_raw.side_effect = [failed("Transaction conflict. This transaction can be retried"), ok]
    assert await run_transaction(db, "sql", {}) == ok["result"]
    assert db.query_raw.await_count == 2

    db.query_raw.reset_mock(side_effect=True)
    db.query_raw.return_value = failed("field must be a string")
    with pytest.raises(TransactionError, match="must be a string"):
        await run_transaction(db, "sql", {})
    assert db.query_raw.await_count == 1


@pytest.mark.asyncio
async def test_concurrent_create_course_reports_duplicate(surreal_db):
    results = await asyncio.gather(
        *(create_course("DUP1", "Dup", "d", owner_email="o@test.com") for _ in range(4)), return_exceptions=True)
    assert sum(isinstance(r, dict) for r in results) == 1
    assert all(isinstance(r, (dict, ValueError)) for r in results), results


@pytest.mark.asyncio
async def test_context_loaded_before_an_invalidation_is_not_cached(monkeypatch):
    import asyncio

    from app import courses

    started, release = asyncio.Event(), asyncio.Event()
    answers = iter([{"v": "old"}, {"v": "new"}])

    async def slow(_code):
        value = next(answers)
        if value["v"] == "old":
            started.set()
            await release.wait()
        return value

    monkeypatch.setattr(courses, "_build_course_context", slow)
    courses.invalidate_course_context("RACE101")
    first = asyncio.create_task(courses.build_course_context("RACE101"))
    await started.wait()
    courses.invalidate_course_context("RACE101")
    release.set()
    await first
    assert await courses.build_course_context("RACE101") == {"v": "new"}
    courses.invalidate_course_context("RACE101")
