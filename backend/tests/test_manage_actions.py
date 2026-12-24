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
async def test_students_see_the_faculty_name_and_icon(surreal_db, make_user, monkeypatch):
    """#191: also for a course whose faculty was removed, or whose owner has no account any more."""
    from app.rag import RAGPipeline
    from server import app
    monkeypatch.setattr(app.state, "rag", RAGPipeline(), raising=False)
    owner = await make_user("prof@test.com", "faculty", "Asha Rao")
    stu = await make_user("kid@test.com", "student")
    for code in ("OWN101", "NONE101", "GONE101"):
        await create_course(code, code, "d", owner_email=owner["email"])
    await set_enrollments(stu["email"], ["OWN101", "NONE101", "GONE101"], assigned_by="boss@test.com")
    await surreal_db.query("UPDATE course SET owner_email = NONE WHERE course_code = 'NONE101'")
    await surreal_db.query("UPDATE course SET owner_email = 'left@test.com' WHERE course_code = 'GONE101'")
    async with _client() as ac:
        saved = await ac.put("/courses/OWN101", json={"icon": "atom"}, headers=auth_headers(owner))
        assert (saved.json()["icon"], saved.json()["owner_name"]) == ("atom", "Asha Rao")
        listed = {c["course_code"]: c for c in (await ac.get("/courses", headers=auth_headers(stu))).json()}
        assert {k: c["owner_name"] for k, c in listed.items()} == {"OWN101": "Asha Rao", "NONE101": None, "GONE101": None}
        assert listed["OWN101"]["icon"] == "atom"
        for code, name in (("OWN101", "Asha Rao"), ("NONE101", None)):
            r = await ac.get(f"/courses/{code}", headers=auth_headers(stu))
            assert r.status_code == 200 and r.json()["owner_name"] == name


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


