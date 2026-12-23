"""Question papers: malformed model output, hostile content in exports."""
import copy
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.paper_export import paper_to_latex, paper_to_pdf
from app.paper_generator import PaperMismatchError, generate_paper, match_option, validate_paper
from tests.test_paper_export import SECTIONS, _paper


def _with(path, value):
    paper = copy.deepcopy(_paper())
    target = paper
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return paper


Q1 = ("sections", 0, "questions", 0)


@pytest.mark.parametrize("paper", [
    None, [], "paper",
    _with(("sections",), None),
    _with(("sections",), "AB"),
    _with(("sections", 0), "Section A"),
    _with(("sections", 0, "questions"), {"a": 1}),
    _with(Q1, "What?"),
    _with((*Q1, "question"), None),
    _with((*Q1, "question"), {"text": "x"}),
    _with((*Q1, "answer"), None),
    _with((*Q1, "marks"), "two"),
    _with((*Q1, "marks"), float("inf")),
    _with((*Q1, "options"), ["a", "b", "c", None]),
    _with((*Q1, "options"), ["same", "same", "c", "d"]),
    _with((*Q1, "answer"), "cubic"),
    _with(("sections", 1, "questions", 0, "question"), "what is O(n)  & why?"),
])
def test_malformed_papers_are_rejected_not_crashed_on(paper):
    with pytest.raises(PaperMismatchError):
        validate_paper(paper, SECTIONS)


def test_harmless_variations_are_normalised():
    paper = _with((*Q1, "marks"), "2")
    paper["sections"][0]["questions"][0]["answer"] = "A"
    validate_paper(paper, SECTIONS)
    question = paper["sections"][0]["questions"][0]
    assert question["marks"] == 2 and question["answer"] == "A) linear"


@pytest.mark.parametrize("answer,expected", [
    ("linear", "linear"), ("a) Linear", "linear"), ("(B)", "constant"), ("Option C", "quadratic"), ("e", None),
    ("cubic", None),
])
def test_match_option(answer, expected):
    assert match_option(answer, ["linear", "constant", "quadratic", "none"]) == expected


async def _generate(replies):
    call = AsyncMock(side_effect=replies)
    with patch("app.paper_generator.client.chat_with_schema", new=call):
        return await generate_paper("CS401", 7, "Easy", [], [{"text": "no page or title"}], SECTIONS), call


@pytest.mark.asyncio
async def test_generation_retries_after_an_unparseable_reply():
    paper, call = await _generate([ValueError("chat_with_schema: LLM returned unparseable JSON"), _paper()])
    assert paper["total_marks"] == 7 and call.await_count == 2


@pytest.mark.asyncio
async def test_provider_outage_is_not_retried_again():
    from app.provider_router import ProviderTransientError
    with pytest.raises(ProviderTransientError):
        await _generate([ProviderTransientError("503"), AssertionError("second call")])


@pytest.mark.asyncio
async def test_generation_gives_up_with_a_mismatch():
    with pytest.raises(PaperMismatchError):
        await _generate([ValueError("unparseable"), {"sections": ["x", "y"]}])


HOSTILE = {
    "course_code": "CS\r\nX-Evil: 1\"é",
    "total_marks": r"\input{/etc/passwd}",
    "duration_mins": "<b>90",
    "sections": [
        "not a section",
        {"name": None, "questions": None},
        {"name": "A\n\nB", "questions": [
            "not a question",
            {"question": 42, "marks": "</i><font", "options": "abcd", "answer": None},
            {"question": "[x] a < b &\n\ny ≤ z \x00\ud800", "marks": r"\write18{id}", "options": ["A) one", "B) two"],
             "answer": "<img src='file:///etc/passwd'/>"},
        ]},
    ],
}


def test_exports_survive_and_neutralise_hostile_papers():
    latex = paper_to_latex(HOSTILE)
    latex.encode("utf-8")
    for command in (r"\input", r"\write18", "\x00"):
        assert command not in latex
    assert r"\item {}[x] a < b \&\newline y \ensuremath{\leq} z" in latex
    assert r"\item {}one" in latex  # the export adds its own A), B)
    assert paper_to_pdf(HOSTILE).startswith(b"%PDF")


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt", ["pdf", "latex"])
async def test_export_endpoint_filename_and_shape(surreal_db, fmt):
    from tests.test_learning_data import api_client

    async with api_client("faculty@test.com", "faculty") as ac:
        ok = await ac.post("/export-paper", content=json.dumps({"format": fmt, "paper": HOSTILE}),
                           headers={"content-type": "application/json"})
        empty = await ac.post("/export-paper", json={"format": fmt, "paper": {"sections": ["x"]}})
    assert ok.status_code == 200, ok.text
    assert 'filename="CS-X-Evil-1-question-paper.' in ok.headers["content-disposition"]
    assert "x-evil" not in ok.headers
    assert empty.status_code == 400
    assert isinstance(ok, httpx.Response)
