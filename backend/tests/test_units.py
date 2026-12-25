"""Splitting modules into units (#197) and faculty editing them (#198)."""
import httpx
import pytest
import pytest_asyncio

from app.courses import create_course, set_enrollments
from app.roadmap import finish_step
from app.topics import store_curriculum
from app.unit_content import unit_passages
from app.units import _group, _in_study_order, _title
from tests.conftest import auth_headers

ME, OTHER = "me@test.com", "other@test.com"
UNITS = "/courses/A101/units"


def _topic(name, subtopics=(), prerequisites=()):
    return {"topic_name": name, "subtopics": list(subtopics), "prerequisites": list(prerequisites)}


CURRICULUM = {"modules": [
    {"module_no": 1, "title": "Diodes", "assessable": True,
     "topics": [_topic("Junctions"), _topic("Rectifiers"), _topic("Zener diodes"), _topic("Clippers")]},
    {"module_no": 2, "title": "Transistors", "assessable": True, "topics": [_topic("BJT"), _topic("MOSFET")]},
    {"module_no": 3, "title": "Guest lecture", "assessable": False, "topics": []},
], "outcomes": []}


async def _chunks(db, topic, pages, document="Notes.pdf", chars=1500, course="A101"):
    await db.query("INSERT INTO text_chunk $rows", {"rows": [
        {"course_code": course, "source_title": document, "topic": topic, "page": p, "text": "x" * chars,
         "embedding": [0.1] * 1536, "content_type": "text"} for p in pages]})


async def _document(db, key, filename):
    await db.query("CREATE type::record('document', $key) CONTENT $doc", {"key": key, "doc": {
        "course_code": "A101", "filename": filename, "content_hash": key, "doc_type": "material",
        "file_url": f"/pdfs/A101/{key}.pdf"}})


@pytest_asyncio.fixture
async def api(surreal_db, make_user):
    from server import app
    users = {ME: await make_user(ME), OTHER: await make_user(OTHER),
             "prof": await make_user("prof@test.com", "faculty"),
             "stranger": await make_user("stranger@test.com", "faculty"),
             "boss": await make_user("boss@test.com", "admin")}
    await create_course("A101", "A", "d", owner_email="prof@test.com")
    for student in (ME, OTHER):
        await set_enrollments(student, ["A101"], assigned_by="boss@test.com")
    await store_curriculum("A101", CURRICULUM)
    await _document(surreal_db, "notes", "Notes.pdf")
    await _document(surreal_db, "extra", "Extra.pdf")
    await _chunks(surreal_db, "Junctions", [1, 2, 3, 5])             # page 4 is a figure
    await _chunks(surreal_db, "Rectifiers", [5, 6, 7, 8])
    await _chunks(surreal_db, "Zener diodes", [9, 10, 11, 12, 13])
    await _chunks(surreal_db, "Zener diodes", [2], "Extra.pdf")
    await _chunks(surreal_db, "BJT", [20, 21, 40])
    await _chunks(surreal_db, "uncategorized", [50])
    await _chunks(surreal_db, "MOSFET", [1], "Deleted.pdf")          # nothing to open: not readable notes
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as ac:
        async def call(method, url, who="prof", **kw):
            return await ac.request(method, url, headers=auth_headers(users[who]), **kw)

        async def module(no=1, res=None):
            data = (res or await call("GET", UNITS)).json()
            return next(m for m in data["modules"] if m["module_no"] == no)

        async def save(units, no=1):
            fields = ("id", "title", "topics")
            return await call("PUT", f"/courses/A101/modules/{no}/units", json={"units": [
                {**{k: u[k] for k in fields if k in u},
                 "pages": [{k: p[k] for k in ("document", "first", "last")} for p in u["pages"]]} for u in units]})

        async def progress():
            rows = await surreal_db.query("SELECT * FROM unit_progress")
            return {(r["user_id"], r["unit_id"]): [s for s in ("read", "flashcards", "quiz") if r.get(f"{s}_at")]
                    for r in rows}
        call.db, call.module, call.save, call.progress = surreal_db, module, save, progress
        yield call


async def _finish(unit, who=ME, steps=("read", "flashcards", "quiz")):
    for step in steps:
        await finish_step("A101", who, unit["id"], step)


# ── The split ──

def test_study_order_puts_prerequisites_first_and_survives_a_circle():
    def order(*topics):
        return [t["topic_name"] for t in _in_study_order(list(topics))]
    assert order(_topic("a", prerequisites=["c"]), _topic("b"), _topic("c")) == ["b", "c", "a"]
    assert order(_topic("a", prerequisites=["b"]), _topic("b", prerequisites=["a"]), _topic("c")) == ["c", "a", "b"]
    assert order(_topic("a", prerequisites=["another module"]), _topic("b")) == ["a", "b"]


