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
