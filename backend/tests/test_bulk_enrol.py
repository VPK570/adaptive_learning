"""#171: admins bulk-enrol students into a course from a list of emails."""
import httpx
import pytest
import pytest_asyncio

from app.courses import MAX_BULK_ENROL, create_course, get_enrolled_course_codes, set_enrollments
from tests.conftest import auth_headers


def _client():
    from server import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest_asyncio.fixture
async def seeded(make_user):
    admin = await make_user("admin1@test.com", "admin")
    await make_user("s1@test.com", "student")
    await make_user("s2@test.com", "student")
    await make_user("s3@test.com", "student")
    await make_user("fac@test.com", "faculty")
    await create_course("BULK1", "Bulk", "d", owner_email="fac@test.com")
    await create_course("OTHER1", "Other", "d", owner_email="fac@test.com")
    await set_enrollments("s3@test.com", ["BULK1"])
    await set_enrollments("s2@test.com", ["OTHER1"])
    return admin


EMAILS = ["S1@Test.com ", "s2@test.com", "s1@test.com", "s3@test.com", "nobody@test.com",
          "fac@test.com", "not-an-email", ""]


@pytest.mark.asyncio
async def test_dry_run_reports_categories_without_writing(seeded):
    async with _client() as ac:
        r = await ac.post("/admin/courses/BULK1/enrol", json={"emails": EMAILS, "dry_run": True},
                          headers=auth_headers(seeded))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["to_enrol"] == ["s1@test.com", "s2@test.com"]
    assert body["already_enrolled"] == ["s3@test.com"]
    assert body["unknown"] == ["nobody@test.com"]
    assert body["not_student"] == [{"email": "fac@test.com", "role": "faculty"}]
    assert body["invalid"] == ["not-an-email"]
    assert body["duplicates"] == ["s1@test.com"]
    assert body["enrolled"] == 0
    assert await get_enrolled_course_codes("s1@test.com") == []


@pytest.mark.asyncio
async def test_confirm_adds_without_removing_existing(seeded):
    async with _client() as ac:
        r = await ac.post("/admin/courses/BULK1/enrol", json={"emails": EMAILS, "dry_run": False},
                          headers=auth_headers(seeded))
        assert r.status_code == 200, r.text
        assert r.json()["enrolled"] == 2
        assert await get_enrolled_course_codes("s1@test.com") == ["BULK1"]
        assert sorted(await get_enrolled_course_codes("s2@test.com")) == ["BULK1", "OTHER1"]
        assert await get_enrolled_course_codes("s3@test.com") == ["BULK1"]

        listed = await ac.get("/admin/courses/BULK1/enrolments", headers=auth_headers(seeded))
        assert listed.status_code == 200
        assert [e["email"] for e in listed.json()] == ["s1@test.com", "s2@test.com", "s3@test.com"]

        # Running it again is a no-op
        again = await ac.post("/admin/courses/BULK1/enrol", json={"emails": EMAILS, "dry_run": False},
                              headers=auth_headers(seeded))
        assert again.json()["enrolled"] == 0
        assert len(again.json()["already_enrolled"]) == 3

        rm = await ac.delete("/admin/courses/BULK1/enrolments", params={"email": "s2@test.com"},
                             headers=auth_headers(seeded))
        assert rm.status_code == 204
        assert await get_enrolled_course_codes("s2@test.com") == ["OTHER1"]
        rm2 = await ac.delete("/admin/courses/BULK1/enrolments", params={"email": "s2@test.com"},
                              headers=auth_headers(seeded))
        assert rm2.status_code == 404


@pytest.mark.asyncio
async def test_non_admin_forbidden(seeded, make_user):
    fac = {"email": "fac@test.com", "role": "faculty"}
    student = {"email": "s1@test.com", "role": "student"}
    async with _client() as ac:
        for user in (fac, student):
            r = await ac.post("/admin/courses/BULK1/enrol", json={"emails": ["s1@test.com"], "dry_run": False},
                              headers=auth_headers(user))
            assert r.status_code == 403
            r = await ac.get("/admin/courses/BULK1/enrolments", headers=auth_headers(user))
            assert r.status_code == 403
    assert await get_enrolled_course_codes("s1@test.com") == []


@pytest.mark.asyncio
async def test_unknown_course_404(seeded):
    async with _client() as ac:
        r = await ac.post("/admin/courses/NOPE99/enrol", json={"emails": ["s1@test.com"]},
                          headers=auth_headers(seeded))
        assert r.status_code == 404
        r = await ac.get("/admin/courses/NOPE99/enrolments", headers=auth_headers(seeded))
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_batch_cap(seeded):
    emails = [f"x{i}@test.com" for i in range(MAX_BULK_ENROL + 1)]
    async with _client() as ac:
        r = await ac.post("/admin/courses/BULK1/enrol", json={"emails": emails},
                          headers=auth_headers(seeded))
        assert r.status_code == 400
        assert str(MAX_BULK_ENROL) in r.json()["detail"]
        ok = await ac.post("/admin/courses/BULK1/enrol", json={"emails": emails[:MAX_BULK_ENROL]},
                           headers=auth_headers(seeded))
        assert ok.status_code == 200
        assert len(ok.json()["unknown"]) == MAX_BULK_ENROL


@pytest.mark.asyncio
async def test_unowned_course_refused(seeded):
    await create_course("NOFAC1", "No faculty", "d")
    async with _client() as ac:
        r = await ac.post("/admin/courses/NOFAC1/enrol", json={"emails": ["s1@test.com"]},
                          headers=auth_headers(seeded))
        assert r.status_code == 400
        assert "faculty owner" in r.json()["detail"]
    assert "NOFAC1" not in await get_enrolled_course_codes("s1@test.com")