def test_groups_are_small_and_near_the_target():
    assert _group([]) == []
    assert _group([30]) == [1]
    assert _group([4, 4, 4, 4]) == [2, 2]
    assert max(_group([1] * 9)) <= 4
    assert _group([20, 1, 1, 6]) == [1, 3]
    for n in range(1, 30):
        assert sum(_group([1.0 * (i % 7) for i in range(n)])) == n


def test_titles():
    assert _title(["A"]) == "A"
    assert _title(["A", "B", "C"]) == "A, B and C"
    assert _title(["A" * 70, "B" * 70]) == "A" * 70 + " and 1 more topic"
    assert len(_title(["A" * 300])) == 120


@pytest.mark.asyncio
async def test_split_places_every_topic_with_notes_once(api):
    res = await api("POST", f"{UNITS}/split")
    assert res.status_code == 200
    data = res.json()
    placed = [t for m in data["modules"] for u in m["units"] for t in u["topics"]]
    assert placed == ["Junctions", "Rectifiers", "Zener diodes", "BJT"]
    one, two = data["modules"]  # the guest lecture isn't assessed
    assert one["topics_without_notes"] == ["Clippers"] and two["topics_without_notes"] == ["MOSFET"]
    assert all(u["status"] == "draft" for m in data["modules"] for u in m["units"])
    assert data["topic_pages"]["Junctions"] == [{"document": "Notes.pdf", "first": 1, "last": 5}]
    assert [(p["document"], p["first"], p["last"]) for p in two["units"][0]["pages"]] == [
        ("Notes.pdf", 20, 21), ("Notes.pdf", 40, 40)]
    pages = {(p["document"], n) for u in one["units"] for p in u["pages"] for n in range(p["first"], p["last"] + 1)}
    assert pages == {("Notes.pdf", n) for n in range(1, 14)} | {("Extra.pdf", 2)}

    def shape(d):
        return [[{k: v for k, v in u.items() if k != "id"} for u in m["units"]] for m in d["modules"]]
    assert shape((await api("POST", f"{UNITS}/split")).json()) == shape(data)


@pytest.mark.asyncio
async def test_a_chunk_counts_for_every_page_it_covers(api):
    """Slides have little text, so that one chunk holds several of them. Its `page` is only the first."""
    await api.db.query("DELETE text_chunk; DELETE document")
    await _document(api.db, "slides", "Slides.pdf")
    text = "".join(f"[Page {n}]\nSlide {n} says something about MOSFETs. " for n in range(3, 8))
    for page, body in ((3, text + "[Page 8]"), (30, "Starts in the middle of a page. [Page 31]\nAnd goes on.")):
        await api.db.query("INSERT INTO text_chunk $row", {"row": {
            "course_code": "A101", "source_title": "Slides.pdf", "topic": "MOSFET", "page": page, "text": body,
            "embedding": [0.1] * 1536, "content_type": "text"}})
    unit = (await api("POST", f"{UNITS}/split")).json()["modules"][1]["units"][0]
    assert [(p["first"], p["last"]) for p in unit["pages"]] == [(3, 7), (30, 31)]    # nothing is on page 8
    # Faculty leave out the first slides: the chunk still has text for the others.
    part = {"topics": ["MOSFET"], "pages": [{"document_id": "document:slides", "document": "Slides.pdf", "first": 5, "last": 7}]}
    assert [p["page"] for p in await unit_passages("A101", part)] == [3]
    part["pages"][0] |= {"first": 8, "last": 9}
    assert await unit_passages("A101", part) == []


@pytest.mark.asyncio
async def test_splitting_again_leaves_published_units_alone(api):
    await api("POST", f"{UNITS}/split")
    published = (await api.module(res=await api("POST", "/courses/A101/modules/1/publish")))["units"]
    assert {u["status"] for u in published} == {"published"}
    await _chunks(api.db, "Clippers", [30])
    again = (await api.module(res=await api("POST", f"{UNITS}/split")))["units"]
    assert again[:-1] == published
    assert again[-1]["topics"] == ["Clippers"] and again[-1]["status"] == "draft"


# ── Editing ──

@pytest.mark.asyncio
async def test_only_the_courses_staff_can_see_and_change_units(api):
    for who, expected in ((ME, 403), ("stranger", 403), ("prof", 200), ("boss", 200)):
        statuses = [(await api(*call, who=who)).status_code for call in (
            ("POST", f"{UNITS}/split"), ("GET", UNITS), ("POST", "/courses/A101/modules/1/publish"))]
        units = (await api.module())["units"]
        saved = await api("PUT", "/courses/A101/modules/1/units", who, json={"units": [
            {k: u[k] for k in ("id", "title", "topics", "pages")} for u in units]})
        assert [*statuses, saved.status_code] == [expected] * 4, who


