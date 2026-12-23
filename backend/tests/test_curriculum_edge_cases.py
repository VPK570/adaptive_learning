"""Syllabus layouts, malformed drafts and curriculum storage edge cases."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app import curriculum_extract as ce
from app import topics as topics_mod
from app.curriculum import CurriculumManager
from app.syllabus_parser import parse_syllabus, split_module_topics

ROMAN = """Course Outcomes
CO1: Explain diode behaviour near
CO2 laser cavities
CO2: Design amplifiers
UNIT-I  Semiconductor Diodes (9 Hours)
PN junction, Zener diode.
UNIT - II : Transistors [8 hrs]
BJT biasing, FET biasing.
UNIT IX
Oscillators 7 hours
Wien bridge oscillator.
Unit X-ray methods are not covered.
REFERENCES
1. Sedra and Smith
"""


def test_roman_units_co_labels_and_bracketed_hours():
    p = parse_syllabus(ROMAN)
    assert [(m.module_no, m.title, m.hours) for m in p.modules] == [
        (1, "Semiconductor Diodes", 9), (2, "Transistors", 8), (9, "Oscillators", 7)]
    assert "X-ray methods" in p.modules[2].body
    assert p.outcomes == [{"co_no": 1, "text": "Explain diode behaviour near CO2 laser cavities"},
                          {"co_no": 2, "text": "Design amplifiers"}]
    assert p.reference_books == ["Sedra and Smith"]


def test_dash_between_number_and_title():
    assert parse_syllabus("Module 1 - Signals 5 hours\nFourier series.").modules[0].title == "Signals"


MODULE = "Module:1 Diodes 3 hours\nZener diode.\n"
TWO_COS = [{"co_no": 1, "text": "Explain diode behaviour"}, {"co_no": 2, "text": "Design single stage amplifiers"}]


@pytest.mark.parametrize("outcomes", [
    # pdftotext -layout: the level sits on the first line of a wrapped cell
    "Course Outcomes\nCO No.   Statement                    Bloom's Level\n"
    "CO1      Explain diode behaviour      L2\nCO2      Design single stage          L6\n         amplifiers\n",
    "Course Outcomes:\nCO | Description | Level\n| CO1 | Explain diode behaviour | K2 |\n"
    "| CO2 | Design single stage amplifiers | K2, K6 |\n",
    # pypdf: columns collapse to one space
    "Course Outcomes (COs)\nCO Statement Bloom's Level\nCO1 Explain diode behaviour Understand\n"
    "CO2 Design single stage amplifiers L6\n",
    "Course Outcomes: At the end of the course the student will be able to\n"
    "C101.1 Explain diode behaviour\nC101.2 Design single stage amplifiers\n",
    "Course Outcomes: CO1: Explain diode behaviour\nCO2: Design single stage amplifiers\n",
], ids=["layout-table", "piped-table", "plain-table", "course-numbered", "same-line"])
def test_outcome_layouts(outcomes):
    p = parse_syllabus(outcomes + MODULE)
    assert p.outcomes == TWO_COS
    assert p.warnings == []


def test_outcome_text_that_ends_like_a_level_is_kept():
    p = parse_syllabus("Course Outcomes\nCO1: Explain cache levels L1 and L2\n" + MODULE)
    assert p.outcomes == [{"co_no": 1, "text": "Explain cache levels L1 and L2"}]


def test_unreadable_outcomes_are_reported():
    p = parse_syllabus("Course Outcomes\nStudents explain diodes.\n" + MODULE)
    assert p.outcomes == []
    assert any("none could be read" in w for w in p.warnings)


def _topics(body):
    module = parse_syllabus("Module:1 Diodes 3 hours\n" + body).modules[0]
    return [t.topic_name for t in split_module_topics(module.body)[0]]


def test_topics_split_across_lines():
    assert _topics("PN junction, Zener\ndiode, small-\nsignal models, ampli-\nfiers and\noscillators\n") == [
        "PN junction", "Zener diode", "Small-signal models", "Amplifiers and oscillators"]


@pytest.mark.parametrize("body", [
    "- Zener diode\n- Photo diode\n  basics\n- Varactor\n",
    "\u2022 Zener diode\n\u2022 Photo diode\nbasics\n\u2022 Varactor\n",
    "1. Zener diode\n2. Photo diode\nbasics\n3. Varactor\n",
], ids=["dashes", "bullets", "numbers"])
def test_listed_topics(body):
    assert _topics(body) == ["Zener diode", "Photo diode basics", "Varactor"]


def test_unit_numbers_as_words_and_combined():
    p = parse_syllabus("UNIT ONE Diodes\nZener diode.\nUnit II / III: Transistors 9 hours\nBJT biasing.\n"
                       "UNIT IV - I/O Systems\nPolling.\n")
    assert [(m.module_no, m.title, m.hours) for m in p.modules] == [
        (1, "Diodes", None), (2, "Transistors", 9), (4, "I/O Systems", None)]
    assert p.warnings == ["Module 2 covers several units in the syllabus (II/ III): split it if they should be separate."]


@pytest.mark.asyncio
async def test_syllabus_without_module_headings_needs_review():
    text = "Syllabus\n1. Semiconductor Diodes (9 hours)\nPN junction, Zener diode.\n"
    reply = ('{"modules": [{"module_no": 1, "title": "Semiconductor Diodes", "topics": '
             '[{"topic_name": "Zener diode", "source_quote": "Zener diode"}]}], "outcomes": []}')
    with patch("app.provider_router.router.chat", new=AsyncMock(return_value=reply)), \
         patch.object(ce, "map_outcomes", new=AsyncMock(return_value=False)):
        draft = await ce.build_draft(text, use_cache=False)
    assert draft["method"] == "llm_fallback"
    assert any("Review carefully" in w for w in draft["warnings"])


@pytest.mark.asyncio
async def test_repeated_module_number_with_run_on_text(surreal_db):
    """The run-on piece was looked up in the first module with that number, which lacks it."""
    run_on = " ".join(f"word{i}" for i in range(25))
    text = f"Module:1 Diodes 3 hours\nZener diode.\nModule:1 Filters 3 hours\n{run_on}."
    reply = '{"topics": [{"topic_name": "Word zero", "source_quote": "word0 word1"}]}'
    with patch("app.provider_router.router.chat", new=AsyncMock(return_value=reply)):
        draft = await ce.build_draft(text)
    assert [m["module_no"] for m in draft["modules"]] == [1, 2]
    assert [t["topic_name"] for t in draft["modules"][1]["topics"]] == ["Word zero"]


@pytest.mark.asyncio
async def test_fallback_accepts_loosely_typed_numbers():
    reply = ('{"modules": [{"module_no": "Unit 2", "title": "Diodes", "topics": '
             '[{"topic_name": "Zener diode", "source_quote": "Zener diode", "subtopics": "Breakdown"}]}],'
             ' "outcomes": [{"co_no": "CO1", "text": "Explain diodes"}]}')
    with patch("app.provider_router.router.chat", new=AsyncMock(return_value=reply)):
        _, modules, outcomes = await ce._fallback_modules("Zener diode and breakdown")
    assert modules[0]["module_no"] == 2
    assert modules[0]["topics"][0]["subtopics"] == ["Breakdown"]
    assert outcomes == [{"co_no": 1, "text": "Explain diodes"}]


@pytest.mark.parametrize("payload", [
    {}, {"modules": 5, "outcomes": "x", "warnings": 1},
    {"modules": [{"module_no": {}, "hours": float("inf"), "topics": 3}, None, "x"]},
    {"modules": [{"topics": [{"topic_name": "A", "prerequisites": 4, "subtopics": {"a": 1}}]}],
     "outcomes": [{"co_no": [], "text": "t", "module_nos": 3, "topic_names": 7}, {"text": "u", "module_nos": ["\u00b2"]}]},
])
def test_malformed_faculty_payload_is_normalised(payload):
    out, _ = ce.validate_payload(payload)
    assert isinstance(out["modules"], list) and isinstance(out["warnings"], list)


def test_circular_prerequisites_are_dropped_and_reported():
    payload = {"modules": [{"module_no": 1, "title": "M", "topics": [
        {"topic_name": "Alpha", "prerequisites": ["Beta"]}, {"topic_name": "Beta", "prerequisites": ["Alpha"]}]}]}
    out, issues = ce.validate_payload(payload)
    assert [t["prerequisites"] for t in out["modules"][0]["topics"]] == [[], ["Alpha"]]
    assert any("circular" in i for i in issues)


# ── Storage ────────────────────────────────────────────────────────────────

def _payload(*names):
    payload, _ = ce.validate_payload({"modules": [
        {"module_no": 1, "title": "M", "topics": [{"topic_name": n} for n in names]}]})
    return payload


@pytest.mark.asyncio
async def test_failed_store_is_reported_and_keeps_the_live_tree(surreal_db):
    """Same number of topics before and after, which the old count check took for success."""
    from app.courses import TransactionError

    await topics_mod.store_curriculum("CUR1", _payload("Old one", "Old two"))
    bad = _payload("New one", "New two")
    bad["modules"][0]["topics"][1]["topic_name"] = "New one"  # breaks the unique (course, topic) index
    with pytest.raises(TransactionError):
        await topics_mod.store_curriculum("CUR1", bad)
    assert [t["topic_name"] for t in await topics_mod.get_course_topics("CUR1")] == ["Old one", "Old two"]


@pytest.mark.asyncio
async def test_same_pdf_can_be_material_and_curriculum(surreal_db, tmp_path):
    from app.rag import calculate_file_hash

    pdf = tmp_path / "syl.pdf"
    pdf.write_bytes(b"%PDF-1.4 both")
    await surreal_db.query(
        "CREATE document CONTENT { course_code: 'BOTH1', filename: 'Syl', content_hash: $h, doc_type: 'material' }",
        {"h": calculate_file_hash(str(pdf))})
    pages = [SimpleNamespace(page_num=1, text="[Page 1]\nZener diode"), SimpleNamespace(page_num=2, text="[Page 2]\n")]
    with patch("app.pdf_extractor.extract_all_pages", new=AsyncMock(return_value=pages)), \
         patch("app.curriculum_extract._pdftotext_layout", return_value="Module:1 Diodes 3 hours\nZener diode."):
        result = await CurriculumManager().ingest_curriculum("BOTH1", "Syl", str(pdf))
    assert result["status"] == "success"
    assert result["chunks_ingested"] == 1, "a blank page is not a chunk"
    docs = await surreal_db.query("SELECT doc_type FROM document WHERE course_code = 'BOTH1'")
    assert sorted(d["doc_type"] for d in docs) == ["curriculum", "material"]


# ── Section classification ─────────────────────────────────────────────────

SECTIONS = [SimpleNamespace(heading=h, text=t, page_start=1, page_end=1)
            for h, t in (("Sockets", "about UDP"), ("Particles", "It is available everywhere."), ("Labs", "x"))]


async def _classify(reply):
    course_topics = [{"topic_name": "TCP", "subtopics": []}, {"topic_name": "Operational amplifiers", "subtopics": []}]
    with patch.object(topics_mod, "get_course_topics", new=AsyncMock(return_value=course_topics)), \
         patch("app.provider_router.router.chat_with_schema", new=AsyncMock(return_value=reply)):
        return await topics_mod.classify_sections_llm(SECTIONS, "C")


@pytest.mark.asyncio
async def test_malformed_classifications_are_skipped():
    out = await _classify({"classifications": [
        {"idx": 0, "topic": "UDP"}, {"topic": "TCP"}, {"idx": 99, "topic": "TCP"}, "junk",
        {"idx": 1, "topic": None}, {"idx": 2, "topic": "operational amplifier"}]})
    assert [(c["idx"], c["topic"]) for c in out] == [
        (0, "uncategorized"), (1, "uncategorized"), (2, "Operational amplifiers")]
    assert topics_mod.resolve_topic_boundaries(SECTIONS, out)


@pytest.mark.asyncio
async def test_failed_llm_classification_reports_none_so_embeddings_are_tried():
    assert await _classify({"classifications": []}) is None


@pytest.mark.asyncio
async def test_keyword_fallback_matches_whole_words():
    out = await topics_mod.classify_sections_fallback(SECTIONS, "C")
    assert [c["topic"] for c in out] == ["Introduction", "Section 2", "Lab Work"]


def test_split_region_keeps_its_page():
    sec = SimpleNamespace(heading="H", text="[Page 3]\na\n\n[Page 4]\nb\n\nc", page_start=3, page_end=4)
    regions = topics_mod.resolve_topic_boundaries([sec], [{"idx": 0, "topic": "T", "split_at_paragraph": 2}])
    assert [(r["topic"], r["page_start"]) for r in regions] == [("T", 3), ("uncategorized", 4)]
