"""Delete and edit actions (#169): admin user delete, admin course create, course edit/delete
ownership, and students deleting their own saved quizzes and flashcard decks."""
import httpx
import pytest

from app.courses import create_course, set_enrollments
from tests.conftest import auth_headers


def _client():
    from server import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _uid(db, email):
    rows = await db.query("SELECT user_id FROM user WHERE email = $e", {"e": email})
    return rows[0]["user_id"]


@pytest.mark.asyncio
async def test_admin_delete_user_unassigns_courses_and_drops_enrolments(surreal_db, make_user):
    admin = await make_user("boss@test.com", "admin")
    fac = await make_user("prof@test.com", "faculty")
    stu = await make_user("kid@test.com", "student")
    await create_course("DEL101", "Del", "d", owner_email=fac["email"])
    await set_enrollments(stu["email"], ["DEL101"], assigned_by=admin["email"])

    async with _client() as ac:
        r = await ac.delete(f"/admin/users/{await _uid(surreal_db, fac['email'])}", headers=auth_headers(admin))
        assert r.status_code == 200, r.text
        assert r.json()["unassigned_courses"] == ["DEL101"]
        r = await ac.delete(f"/admin/users/{await _uid(surreal_db, stu['email'])}", headers=auth_headers(admin))
        assert r.status_code == 200, r.text

    course = await surreal_db.query("SELECT * FROM course WHERE course_code = 'DEL101'")
    assert course and course[0].get("owner_email") is None
    assert not await surreal_db.query("SELECT * FROM enrollment WHERE student_id = $e", {"e": stu["email"]})
    assert not await surreal_db.query("SELECT * FROM user WHERE email IN $e", {"e": [fac["email"], stu["email"]]})

    async with _client() as ac:
        # the deleted account's token no longer works
        r = await ac.get("/courses", headers=auth_headers(stu))
        assert r.status_code == 401


@pytest.mark.asyncio
async def test_admin_delete_user_guards(surreal_db, make_user):
    admin = await make_user("boss@test.com", "admin")
    fac = await make_user("prof@test.com", "faculty")
    async with _client() as ac:
        # not yourself
        r = await ac.delete(f"/admin/users/{await _uid(surreal_db, admin['email'])}", headers=auth_headers(admin))
        assert r.status_code == 400
        assert "own account" in r.json()["detail"]
        # admin only
        r = await ac.delete(f"/admin/users/{await _uid(surreal_db, admin['email'])}", headers=auth_headers(fac))
        assert r.status_code == 403
        r = await ac.delete("/admin/users/nope", headers=auth_headers(admin))
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_last_admin_guard(surreal_db, make_user):
    """Unreachable through HTTP while the caller is the only other admin, so call the handler
    directly: it must refuse to remove the last admin whoever asks."""
    from fastapi import HTTPException

    from app.routers.admin import delete_user

    admin = await make_user("boss@test.com", "admin")
    with pytest.raises(HTTPException) as exc:
        await delete_user(await _uid(surreal_db, admin["email"]), current_user={"email": "ghost@test.com"})
    assert exc.value.status_code == 400 and "last admin" in exc.value.detail

    second = await make_user("two@test.com", "admin")
    async with _client() as ac:
        r = await ac.delete(f"/admin/users/{await _uid(surreal_db, second['email'])}", headers=auth_headers(admin))
        assert r.status_code == 200
    assert await surreal_db.query("SELECT * FROM user WHERE email = 'boss@test.com'")


@pytest.mark.asyncio
async def test_admin_create_course_with_owner(surreal_db, make_user):
    admin = await make_user("boss@test.com", "admin")
    fac = await make_user("prof@test.com", "faculty")
    stu = await make_user("kid@test.com", "student")
    body = {"course_code": "NEW101", "course_name": "New", "description": "d", "owner_email": fac["email"]}
    async with _client() as ac:
        r = await ac.post("/courses", json=body, headers=auth_headers(admin))
        assert r.status_code == 200, r.text
        assert r.json()["owner_email"] == fac["email"]
        # owner must be faculty
        r = await ac.post("/courses", json={**body, "course_code": "NEW102", "owner_email": stu["email"]},
                          headers=auth_headers(admin))
        assert r.status_code == 400
        # faculty can't pick an owner
        r = await ac.post("/courses", json={**body, "course_code": "NEW103"}, headers=auth_headers(fac))
        assert r.status_code == 403
        # admin without an owner: course is created
        r = await ac.post("/courses", json={k: v for k, v in body.items() if k != "owner_email"} | {"course_code": "NEW104"},
                          headers=auth_headers(admin))
        assert r.status_code == 200, r.text
        assert r.json().get("owner_email") is None
        r = await ac.post("/courses", json=body, headers=auth_headers(admin))
        assert r.status_code == 400  # duplicate code


@pytest.mark.asyncio
async def test_course_edit_and_delete_owner_only(surreal_db, make_user):
    owner = await make_user("prof@test.com", "faculty")
    other = await make_user("other@test.com", "faculty")
    stu = await make_user("kid@test.com", "student")
    await create_course("OWN101", "Mine", "d", owner_email=owner["email"])
    await set_enrollments(stu["email"], ["OWN101"], assigned_by="boss@test.com")
    edit = {"course_name": "Renamed", "description": "new", "icon": "🧪"}
    async with _client() as ac:
        assert (await ac.put("/courses/OWN101", json=edit, headers=auth_headers(other))).status_code == 403
        assert (await ac.put("/courses/OWN101", json=edit, headers=auth_headers(stu))).status_code == 403
        r = await ac.put("/courses/OWN101", json=edit, headers=auth_headers(owner))
        assert r.status_code == 200 and r.json()["course_name"] == "Renamed" and r.json()["icon"] == "🧪"
        # faculty can't reassign ownership through edit
        r = await ac.put("/courses/OWN101", json={"owner_email": other["email"]}, headers=auth_headers(owner))
        assert r.status_code == 403

        assert (await ac.delete("/courses/OWN101", headers=auth_headers(other))).status_code == 403
        assert (await ac.delete("/courses/OWN101", headers=auth_headers(stu))).status_code == 403
        assert (await ac.delete("/courses/OWN101", headers=auth_headers(owner))).status_code == 200
    assert not await surreal_db.query("SELECT * FROM course WHERE course_code = 'OWN101'")
    assert not await surreal_db.query("SELECT * FROM enrollment WHERE course_code = 'OWN101'")


@pytest.mark.asyncio
async def test_student_deletes_only_own_saved_items(surreal_db, make_user):
    me = await make_user("me@test.com", "student")
    them = await make_user("them@test.com", "student")
    quiz = (await surreal_db.query(
        "CREATE quiz CONTENT { user_id: 'them@test.com', course_code: 'X101', topic: 't', questions: [], bloom_levels: [], score: 0, total: 0 }"
    ))[0]
    deck = (await surreal_db.query(
        "CREATE flashcard_set CONTENT { user_id: 'them@test.com', course_code: 'X101', topic: 't', cards: [] }"
    ))[0]
    qid, did = str(quiz["id"]), str(deck["id"])
    async with _client() as ac:
        assert (await ac.delete(f"/quiz/saved/{qid}", headers=auth_headers(me))).status_code == 404
        assert (await ac.delete(f"/flashcards/saved/{did}", headers=auth_headers(me))).status_code == 404
        assert (await ac.delete(f"/quiz/saved/{qid}", headers=auth_headers(them))).status_code == 200
        assert (await ac.delete(f"/flashcards/saved/{did}", headers=auth_headers(them))).status_code == 200