@pytest.mark.asyncio
async def test_rename_reorder_and_correct_pages(api):
    await api("POST", f"{UNITS}/split")
    units = (await api.module())["units"]
    assert len(units) >= 2
    units.reverse()
    units[0] |= {"title": "  Zener  ", "pages": [{"document": "Extra.pdf", "first": 1, "last": 4}]}
    saved = (await api.module(res=await api.save(units)))["units"]
    assert [u["id"] for u in saved] == [u["id"] for u in units]
    assert saved[0]["title"] == "Zener"
    assert saved[0]["pages"] == [{"document": "Extra.pdf", "first": 1, "last": 4, "missing": False}]


@pytest.mark.asyncio
async def test_merging_and_splitting_keep_progress(api):
    unit = {"title": "x", "pages": [{"document": "Notes.pdf", "first": 1, "last": 2}]}
    a, b = [{**unit, "topics": ["Junctions", "Rectifiers"]}, {**unit, "topics": ["Zener diodes"]}]
    await api.save([a, b])
    a, b = (await api.module(res=await api("POST", "/courses/A101/modules/1/publish")))["units"]
    await _finish(a)
    await _finish(b, steps=["read"])
    await _finish(a, OTHER, ["read"])
    assert [u["started"] for u in (await api.module())["units"]] == [2, 1]

    # Split a: both halves are as far as a was, and stay published.
    halves = [{**a, "topics": ["Junctions"]}, {**unit, "topics": ["Rectifiers"]}]
    a, new, b = (await api.module(res=await api.save([*halves, b])))["units"]
    assert new["status"] == "published"
    full = ["read", "flashcards", "quiz"]
    assert await api.progress() == {
        (ME, a["id"]): full, (ME, new["id"]): full, (ME, b["id"]): ["read"],
        (OTHER, a["id"]): ["read"], (OTHER, new["id"]): ["read"]}

    # Merge a into b, which is less far: what was finished stays finished.
    merged = {**b, "topics": ["Zener diodes", "Junctions"]}
    assert len((await api.module(res=await api.save([merged, new])))["units"]) == 2
    assert await api.progress() == {
        (ME, b["id"]): full, (ME, new["id"]): full, (OTHER, b["id"]): ["read"], (OTHER, new["id"]): ["read"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("students", [[], [ME]])
async def test_merging_with_little_progress(api, students):
    unit = {"title": "x", "pages": [{"document": "Notes.pdf", "first": 1, "last": 2}]}
    await api.save([{**unit, "topics": ["Junctions", "Rectifiers"]}, {**unit, "topics": ["Zener diodes"]}])
    a, b = (await api.module(res=await api("POST", "/courses/A101/modules/1/publish")))["units"]
    for who in students:
        await _finish(a, who, ["read"])
    assert (await api.save([{**b, "topics": ["Junctions", "Rectifiers", "Zener diodes"]}])).status_code == 200
    assert await api.progress() == {(who, b["id"]): ["read"] for who in students}


@pytest.mark.asyncio
async def test_bad_edits_are_refused(api):
    await api("POST", f"{UNITS}/split")
    units = (await api.module())["units"]
    first, rest = units[0], units[1:]
    pages = [{"document": "Notes.pdf", "first": 1, "last": 2}]

    async def status(*changed):
        return (await api.save(list(changed))).status_code
    assert await status(first) == 409                                                  # topics would be lost
    assert await status(first, *rest, {**first, "id": None}) == 422                    # twice
    assert await status({**first, "topics": [*first["topics"], "BJT"]}, *rest) == 422  # another module's
    assert await status({**first, "id": "unit:gone"}, *rest) == 409
    assert await status({**first, "title": " "}, *rest) == 422
    assert await status({**first, "pages": [{"document": "Gone.pdf", "first": 1, "last": 1}]}, *rest) == 422
    assert await status({**first, "pages": [{"document": "Notes.pdf", "first": 3, "last": 1}]}, *rest) == 422
    assert (await api("PUT", "/courses/A101/modules/9/units", json={"units": []})).status_code == 422
    assert (await api.module())["units"] == units
    # A topic without notes can be given pages by hand.
    assert await status(*units, {"title": "Clippers", "topics": ["Clippers"], "pages": pages}) == 200


@pytest.mark.asyncio
async def test_publishing_needs_pages(api):
    assert (await api("POST", "/courses/A101/modules/1/publish")).status_code == 422  # no units
    await api.save([{"title": "Empty", "topics": ["Junctions"], "pages": []}])
    refused = await api("POST", "/courses/A101/modules/1/publish")
    assert refused.status_code == 422 and "Empty" in refused.json()["detail"]


@pytest.mark.asyncio
async def test_units_outlive_a_changed_syllabus_and_a_deleted_document(api):
    await api("POST", f"{UNITS}/split")
    await api("POST", "/courses/A101/modules/2/publish")
    await store_curriculum("A101", {"modules": CURRICULUM["modules"][:1], "outcomes": []})
    await api.db.query("DELETE document WHERE filename = 'Notes.pdf'")
    module = await api.module(2)
    assert module["title"] == "Not in the syllabus any more"
    assert module["units"][0]["pages"][0]["missing"] is True