@pytest.mark.asyncio
async def test_admin_delete_user_removes_user_keyed_rows(surreal_db, make_user, monkeypatch, tmp_path):
    """Everything keyed by the deleted account's email goes, so the same email registered again
    starts clean; other accounts' rows are untouched."""
    from app.collab import add_member, create_project
    from app.config import settings

    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    img = tmp_path / "chat" / "s1" / "pic.png"
    img.parent.mkdir(parents=True)
    img.write_bytes(b"png")

    admin = await make_user("boss@test.com", "admin")
    fac = await make_user("prof@test.com", "faculty")
    other = await make_user("other@test.com", "student")
    stu = await make_user("kid@test.com", "student")
    await create_course("DEL101", "Del", "d", owner_email=fac["email"])
    await set_enrollments(stu["email"], ["DEL101"], assigned_by=admin["email"])
    await set_enrollments(other["email"], ["DEL101"], assigned_by=admin["email"])
    owned = await create_project(stu, "Kid Project", "owned by the deleted account")
    theirs = await create_project(other, "Other Project", "kid is only a member")
    await add_member(theirs["project_id"], stu["email"])

    seed = """
    CREATE chat_message CONTENT { user_id: $e, course_code: 'DEL101', session_id: 's1', message_role: 'user', content: 'hi' };
    CREATE chat_image CONTENT { image_id: $img_id, user_id: $e, course_code: 'DEL101', session_id: 's1', path: $path };
    CREATE query_log CONTENT { user_id: $e, course_code: 'DEL101', question: 'q', response_preview: 'r', cited_sources: [] };
    CREATE quiz CONTENT { user_id: $e, course_code: 'DEL101', topic: 't', questions: [], bloom_levels: [], score: 1, total: 1 };
    CREATE quiz_draft CONTENT { user_id: $e, course_code: 'DEL101', topic: 't', questions: [] };
    CREATE flashcard_set CONTENT { user_id: $e, course_code: 'DEL101', topic: 't', cards: [] };
    CREATE llm_call CONTENT { user_id: $e, course_code: 'DEL101', prompt_id: 'p', prompt_version: '1', purpose: 'chat' };
    CREATE reward_event CONTENT { user_id: $e, course_code: 'DEL101', kind: 'k', points: 5, source_type: 'quiz', source_id: $e };
    CREATE student_reward CONTENT { user_id: $e, course_code: 'DEL101', xp_total: 50 };
    CREATE user_badge CONTENT { user_id: $e, course_code: 'DEL101', badge_code: 'first' };
    CREATE knowledge_state CONTENT { student_id: $e, course_code: 'DEL101', topic_id: 't', bloom_level: 1,
        mastery_score: 0.9, confidence: 0.9, total_attempts: 1, correct_attempts: 1, streak: 1 };
    CREATE question_log CONTENT { student_id: $e, course_code: 'DEL101', topic_id: 't', bloom_level: 1, is_correct: true, source: 'quiz' };
    CREATE learner_profile CONTENT { student_id: $e, forget_scale: 1.0, n_obs: 1 };
    CREATE learning_event CONTENT { student_id: $e, course_code: 'DEL101', event_type: 'chat_question', payload: {} };
    CREATE assessment_attempt CONTENT { assessment_id: 'a1', student_id: $e, course_code: 'DEL101' };
    CREATE notification CONTENT { user_email: $e, kind: 'k', title: 't' };
    CREATE ingest_task CONTENT { task_id: $tid, owner_email: $e, course_code: 'DEL101', kind: 'k', status: 'SUCCESS' };
    CREATE question_paper CONTENT { paper_id: $tid, course_code: 'DEL101', owner_email: $e, title: 't', paper: {} };
    """
    for email in (stu["email"], other["email"]):
        await surreal_db.query(seed, {"e": email, "img_id": f"img-{email}", "path": str(img), "tid": f"t-{email}"})

    tables = {
        "user_id": ("chat_message", "chat_image", "query_log", "quiz", "quiz_draft", "flashcard_set", "llm_call",
                    "reward_event", "student_reward", "user_badge"),
        "student_id": ("enrollment", "knowledge_state", "question_log", "learner_profile", "learning_event",
                       "assessment_attempt"),
        "user_email": ("project_member", "notification"),
        "owner_email": ("project", "ingest_task", "question_paper"),
    }

    async def count(email):
        out = {}
        for field, names in tables.items():
            for t in names:
                rows = await surreal_db.query(f"SELECT count() AS n FROM {t} WHERE {field} = $e GROUP ALL", {"e": email})
                out[t] = rows[0]["n"] if rows else 0
        return out

    assert all((await count(stu["email"])).values())

    async with _client() as ac:
        r = await ac.delete(f"/admin/users/{await _uid(surreal_db, stu['email'])}", headers=auth_headers(admin))
        assert r.status_code == 200, r.text

    assert not any((await count(stu["email"])).values()), await count(stu["email"])
    assert all((await count(other["email"])).values()), "another account's rows must survive"
    assert not await surreal_db.query("SELECT * FROM project WHERE project_id = $p", {"p": owned["project_id"]})
    assert await surreal_db.query("SELECT * FROM project WHERE project_id = $p", {"p": theirs["project_id"]})
    assert not img.exists()
    course = await surreal_db.query("SELECT * FROM course WHERE course_code = 'DEL101'")
    assert course and course[0]["owner_email"] == fac["email"]

    # the same email registered again inherits nothing
    async with _client() as ac:
        r = await ac.post("/admin/users", headers=auth_headers(admin),
                          json={"email": stu["email"], "password": "password123", "role": "student"})
        assert r.status_code == 201, r.text
        await set_enrollments(stu["email"], ["DEL101"], assigned_by=admin["email"])
        h = auth_headers(stu)
        for path, params in (
            ("/quiz/saved", {"course": "DEL101"}),
            ("/flashcards/saved", {"course": "DEL101"}),
            ("/chat-sessions", {"course_code": "DEL101"}),
            ("/chat-history", {"course_code": "DEL101", "session_id": "s1"}),
        ):
            r = await ac.get(path, params=params, headers=h)
            assert r.status_code == 200 and r.json() == [], (path, r.text)
    leftover = await count(stu["email"])
    leftover.pop("enrollment")
    assert not any(leftover.values()), leftover


@pytest.mark.asyncio
async def test_self_delete_check_ignores_email_case(surreal_db, make_user):
    from fastapi import HTTPException

    from app.routers.admin import delete_user

    admin = await make_user("boss@test.com", "admin")
    await make_user("two@test.com", "admin")
    with pytest.raises(HTTPException) as exc:
        await delete_user(await _uid(surreal_db, admin["email"]), current_user={"email": "Boss@Test.com"})
    assert exc.value.status_code == 400 and "own account" in exc.value.detail
