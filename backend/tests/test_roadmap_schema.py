"""The tables of the exam roadmap (#192)."""
import httpx
import pytest

from app.courses import delete_course
from app.db import get_db
from app.migrate import migrate
from app.migrations import load_migrations
from tests.conftest import auth_headers
from tests.test_migrations import DIM, db_name, fresh  # noqa: F401  (fixtures: a throwaway database)

COURSE_TABLES = ("unit", "exam", "unit_progress", "highlight", "study_time")
STUDENT = "road@test.com"


async def _course(db, code: str) -> str:
    """A course with one row in every roadmap table. Returns the unit's id."""
    await db.query("CREATE course CONTENT { course_code: $c, course_name: $c, description: '', icon: '' }", {"c": code})
    unit = await db.query(
        "CREATE unit CONTENT { course_code: $c, module_no: 1, position: 0, title: 'Diodes', topics: ['Zener'], "
        "pages: [{ document_id: 'document:a', document: 'a.pdf', first: 3, last: 7 }] }", {"c": code})
    p = {"c": code, "u": STUDENT, "unit": str(unit[0]["id"])}
    await db.query("CREATE exam CONTENT { course_code: $c, name: 'CAT1', modules: [1, 2] }", p)
    await db.query("CREATE unit_progress CONTENT { course_code: $c, user_id: $u, unit_id: $unit, read_at: time::now() }", p)
    await db.query("CREATE highlight CONTENT { course_code: $c, user_id: $u, document_id: 'document:a', document: 'a.pdf', "
                   "page: 3, text: 'knee', position: { rects: [{ x: 0.1, y: 0.2 }] } }", p)
    await db.query("CREATE study_time CONTENT { course_code: $c, user_id: $u, activity: 'chat', day: '2026-12-24', seconds: 5 }", p)
    return p["unit"]


async def _left(db, code: str) -> dict[str, int]:
    return {t: len(await db.query(f"SELECT id FROM {t} WHERE course_code = $c", {"c": code}) or []) for t in COURSE_TABLES}


@pytest.mark.asyncio
async def test_applies_to_a_database_in_use(fresh):  # noqa: F811
    migrations = load_migrations()
    before = [m for m in migrations if m.version < 8]
    await migrate(fresh, before, dim=DIM)
    await fresh.query("CREATE course CONTENT { course_code: 'OLD1', course_name: 'Old', description: '', icon: '' }")
    assert await migrate(fresh, migrations, dim=DIM) == [m.version for m in migrations[7:]]
    assert [c["course_code"] for c in await fresh.query("SELECT course_code FROM course")] == ["OLD1"]
    await _course(fresh, "NEW1")
    assert set((await _left(fresh, "NEW1")).values()) == {1}


@pytest.mark.asyncio
async def test_defaults_and_nested_values_are_kept(surreal_db):
    await _course(surreal_db, "RM101")
    [unit] = await surreal_db.query("SELECT * FROM unit")
    assert unit["status"] == "draft"
    assert unit["pages"] == [{"document_id": "document:a", "document": "a.pdf", "first": 3, "last": 7}]
    assert (await surreal_db.query("SELECT confirmed FROM exam"))[0]["confirmed"] is False
    assert (await surreal_db.query("SELECT position FROM highlight"))[0]["position"] == {"rects": [{"x": 0.1, "y": 0.2}]}


@pytest.mark.asyncio
@pytest.mark.parametrize("sql", [
    "UPDATE exam SET name = 'CAT3'",
    "UPDATE unit SET status = 'hidden'",
    "UPDATE unit SET pages[0].first = 0",
    "UPDATE study_time SET activity = 'napping'",
    "CREATE exam CONTENT { course_code: 'RM101', name: 'CAT1' }",
    "CREATE study_time CONTENT { course_code: 'RM101', user_id: 'road@test.com', activity: 'chat', day: '2026-12-24' }",
])
async def test_bad_and_duplicate_rows_are_refused(surreal_db, sql):
    await _course(surreal_db, "RM101")
    with pytest.raises(Exception):
        await surreal_db.query(sql)


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["delete_course", "row"])
async def test_course_deletion_leaves_nothing_behind(surreal_db, how):
    await _course(surreal_db, "RM101")
    await _course(surreal_db, "KEEP101")
    if how == "row":
        await surreal_db.query("DELETE course WHERE course_code = 'RM101'")
    else:
        await delete_course("RM101")
    assert set((await _left(surreal_db, "RM101")).values()) == {0}
    assert set((await _left(surreal_db, "KEEP101")).values()) == {1}


@pytest.mark.asyncio
async def test_deleting_a_unit_deletes_its_progress(surreal_db):
    unit = await _course(surreal_db, "RM101")
    await _course(surreal_db, "KEEP101")
    await surreal_db.query("DELETE type::record($id)", {"id": unit})
    assert [r["course_code"] for r in await surreal_db.query("SELECT course_code FROM unit_progress")] == ["KEEP101"]


@pytest.mark.asyncio
async def test_deleting_an_account_deletes_its_roadmap_rows(surreal_db, make_user):
    from server import app
    admin, _ = await make_user("boss@test.com", "admin"), await make_user(STUDENT)
    await _course(surreal_db, "RM101")
    db = await get_db()
    await db.query("CREATE study_clock CONTENT { user_id: $u, counted_until: time::now() }", {"u": STUDENT})
    [uid] = await db.query("SELECT VALUE user_id FROM user WHERE email = $u", {"u": STUDENT})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.delete(f"/admin/users/{uid}", headers=auth_headers(admin))
    assert res.status_code == 200, res.text
    assert await _left(surreal_db, "RM101") == {"unit": 1, "exam": 1, "unit_progress": 0, "highlight": 0, "study_time": 0}
    assert not await surreal_db.query("SELECT id FROM study_clock")
