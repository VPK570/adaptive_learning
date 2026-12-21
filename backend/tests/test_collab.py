"""Collab base: profile fields, projects/membership, access checks, notifications."""

import asyncio

import httpx
import pytest
from fastapi import Depends, HTTPException

from app import collab
from tests.conftest import auth_headers


def _client(app=None):
    from server import app as server_app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app or server_app), base_url="http://test")


# --------------------------------------------------------------------------- flag

@pytest.mark.asyncio
async def test_collab_status_reflects_flag(make_user, monkeypatch):
    from app.config import settings

    user = await make_user("s@test.com")
    async with _client() as ac:
        monkeypatch.setattr(settings, "COLLAB_ENABLED", False)
        r = await ac.get("/collab/status", headers=auth_headers(user))
        assert r.status_code == 200 and r.json()["enabled"] is False
        monkeypatch.setattr(settings, "COLLAB_ENABLED", True)
        r = await ac.get("/collab/status", headers=auth_headers(user))
        assert r.json() == {"enabled": True, "max_members": settings.PROJECT_MAX_MEMBERS}
        assert (await ac.get("/collab/status")).status_code == 401


def test_require_collab_enabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "COLLAB_ENABLED", False)
    with pytest.raises(HTTPException) as exc:
        collab.require_collab_enabled()
    assert exc.value.status_code == 404
    monkeypatch.setattr(settings, "COLLAB_ENABLED", True)
    collab.require_collab_enabled()


# --------------------------------------------------------------------------- profile

def test_normalize_skills():
    assert collab.normalize_skills(["  Python ", "python", "", "Machine   Learning"]) == ["Python", "Machine Learning"]
    with pytest.raises(ValueError):
        collab.normalize_skills(["x" * 41])
    with pytest.raises(ValueError):
        collab.normalize_skills([f"s{i}" for i in range(31)])


@pytest.mark.parametrize("name,ok", [("octocat", True), ("@octo-cat", True), ("-bad", False),
                                      ("bad-", False), ("a--b", False), ("x" * 40, False)])
def test_validate_github_username(name, ok):
    if ok:
        assert collab.validate_github_username(name) == name.lstrip("@")
    else:
        with pytest.raises(ValueError):
            collab.validate_github_username(name)


