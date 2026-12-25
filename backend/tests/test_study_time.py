"""Active study time (#193)."""
import asyncio

import httpx
import pytest

from app.courses import create_course, set_enrollments
from app.study_time import MAX_REPORT_SECONDS, add_study_time, get_study_time
from tests.conftest import auth_headers

ME, OTHER = "me@test.com", "other@test.com"


async def _rewind(db, seconds: int) -> None:
    """Make it `seconds` later: the clock is that much further in the past."""
    await db.query("UPDATE study_clock SET counted_until -= duration::from_secs($s)", {"s": seconds})


async def _total(user: str, days: int = 7) -> dict[str, int]:
    return {c["course_code"]: c["seconds"] for c in (await get_study_time(user, days))["courses"]}


@pytest.mark.asyncio
async def test_time_adds_up_per_course_and_activity(surreal_db):
    assert await add_study_time(ME, "A101", "chat", 30) == 30
    await _rewind(surreal_db, 30)
    assert await add_study_time(ME, "A101", "quiz", 20) == 20
    await _rewind(surreal_db, 30)
    assert await add_study_time(ME, "A101", "chat", 30) == 30
    await _rewind(surreal_db, 30)
    assert await add_study_time(ME, "B101", "flashcards", 10) == 10
    got = await get_study_time(ME, 7)
    assert got["courses"] == [
        {"course_code": "A101", "course_name": "A101", "seconds": 80, "activities": {"reading": 0, "chat": 60, "flashcards": 0, "quiz": 20}},
        {"course_code": "B101", "course_name": "B101", "seconds": 10, "activities": {"reading": 0, "chat": 0, "flashcards": 10, "quiz": 0}},
    ]
    assert await _total(OTHER) == {}


@pytest.mark.asyncio
async def test_a_report_is_capped(surreal_db):
    assert await add_study_time(ME, "A101", "chat", 86_400) == MAX_REPORT_SECONDS


@pytest.mark.asyncio
async def test_two_tabs_count_once(surreal_db):
    """Also when they are open on different courses, and when they report at the same moment."""
    added = await asyncio.gather(*(add_study_time(ME, code, "chat", 30) for code in ("A101", "B101", "A101")))
    assert 30 <= sum(added) <= 31  # a second may pass between the reports
    await _rewind(surreal_db, 10)
    assert 10 <= await add_study_time(ME, "B101", "chat", 30) <= 11
    # Someone else's clock is their own.
    assert await add_study_time(OTHER, "A101", "chat", 30) == 30


@pytest.mark.asyncio
async def test_only_the_asked_days_are_returned(surreal_db):
    await add_study_time(ME, "A101", "chat", 30)
    await surreal_db.query("CREATE study_time CONTENT { user_id: $u, course_code: 'A101', activity: 'chat', "
                           "day: time::format(time::now() - 7d, '%Y-%m-%d'), seconds: 100 }", {"u": ME})
    assert await _total(ME, 7) == {"A101": 30}
    assert await _total(ME, 8) == {"A101": 130}


@pytest.mark.asyncio
async def test_all_the_time_there_is(surreal_db):
    """For the ring on the home screen (#222): also of a course the student has left, with its name."""
    assert await get_study_time(ME, 0) == {"since": None, "courses": []}
    await create_course("A101", "Circuits", "d")
    await add_study_time(ME, "A101", "chat", 30)
    await surreal_db.query("CREATE study_time CONTENT { user_id: $u, course_code: 'A101', activity: 'quiz', day: '2026-01-05', seconds: 100 }", {"u": ME})
    got = await get_study_time(ME, 0)
    assert got["since"] == "2026-01-05"
    assert [(c["course_name"], c["seconds"]) for c in got["courses"]] == [("Circuits", 130)]


@pytest.mark.asyncio
async def test_students_report_and_read_only_their_own(surreal_db, make_user):
    from server import app
    prof = await make_user("prof@test.com", "faculty")
    me, other = await make_user(ME), await make_user(OTHER)
    await create_course("A101", "A", "d", owner_email=prof["email"])
    await create_course("B101", "B", "d", owner_email=prof["email"])
    await set_enrollments(ME, ["A101"], assigned_by="boss@test.com")
    url, report = "/students/me/study-time", {"course_code": "A101", "activity": "chat", "seconds": 30}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as ac:
        async def post(user, **change):
            return (await ac.post(url, json={**report, **change}, headers=auth_headers(user))).status_code

        ok = await ac.post(url, json={**report, "user_id": OTHER}, headers=auth_headers(me))
        assert ok.status_code == 200 and ok.json() == {"added": 30}
        assert await post(me, course_code="B101") == 403          # not enrolled
        assert await post(other) == 403
        assert await post(prof) == 403
        assert await post(me, activity="napping") == 422
        assert await post(me, seconds=0) == 422
        assert (await ac.post(url, json=report)).status_code == 401
        assert (await ac.get(url, headers=auth_headers(prof))).status_code == 403
        mine = (await ac.get(url, headers=auth_headers(me))).json()
        assert [(c["course_code"], c["seconds"]) for c in mine["courses"]] == [("A101", 30)]
        theirs = (await ac.get(url, params={"user_id": ME}, headers=auth_headers(other))).json()
        assert theirs["courses"] == []
