"""#105: deterministic modules -> topics extraction, CO mapping, draft review, one curriculum per course."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

import server  # noqa: F401  (import before any event loop exists; it installs the worker loop)
from app import curriculum_extract as ce
from app.syllabus_parser import parse_syllabus, split_module_topics

FIXTURE = (Path(__file__).parent / "fixtures" / "syllabus_layout.txt").read_text()

EXPECTED_MODULES = [
    (1, "Hydrologic Cycle", 6, True),
    (2, "Surface Runoff and Drainage Design", 8, True),
    (3, "Groundwater", 7, True),
    (4, "Contemporary Issues", 2, False),
]
EXPECTED_TOPICS = {
    1: [
        ("Rainfall Measurement", ["Rain gauges", "Radar", "Satellite"]),
        ("Evaporation and transpiration", []),
        ("Infiltration indices", []),
        ("Water budget equation", []),
    ],
    2: [
        ("Hydrographs", []),
        ("Unit hydrograph theory", []),
        ("Applications of hydrographs", ["Flood routing", "Reservoir routing", "Channel routing"]),
        ("Culvert Design", ["Inlet control and outlet control"]),
        ("Open channel drainage", []),
    ],
    3: [
        ("Aquifer properties", []),
        ("Darcy law", []),
        ("Steady flow to wells", ["confined", "unconfined"]),
        ("Well interference", []),
    ],
    4: [],
}


def _topics(module):
    return [(t["topic_name"], t["subtopics"]) for t in module["topics"]]


# ── Parser ──────────────────────────────────────────────────────────────────

def test_parse_fixture_exact():
    p = parse_syllabus(FIXTURE)
    assert p is not None
    assert (p.course_code, p.course_title, p.prerequisite) == ("BXYZ101", "Applied Hydrology", "Fluid Mechanics")
    assert p.ltpc == {"L": 3, "T": 0, "P": 0, "C": 3}
    assert [(m.module_no, m.title, m.hours, m.assessable) for m in p.modules] == EXPECTED_MODULES
    assert p.outcomes == [
        {"co_no": 1, "text": "Explain the components of the hydrologic cycle and rainfall measurement."},
        {"co_no": 2, "text": "Design urban drainage channels and culverts using hydrographs."},
        {"co_no": 3, "text": "Estimate groundwater flow to wells in confined aquifers."},
    ]
    assert p.objectives == ["Introduce the hydrologic cycle and its measurement.",
                            "Teach design of drainage structures."]
    assert p.total_lecture_hours == 23 and p.total_lab_hours == 6
    assert p.text_books == ['A Author, "Hydrology Basics", Example Press, 2nd Edition, 2020']
    assert p.reference_books == ['B Writer, "Groundwater Handbook", Sample Publishers, 3rd Edition, 2019']
    assert p.experiments == [
        {"no": 1, "text": "Measurement of infiltration rate using double ring", "hours": 2},
        {"no": 2, "text": "Pumping test analysis for confined aquifer", "hours": 4},
    ]
    for m in p.modules:
        cands, unsure = split_module_topics(m.body) if m.assessable else ([], [])
        assert [(c.topic_name, c.subtopics) for c in cands] == EXPECTED_TOPICS[m.module_no]
        assert unsure == []
        for c in cands:
            assert c.source_quote and ce.is_grounded(c.source_quote, m.body)


def test_wrapped_title_plain_text_layout():
    """pypdf-style text: the title wraps onto the next line, which carries the hours."""
    text = (
        "Module:1 Hydrologic Cycle 6 hours\nEvaporation, Infiltration.\n"
        "Module:2 Surface Runoff and\nDrainage Design 8 hours\nUnit hydrograph theory, Culvert design.\n"
    )
    p = parse_syllabus(text)
    assert [(m.module_no, m.title, m.hours) for m in p.modules] == [
        (1, "Hydrologic Cycle", 6), (2, "Surface Runoff and Drainage Design", 8)]
    assert p.modules[1].body == "Unit hydrograph theory, Culvert design."


def test_wrapped_title_layout_does_not_leak_into_previous_module():
    p = parse_syllabus(FIXTURE)
    assert "Surface Runoff" not in p.modules[0].body
    assert "Drainage Design" not in p.modules[1].body


def test_unrecognised_layout_returns_none():
    assert parse_syllabus("Week 1: Intro to hydrology\nWeek 2: Rainfall") is None


# ── Draft building ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_build_draft_rules_path_and_non_assessable(surreal_db):
    draft = await ce.build_draft(FIXTURE)
    assert draft["method"] == "rules"
    assert [(m["module_no"], m["title"], m["hours"], m["assessable"]) for m in draft["modules"]] == EXPECTED_MODULES
    for m in draft["modules"]:
        assert _topics(m) == EXPECTED_TOPICS[m["module_no"]]
    guest = draft["modules"][3]
    assert guest["assessable"] is False and guest["topics"] == []
    # Every CO maps only to assessable modules, and its topics lie in those modules.
    for o in draft["outcomes"]:
        assert 4 not in o["module_nos"]
        names = {t["topic_name"]: m["module_no"] for m in draft["modules"] for t in m["topics"]}
        assert all(names[n] in o["module_nos"] for n in o["topic_names"])
    assert "bloom_level" not in json.dumps(draft)


@pytest.mark.asyncio
async def test_co_mapping_lexical_when_embeddings_uninformative(surreal_db):
    """Stubbed embeddings are constant, so the lexical half decides: each CO lands on its module."""
    draft = await ce.build_draft(FIXTURE, use_cache=False)
    by_co = {o["co_no"]: o for o in draft["outcomes"]}
    assert 1 in by_co[1]["module_nos"]
    assert 2 in by_co[2]["module_nos"]
    assert 3 in by_co[3]["module_nos"]
    assert by_co[3]["evidence"]["modules"][0]["module_no"] == 3


@pytest.mark.asyncio
async def test_same_input_twice_gives_identical_draft(surreal_db, monkeypatch):
    first = await ce.build_draft(FIXTURE)
    # Even if the embedding provider now answers differently, the cached draft wins.
    from app.provider_router import router
    monkeypatch.setattr(router, "embed_text_batch",
                        AsyncMock(side_effect=lambda texts: [[float(i % 7) + 0.5] * 1536 for i in range(len(texts))]))
    second = await ce.build_draft(FIXTURE)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    # Without the cache the pure pipeline is also repeatable for fixed embeddings.
    a = await ce.build_draft(FIXTURE, use_cache=False)
    b = await ce.build_draft(FIXTURE, use_cache=False)
    assert a == b


def test_cache_key_ignores_whitespace_noise():
    assert ce.cache_key(FIXTURE) == ce.cache_key(FIXTURE + "\n\n")
    assert ce.cache_key(FIXTURE) != ce.cache_key(FIXTURE.replace("Darcy law", "Darcy's law"))


def test_dangling_prereq_dropped():
    payload = {
        "modules": [{"module_no": 1, "title": "M", "hours": 2, "assessable": True, "topics": [
            {"topic_name": "Darcy law", "source_quote": "Darcy law"},
            {"topic_name": "Well interference", "source_quote": "Well interference",
             "prerequisites": ["darcy LAW", "Quantum gravity"]},
            {"topic_name": "darcy law", "source_quote": "dup"},
        ]}],
        "outcomes": [{"co_no": 1, "text": "x", "module_nos": [1, 9], "topic_names": ["Ghost", "Darcy law"]}],
    }
    out, issues = ce.validate_payload(payload)
    topics = out["modules"][0]["topics"]
    assert [t["topic_name"] for t in topics] == ["Darcy law", "Well interference"]
    assert topics[1]["prerequisites"] == ["Darcy law"]
    assert any("Quantum gravity" in i for i in issues)
    assert any("Duplicate" in i for i in issues)
    assert out["outcomes"][0]["module_nos"] == [1]
    assert out["outcomes"][0]["topic_names"] == ["Darcy law"]


@pytest.mark.asyncio
async def test_fallback_path_is_marked_and_grounded(surreal_db):
    text = "Week 1: Rainfall and runoff basics.\nWeek 2: Groundwater wells and pumping.\nOutcome: estimate runoff."
    reply = json.dumps({
        "course_code": "", "course_title": "Hydro",
        "outcomes": [{"co_no": 1, "text": "estimate runoff"}],
        "modules": [
            {"module_no": 1, "title": "Week 1", "hours": None, "topics": [
                {"topic_name": "Rainfall and runoff", "source_quote": "Rainfall and runoff basics"},
                {"topic_name": "Quantum hydrology", "source_quote": "entangled aquifers"},
            ]},
            {"module_no": 2, "title": "Week 2", "hours": 3, "topics": [
                {"topic_name": "Groundwater wells", "source_quote": "Groundwater wells and pumping",
                 "prerequisites": ["Rainfall and runoff", "Nonexistent topic"]},
            ]},
        ],
    })
    chat = AsyncMock(return_value=reply)
    with patch("app.provider_router.router.chat", new=chat):
        draft = await ce.build_draft(text, use_cache=False)
    assert draft["method"] == "llm_fallback"
    assert any("Review carefully" in w for w in draft["warnings"])
    names = [t["topic_name"] for m in draft["modules"] for t in m["topics"]]
    assert names == ["Rainfall and runoff", "Groundwater wells"]  # ungrounded topic dropped
    assert draft["modules"][1]["topics"][0]["prerequisites"] == ["Rainfall and runoff"]
    kwargs = chat.call_args.kwargs
    assert kwargs["temperature"] == 0.0 and kwargs["seed"] == ce.LLM_SEED


@pytest.mark.asyncio
async def test_fallback_failure_raises(surreal_db):
    with patch("app.provider_router.router.chat", new=AsyncMock(return_value="not json")):
        with pytest.raises(ce.CurriculumExtractionError):
            await ce.build_draft("Week 1: something unstructured", use_cache=False)


@pytest.mark.asyncio
async def test_ingest_extraction_failure_raises_and_stores_nothing(surreal_db, tmp_path):
    from app.curriculum import CurriculumManager
    pdf = tmp_path / "s.pdf"
    pdf.write_bytes(b"%PDF-1.4 fail-105")
    pages = [SimpleNamespace(page_num=1, text="Week 1: unstructured")]
    with patch("app.pdf_extractor.extract_all_pages", new=AsyncMock(return_value=pages)), \
         patch("app.curriculum_extract._pdftotext_layout", return_value=""), \
         patch("app.provider_router.router.chat", new=AsyncMock(return_value="{}")):
        with pytest.raises(ce.CurriculumExtractionError):
            await CurriculumManager().ingest_curriculum("FAIL105", "Syl", str(pdf))
    assert not await surreal_db.query("SELECT id FROM curriculum_chunk WHERE course_code = 'FAIL105'")
    assert not await surreal_db.query("SELECT id FROM curriculum_draft WHERE course_code = 'FAIL105'")


# ── API: one curriculum per course, draft review, read access ──────────────

FACULTY = {"email": "fac105@test.com", "role": "faculty", "is_active": True}
OTHER_FACULTY = {"email": "other105@test.com", "role": "faculty", "is_active": True}
STUDENT = {"email": "stu105@test.com", "role": "student", "is_active": True}
OUTSIDER = {"email": "out105@test.com", "role": "student", "is_active": True}
USERS = {u["email"]: u for u in (FACULTY, OTHER_FACULTY, STUDENT, OUTSIDER)}
COURSE = "HYD105"


def _headers(user):
    from app.auth import create_access_token
    return {"Authorization": f"Bearer {create_access_token({'sub': user['email'], 'role': user['role']})}"}


@pytest.fixture
def api():
    """Factory for an ASGI client; each ``async with api()`` opens a fresh one."""
    from app.curriculum import CurriculumManager
    from server import app
    app.state.curriculum = CurriculumManager()
    with patch("server.get_user_cached", new=AsyncMock(side_effect=lambda email: USERS.get(email))):
        yield lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _setup_course(db):
    from app.courses import create_course
    await create_course(COURSE, "Hydrology", "d", owner_email=FACULTY["email"])
    await db.query("CREATE enrollment CONTENT { student_id: $s, course_code: $c }",
                   {"s": STUDENT["email"], "c": COURSE})


async def _ingest(tmp_path, name=b"v1"):
    from app.curriculum import CurriculumManager
    pdf = tmp_path / f"syl-{name.decode()}.pdf"
    pdf.write_bytes(b"%PDF-1.4 " + name)
    pages = [SimpleNamespace(page_num=1, text=FIXTURE)]
    with patch("app.pdf_extractor.extract_all_pages", new=AsyncMock(return_value=pages)), \
         patch("app.curriculum_extract._pdftotext_layout", return_value=FIXTURE):
        return await CurriculumManager().ingest_curriculum(COURSE, "Syllabus", str(pdf))


@pytest.mark.asyncio
async def test_second_upload_409_and_put_replaces(surreal_db, tmp_path, api):
    await _setup_course(surreal_db)
    await _ingest(tmp_path)
    files = {"file": ("syl.pdf", b"%PDF-1.4 new", "application/pdf")}
    with patch("app.routers.ingestion.validate_pdf_bytes"), \
         patch("app.routers.ingestion.record_task", new=AsyncMock()), \
         patch("app.routers.ingestion.ingest_curriculum_task") as task, \
         patch("app.routers.ingestion.settings.STORAGE_DIR", str(tmp_path)):
        async with api() as ac:
            r = await ac.post("/curriculum", data={"course_code": COURSE}, files=files, headers=_headers(FACULTY))
            assert r.status_code == 409
            assert r.json() == {"detail": "course already has a curriculum", "replace_endpoint": "PUT /curriculum"}
            task.apply_async.assert_not_called()
            r = await ac.put("/curriculum", data={"course_code": COURSE}, files=files, headers=_headers(FACULTY))
            assert r.status_code == 200
            assert task.apply_async.call_args.kwargs["kwargs"]["replace"] is True
            r = await ac.put("/curriculum", data={"course_code": COURSE}, files=files,
                             headers=_headers(OTHER_FACULTY))
            assert r.status_code == 403


@pytest.mark.asyncio
async def test_replace_ingest_swaps_document_and_pending_draft(surreal_db, tmp_path):
    await _setup_course(surreal_db)
    first = await _ingest(tmp_path, b"v1")
    from app.curriculum import CurriculumManager
    pdf = tmp_path / "v2.pdf"
    pdf.write_bytes(b"%PDF-1.4 v2")
    pages = [SimpleNamespace(page_num=1, text=FIXTURE)]
    with patch("app.pdf_extractor.extract_all_pages", new=AsyncMock(return_value=pages)), \
         patch("app.curriculum_extract._pdftotext_layout", return_value=FIXTURE):
        second = await CurriculumManager().ingest_curriculum(COURSE, "Syllabus v2", str(pdf), replace=True)
    docs = await surreal_db.query("SELECT filename FROM document WHERE course_code = $c", {"c": COURSE})
    assert [d["filename"] for d in docs] == ["Syllabus v2"]
    drafts = await surreal_db.query("SELECT draft_id, payload FROM curriculum_draft WHERE course_code = $c",
                                    {"c": COURSE})
    assert [d["draft_id"] for d in drafts] == [second["draft_id"]] != [first["draft_id"]]


@pytest.mark.asyncio
async def test_draft_approve_then_reject_keeps_live_tree(surreal_db, tmp_path, api):
    await _setup_course(surreal_db)
    result = await _ingest(tmp_path)
    assert result["status"] == "success" and result["method"] == "rules"
    async with api() as ac:
        # Nothing is live before approval, and students cannot see the draft.
        r = await ac.get(f"/courses/{COURSE}/curriculum", headers=_headers(STUDENT))
        assert r.status_code == 200 and r.json()["has_curriculum"] is False
        r = await ac.get("/curriculum/draft", params={"course_code": COURSE}, headers=_headers(STUDENT))
        assert r.status_code == 403
        r = await ac.get("/curriculum/draft", params={"course_code": COURSE}, headers=_headers(OTHER_FACULTY))
        assert r.status_code == 403

        r = await ac.get("/curriculum/draft", params={"course_code": COURSE}, headers=_headers(FACULTY))
        assert r.status_code == 200
        draft = r.json()
        payload = draft["payload"]
        # Faculty edit: rename a topic and remap CO3 to module 3 only.
        payload["modules"][2]["topics"][1]["topic_name"] = "Darcy's law"
        for o in payload["outcomes"]:
            if o["co_no"] == 3:
                o["module_nos"], o["topic_names"] = [3], ["Darcy's law"]
        r = await ac.post("/curriculum/approve", json={"draft_id": draft["draft_id"], "payload": payload},
                          headers=_headers(FACULTY))
        assert r.status_code == 200, r.text
        assert r.json()["topics"] == 13

        r = await ac.get(f"/courses/{COURSE}/curriculum", headers=_headers(STUDENT))
        live = r.json()
        assert [(m["module_no"], m["title"], m["hours"]) for m in live["modules"]] == [
            (no, t, h) for no, t, h, _ in EXPECTED_MODULES]
        assert [t["topic_name"] for t in live["modules"][2]["topics"]][1] == "Darcy's law"
        co3 = next(o for o in live["outcomes"] if o["co_no"] == 3)
        assert co3["module_nos"] == [3] and co3["topic_names"] == ["Darcy's law"]
        assert all("bloom_level" not in t for m in live["modules"] for t in m["topics"])
        r = await ac.get(f"/courses/{COURSE}/curriculum", headers=_headers(OUTSIDER))
        assert r.status_code == 403

        # A new upload makes a new draft; rejecting it leaves the live tree as approved.
        live_before = live
    await _ingest(tmp_path, b"v2")
    async with api() as ac:
        r = await ac.get("/curriculum/draft", params={"course_code": COURSE}, headers=_headers(FACULTY))
        new_id = r.json()["draft_id"]
        r = await ac.post("/curriculum/reject", json={"draft_id": new_id}, headers=_headers(FACULTY))
        assert r.status_code == 200
        r = await ac.get("/curriculum/draft", params={"course_code": COURSE}, headers=_headers(FACULTY))
        assert r.status_code == 200 and r.json() is None
        r = await ac.get(f"/courses/{COURSE}/curriculum", headers=_headers(STUDENT))
        assert r.json() == live_before
        # Rejected/approved drafts cannot be approved again.
        r = await ac.post("/curriculum/approve", json={"draft_id": new_id}, headers=_headers(FACULTY))
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_topic_coverage_still_works_after_approval(surreal_db, tmp_path):
    from app.curriculum import CurriculumManager
    from app.topics import get_course_topics, get_topic_coverage
    await _setup_course(surreal_db)
    result = await _ingest(tmp_path)
    await CurriculumManager().approve_draft(COURSE, result["draft_id"])
    topics = await get_course_topics(COURSE)
    assert topics[0]["module_no"] == 1 and topics[0]["source_quote"]
    cov = await get_topic_coverage(COURSE)
    assert cov["total_topics"] == 13 and cov["missing"] == 13
    assert cov["topics"][0]["module_no"] == 1