@pytest.mark.asyncio
async def test_profile_update_and_clear(make_user):
    user = await make_user("p@test.com")
    h = auth_headers(user)
    async with _client() as ac:
        r = await ac.get("/users/me", headers=h)
        assert r.status_code == 200
        assert r.json()["skills"] == [] and r.json()["github_username"] is None

        r = await ac.put("/users/me", headers=h, json={
            "skills": ["React", "react", "SurrealDB"], "github_username": "@octocat",
            "reg_no": "21bce1234", "bio": "  hi  ",
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["skills"] == ["React", "SurrealDB"]
        assert body["github_username"] == "octocat"
        assert body["reg_no"] == "21BCE1234"
        assert body["bio"] == "hi"

        # omitted fields stay, "" clears
        r = await ac.put("/users/me", headers=h, json={"name": "Pat", "bio": ""})
        body = r.json()
        assert body["name"] == "Pat" and body["bio"] is None and body["skills"] == ["React", "SurrealDB"]

        assert (await ac.put("/users/me", headers=h, json={"github_username": "-nope"})).status_code == 422
        assert (await ac.put("/users/me", headers=h, json={"reg_no": "21-BCE"})).status_code == 422


# --------------------------------------------------------------------------- projects

@pytest.mark.asyncio
async def test_create_project_makes_owner_member(make_user):
    owner = await make_user("o@test.com")
    row = await collab.create_project(owner, "  Robot  ", required_skills=["ROS", "ros"])
    assert row["title"] == "Robot"
    assert row["required_skills"] == ["ROS"]
    assert len(row["join_code"]) == 6 and row["join_code"].isupper()
    assert await collab.get_member_role(row["project_id"], owner["email"]) == "owner"
    assert [p["project_id"] for p in await collab.list_projects_for_user(owner["email"])] == [row["project_id"]]
    out = collab.serialize_project(row, member_count=1)
    assert out["id"] == row["project_id"] and out["member_count"] == 1


@pytest.mark.asyncio
async def test_create_project_validation(make_user):
    student = await make_user("s@test.com")
    faculty = await make_user("f@test.com", "faculty")
    with pytest.raises(HTTPException) as exc:
        await collab.create_project(student, "X", kind="faculty")
    assert exc.value.status_code == 403
    with pytest.raises(ValueError):
        await collab.create_project(student, "   ")
    with pytest.raises(ValueError):
        await collab.create_project(student, "X", max_members=0)
    row = await collab.create_project(faculty, "Research", kind="faculty")
    assert row["kind"] == "faculty"


@pytest.mark.asyncio
async def test_join_by_code(seed_project, make_user):
    project = seed_project["project"]
    newbie = await make_user("new@test.com")
    joined = await collab.join_by_code(project["join_code"].lower(), newbie)
    assert joined["project_id"] == project["project_id"]
    assert await collab.get_member_role(project["project_id"], newbie["email"]) == "member"

    with pytest.raises(ValueError, match="Already"):
        await collab.join_by_code(project["join_code"], newbie)
    with pytest.raises(LookupError):
        await collab.join_by_code("ZZZZZZ", newbie)
    emails = [m["email"] for m in await collab.list_members(project["project_id"])]
    assert emails == ["owner@test.com", "member@test.com", "new@test.com"]


@pytest.mark.asyncio
async def test_member_cap_holds_under_concurrent_joins(make_user):
    owner = await make_user("o@test.com")
    users = [await make_user(f"u{i}@test.com") for i in range(6)]
    for attempt in range(5):  # races are nondeterministic; repeat to make a regression show up
        row = await collab.create_project(owner, f"Tiny {attempt}", max_members=3)
        results = await asyncio.gather(
            *(collab.join_by_code(row["join_code"], u) for u in users), return_exceptions=True,
        )
        assert sum(not isinstance(r, Exception) for r in results) == 2, results
        assert all(isinstance(r, ValueError) for r in results if isinstance(r, Exception)), results
        assert len(await collab.list_members(row["project_id"])) == 3

    # mentors don't take a seat
    faculty = await make_user("f@test.com", "faculty")
    await collab.add_member(row["project_id"], faculty["email"], "mentor")
    assert await collab.get_member_role(row["project_id"], faculty["email"]) == "mentor"


@pytest.mark.asyncio
async def test_remove_member(seed_project):
    pid = seed_project["project"]["project_id"]
    with pytest.raises(ValueError):
        await collab.remove_member(pid, "owner@test.com")
    await collab.remove_member(pid, "member@test.com")
    assert await collab.get_member_role(pid, "member@test.com") is None


@pytest.mark.asyncio
async def test_inactive_project_rejects_joins(seed_project, make_user, surreal_db):
    pid = seed_project["project"]["project_id"]
    await surreal_db.query("UPDATE project SET status = 'archived' WHERE project_id = $p", {"p": pid})
    with pytest.raises(ValueError, match="not accepting"):
        await collab.add_member(pid, (await make_user("late@test.com"))["email"])


# --------------------------------------------------------------------------- access

@pytest.mark.asyncio
async def test_ensure_project_access(seed_project, make_user, surreal_db):
    from app.courses import create_course

    pid = seed_project["project"]["project_id"]
    outsider = await make_user("out@test.com")
    admin = await make_user("a@test.com", "admin")
    faculty = await make_user("f@test.com", "faculty")

    await collab.ensure_project_access(seed_project["member"], pid)
    await collab.ensure_project_access(admin, pid)
    # No role on the project: same 404 as a missing project, so ids can't be probed.
    for user, roles in ((outsider, None), (outsider, {"owner"}), (faculty, None), (admin, None)):
        target = "missing" if user is admin else pid
        with pytest.raises(HTTPException) as exc:
            await collab.ensure_project_access(user, target, roles)
        assert exc.value.status_code == 404 and exc.value.detail == "Project not found"
    # On the project but in the wrong role: 403.
    with pytest.raises(HTTPException) as exc:
        await collab.ensure_project_access(seed_project["member"], pid, {"owner"})
    assert exc.value.status_code == 403

    # faculty who own the linked course act as mentors
    await create_course("CS101", "Intro", "d", owner_email=faculty["email"])
    await surreal_db.query("UPDATE project SET course_code = 'CS101' WHERE project_id = $p", {"p": pid})
    await collab.ensure_project_access(faculty, pid, {"mentor"})


@pytest.mark.asyncio
async def test_require_project_member_dependency(seed_project, make_user):
    """Mounted on the real server so its auth middleware sets request.state.user."""
    from server import app as server_app

    async def owner_only(project=Depends(collab.require_project_member("owner"))):
        return {"title": project["title"]}

    pid = seed_project["project"]["project_id"]
    server_app.add_api_route("/projects/{project_id}/owner-only-test", owner_only)
    try:
        async with _client() as ac:
            ok = await ac.get(f"/projects/{pid}/owner-only-test", headers=auth_headers(seed_project["owner"]))
            assert ok.status_code == 200 and ok.json() == {"title": "Seed Project"}
            no = await ac.get(f"/projects/{pid}/owner-only-test", headers=auth_headers(seed_project["member"]))
            assert no.status_code == 403
            missing = await ac.get("/projects/nope/owner-only-test", headers=auth_headers(seed_project["owner"]))
            assert missing.status_code == 404
            outsider = await make_user("out@test.com")
            hidden = await ac.get(f"/projects/{pid}/owner-only-test", headers=auth_headers(outsider))
            assert hidden.status_code == 404 and hidden.json() == missing.json()
    finally:
        server_app.router.routes.pop()


# --------------------------------------------------------------------------- notifications

@pytest.mark.asyncio
async def test_notify_dedupe_and_mark_read(make_user):
    a = (await make_user("a@test.com"))["email"]
    b = (await make_user("b@test.com"))["email"]

    first = await collab.notify(a, "invite", "Join us", dedupe_key="invite:1")
    assert first is not None
    assert await collab.notify(a, "invite", "Join us", dedupe_key="invite:1") is None
    await collab.notify(a, "task", "Task assigned", link="/student/projects")
    await collab.notify(b, "task", "Other user")
    assert await collab.unread_count(a) == 2

    rows = await collab.list_notifications(a)
    assert [r["title"] for r in rows] == ["Task assigned", "Join us"]
    out = collab.serialize_notification(rows[0])
    assert out["link"] == "/student/projects" and out["read"] is False

    # can't mark someone else's notification
    b_id = collab.serialize_notification((await collab.list_notifications(b))[0])["id"]
    await collab.mark_read(a, [b_id])
    assert await collab.unread_count(b) == 1

    await collab.mark_read(a, [str(first["id"])])
    assert await collab.unread_count(a) == 1
    assert len(await collab.list_notifications(a, unread_only=True)) == 1
    # once read, the same dedupe key may notify again
    assert await collab.notify(a, "invite", "Join us", dedupe_key="invite:1") is not None

    await collab.mark_read(a)
    assert await collab.unread_count(a) == 0


@pytest.mark.asyncio
async def test_users_created_before_profile_fields_can_still_be_updated(surreal_db, make_user):
    """Existing rows have no `skills`; adding the field must not break renames/role changes."""
    from app.migrate import _run
    from app.migrations import load_migrations

    for f in ("skills", "github_username", "reg_no", "bio"):
        await surreal_db.query(f"REMOVE FIELD IF EXISTS {f} ON user")
    old = await make_user("legacy@test.com")
    collab_migration = next(m for m in load_migrations() if m.name == "collab")
    await _run(surreal_db, collab_migration.render(None))

    await surreal_db.query("UPDATE user SET role = 'faculty' WHERE email = 'legacy@test.com'")
    async with _client() as ac:
        r = await ac.put("/users/me", headers=auth_headers(old), json={"name": "Legacy"})
        assert r.status_code == 200, r.text
        assert r.json()["skills"] == []


# --------------------------------------------------------------------------- review fixes (#155)

@pytest.mark.asyncio
async def test_create_project_retries_join_code_collision_on_create(seed_project, make_user, monkeypatch):
    """A clashing join_code is caught by the UNIQUE index on CREATE (no pre-SELECT) and retried."""
    taken = seed_project["project"]["join_code"]
    codes = iter([taken, taken, "NEWCD2"])
    monkeypatch.setattr(collab, "generate_join_code", lambda: next(codes))
    owner = await make_user("o2@test.com")
    row = await collab.create_project(owner, "Second")
    assert row["join_code"] == "NEWCD2"
    assert await collab.get_member_role(row["project_id"], owner["email"]) == "owner"
    titles = [p["title"] for p in await collab.list_projects_for_user(owner["email"])]
    assert titles == ["Second"]  # the two failed attempts left nothing behind


@pytest.mark.asyncio
async def test_create_project_leaves_no_orphan_when_owner_insert_fails(make_user, surreal_db):
    owner = await make_user("o@test.com")
    await surreal_db.query(
        'DEFINE EVENT OVERWRITE fail_member ON TABLE project_member WHEN $event = "CREATE" THEN { THROW "boom" }')
    try:
        with pytest.raises(RuntimeError, match="boom"):
            await collab.create_project(owner, "Orphan?")
    finally:
        await surreal_db.query("REMOVE EVENT IF EXISTS fail_member ON TABLE project_member")
    assert not await surreal_db.query("SELECT * FROM project WHERE title = 'Orphan?'")
    assert not await surreal_db.query("SELECT * FROM project_member WHERE user_email = 'o@test.com'")


@pytest.mark.asyncio
async def test_create_member_only_swallows_unique_violations(seed_project, surreal_db):
    pid = seed_project["project"]["project_id"]
    # seat "1" is the owner's, and member@test.com is already on the project: both are lost races
    assert await collab._create_member(pid, "x@test.com", "member", "1") is False
    assert await collab._create_member(pid, "member@test.com", "member", "5") is False
    assert await collab._create_member(pid, "x@test.com", "member", "5") is True
    # Anything else is a real failure and must surface, not read as "project is full".
    await surreal_db.query(
        'DEFINE EVENT OVERWRITE fail_member ON TABLE project_member WHEN $event = "CREATE" THEN { THROW "boom" }')
    try:
        with pytest.raises(RuntimeError, match="boom"):
            await collab._create_member(pid, "y@test.com", "member", "6")
        with pytest.raises(RuntimeError, match="boom"):
            await collab.add_member(pid, "y@test.com")
    finally:
        await surreal_db.query("REMOVE EVENT IF EXISTS fail_member ON TABLE project_member")


def test_violates_matches_the_exact_index():
    err = {"result": "Database index `project_member_seat_idx` already contains ['p', '1'], with record `x`"}
    assert collab._violates(err, "project_member_seat_idx")
    assert not collab._violates(err, "project_member_unique")
    assert not collab._violates({"result": "something already contains a value"}, "project_member_seat_idx")


@pytest.mark.asyncio
async def test_notify_dedupe_is_race_free(make_user, surreal_db):
    a = (await make_user("a@test.com"))["email"]
    for attempt in range(3):
        key = f"burst:{attempt}"
        results = await asyncio.gather(*(collab.notify(a, "invite", "Burst", dedupe_key=key) for _ in range(10)))
        assert sum(r is not None for r in results) == 1, results
        rows = await surreal_db.query("SELECT * FROM notification WHERE dedupe_key = $k", {"k": key})
        assert len(rows) == 1


@pytest.mark.asyncio
async def test_concurrent_mentor_add_is_idempotent(seed_project, make_user):
    pid = seed_project["project"]["project_id"]
    faculty = await make_user("f@test.com", "faculty")
    results = await asyncio.gather(
        *(collab.add_member(pid, faculty["email"], "mentor") for _ in range(6)), return_exceptions=True,
    )
    assert sum(not isinstance(r, Exception) for r in results) == 1, results
    assert all(isinstance(r, ValueError) and "Already" in str(r) for r in results if isinstance(r, Exception))
    roles = [m["role"] for m in await collab.list_members(pid) if m["email"] == faculty["email"]]
    assert roles == ["mentor"]


@pytest.mark.asyncio
async def test_course_delete_removes_linked_projects_and_members(seed_project, make_user, surreal_db):
    from app.courses import create_course, delete_course

    faculty = await make_user("f@test.com", "faculty")
    await create_course("CS101", "Intro", "d", owner_email=faculty["email"])
    linked = seed_project["project"]["project_id"]
    await surreal_db.query("UPDATE project SET course_code = 'CS101' WHERE project_id = $p", {"p": linked})
    other = await collab.create_project(seed_project["owner"], "Unlinked")

    await delete_course("CS101")

    assert await collab.get_project(linked) is None
    assert not await surreal_db.query("SELECT * FROM project_member WHERE project_id = $p", {"p": linked})
    assert await collab.get_project(other["project_id"])
    assert await collab.get_member_role(other["project_id"], "owner@test.com") == "owner"
