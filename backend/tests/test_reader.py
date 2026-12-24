"""PDF reader: a unit's pages (#194) and private highlights (#196)."""
import httpx
import pytest
import pytest_asyncio

from app import reader
from app.courses import create_course, set_enrollments
from app.validation import MAX_PASSAGE_LENGTH
from tests.conftest import auth_headers

ME, OTHER, OUTSIDER = "me@test.com", "other@test.com", "outsider@test.com"
HIGHLIGHTS = "/students/me/highlights"


async def _document(db, key: str, filename: str, course: str = "A101", **extra):
    await db.query("CREATE type::record('document', $key) CONTENT $doc", {"key": key, "doc": {
        "course_code": course, "filename": filename, "content_hash": key, "doc_type": "material",
        "file_url": f"/pdfs/{course}/{key}.pdf", **extra}})


async def _unit(db, key: str, pages: list[dict], course: str = "A101", status: str = "published"):
    await db.query("CREATE type::record('unit', $key) CONTENT $unit", {"key": key, "unit": {
        "course_code": course, "module_no": 1, "position": 1, "title": "Diodes", "pages": pages, "status": status}})


@pytest_asyncio.fixture
async def api(surreal_db, make_user):
    from server import app
    prof = await make_user("prof@test.com", "faculty")
    users = {ME: await make_user(ME), OTHER: await make_user(OTHER), OUTSIDER: await make_user(OUTSIDER), "prof": prof}
    await create_course("A101", "A", "d", owner_email=prof["email"])
    await create_course("B101", "B", "d", owner_email=prof["email"])
    for student in (ME, OTHER):
        await set_enrollments(student, ["A101"], assigned_by="boss@test.com")
    await _document(surreal_db, "notes1", "Notes 1.pdf")
    await _document(surreal_db, "notes2", "Notes 2.pdf")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as ac:
        async def call(method, url, who=ME, **kw):
            return await ac.request(method, url, headers=auth_headers(users[who]), **kw)
        call.db = surreal_db
        yield call


def _highlight(**change) -> dict:
    return {"course_code": "A101", "document": "Notes 1.pdf", "page": 3, "text": "A diode conducts one way.",
            "rects": [[0.1, 0.2, 0.5, 0.02]], **change}


@pytest.mark.asyncio
async def test_a_unit_lists_only_its_own_pages(api):
    await _unit(api.db, "u1", [
        {"document_id": "document:notes1", "document": "Notes 1.pdf", "first": 4, "last": 9},
        {"document_id": "document:gone", "document": "Notes 2.pdf", "first": 1, "last": 2},     # uploaded again: new id
        {"document_id": "document:gone", "document": "Deleted.pdf", "first": 1, "last": 2},
    ])
    res = await api("GET", "/courses/A101/units/unit:u1")
    assert res.status_code == 200
    assert res.json() == {"id": "unit:u1", "title": "Diodes", "module_no": 1, "read": False, "pages": [
        {"document": "Notes 1.pdf", "file_url": "/pdfs/A101/notes1.pdf", "first": 4, "last": 9},
        {"document": "Notes 2.pdf", "file_url": "/pdfs/A101/notes2.pdf", "first": 1, "last": 2},
    ]}


@pytest.mark.asyncio
async def test_units_are_hidden_from_outsiders_and_drafts_from_students(api):
    pages = [{"document_id": "document:notes1", "document": "Notes 1.pdf", "first": 1, "last": 2}]
    await _unit(api.db, "live", pages)
    await _unit(api.db, "draft", pages, status="draft")
    await _unit(api.db, "elsewhere", pages, course="B101")
    status = {}
    for who, unit in ((OUTSIDER, "live"), (ME, "draft"), (ME, "elsewhere"), (ME, "no-such"), ("prof", "draft")):
        status[who, unit] = (await api("GET", f"/courses/A101/units/{unit}", who)).status_code
    assert status == {(OUTSIDER, "live"): 403, (ME, "draft"): 404, (ME, "elsewhere"): 404, (ME, "no-such"): 404,
                      ("prof", "draft"): 200}


@pytest.mark.asyncio
async def test_a_pdf_needs_enrolment(api, tmp_path, monkeypatch):
    import server
    (tmp_path / "A101").mkdir()
    (tmp_path / "A101" / "notes1.pdf").write_bytes(b"%PDF-1.4 0123456789")
    monkeypatch.setattr(server, "_pdfs_dir", tmp_path)
    assert (await api("GET", "/pdfs/A101/notes1.pdf", OUTSIDER)).status_code == 403
    # The reader loads long documents in parts.
    part = await api("GET", "/pdfs/A101/notes1.pdf")
    assert part.status_code == 200 and part.headers["accept-ranges"] == "bytes"


@pytest.mark.asyncio
async def test_highlights_come_back_and_are_private(api):
    made = await api("POST", HIGHLIGHTS, json=_highlight())
    assert made.status_code == 201
    saved = made.json()
    assert (await api("POST", HIGHLIGHTS, json=_highlight())).json() == saved  # the same one is kept once
    listed = (await api("GET", HIGHLIGHTS, params={"course_code": "A101"})).json()
    assert listed == [saved]
    assert saved["text"] == "A diode conducts one way." and saved["rects"] == [[0.1, 0.2, 0.5, 0.02]]

    assert (await api("GET", HIGHLIGHTS, OTHER, params={"course_code": "A101"})).json() == []
    assert (await api("DELETE", f"{HIGHLIGHTS}/{saved['id']}", OTHER)).status_code == 404
    assert len((await api("GET", HIGHLIGHTS, params={"course_code": "A101"})).json()) == 1

    assert (await api("DELETE", f"{HIGHLIGHTS}/{saved['id']}")).status_code == 200
    assert (await api("DELETE", f"{HIGHLIGHTS}/{saved['id']}")).status_code == 404
    assert (await api("GET", HIGHLIGHTS, params={"course_code": "A101"})).json() == []


@pytest.mark.asyncio
async def test_highlights_are_checked(api, monkeypatch):
    async def post(who=ME, **change):
        return (await api("POST", HIGHLIGHTS, who, json=_highlight(**change))).status_code

    assert await post(OUTSIDER) == 403
    assert await post("prof") == 403
    assert (await api("GET", HIGHLIGHTS, OUTSIDER, params={"course_code": "A101"})).status_code == 403
    assert await post(document="Someone else's.pdf") == 404
    assert await post(page=0) == 422
    assert await post(text="x" * (MAX_PASSAGE_LENGTH + 1)) == 422
    assert await post(text=" \u200b ") == 422
    assert await post(rects=[]) == 422
    assert await post(rects=[[0.1, 0.2, 0.5]]) == 422
    assert await post(rects=[[0.1, 0.2, 1.5, 0.1]]) == 422
    assert await post(rects=[[0.1, 0.2, 0.5, 0.1]] * 101) == 422
    monkeypatch.setattr(reader, "MAX_HIGHLIGHTS_PER_COURSE", 1)
    assert await post() == 201
    assert await post(page=4) == 409
