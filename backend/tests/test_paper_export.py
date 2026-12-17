import pytest
from pydantic import ValidationError

from app.paper_export import paper_to_latex, paper_to_pdf
from app.paper_generator import validate_paper
from app.schemas import PaperRequest

SECTIONS = [
    {"name": "Section A", "question_type": "mcq", "count": 1, "marks_per_question": 2},
    {"name": "Section B", "question_type": "short_answer", "count": 1, "marks_per_question": 5},
]


def _paper():
    return {
        "course_code": "CS401",
        "total_marks": 7,
        "duration_mins": 90,
        "sections": [
            {
                "name": "Section A",
                "question_type": "mcq",
                "questions": [
                    {
                        "question": "What is O(n) & why?",
                        "options": ["A) linear", "B) constant", "C) quadratic", "D) none"],
                        "answer": "A) linear",
                        "marks": 2,
                        "taxonomy": "Understand",
                    }
                ],
            },
            {
                "name": "Section B",
                "question_type": "short_answer",
                "questions": [
                    {
                        "question": "Explain a stack.",
                        "answer": "LIFO structure with push/pop.",
                        "marks": 5,
                        "taxonomy": "Apply",
                    }
                ],
            },
        ],
    }


def test_validate_paper_matches_blueprint():
    validate_paper(_paper(), SECTIONS)

    bad = _paper()
    bad["sections"][0]["questions"].append(dict(bad["sections"][0]["questions"][0]))
    with pytest.raises(ValueError, match="expected 1 questions"):
        validate_paper(bad, SECTIONS)


def test_paper_request_derives_and_checks_total_marks():
    body = PaperRequest(course_code="CS401", sections=SECTIONS)
    assert body.total_marks == 7

    with pytest.raises(ValidationError, match="does not match sections"):
        PaperRequest(course_code="CS401", total_marks=100, sections=SECTIONS)


def test_exports_include_questions_answers_and_escape():
    latex = paper_to_latex(_paper())
    assert r"\section*{Answer Key}" in latex
    assert r"\&" in latex
    assert "LIFO structure" in latex

    pdf = paper_to_pdf(_paper())
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 1000
