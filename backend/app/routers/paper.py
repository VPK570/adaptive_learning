import asyncio
import logging
import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.auth import require_role
from app.courses import ensure_course_access
from app.llm_calls import bind_llm_context
from app.paper_export import paper_sections, paper_to_latex, paper_to_pdf
from app.paper_generator import PaperMismatchError, generate_paper
from app.schemas import PaperExportRequest, PaperRequest
from app.validation import MAX_TOPIC_LENGTH, sanitize_text, validate_course_code

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/generate-paper")
async def create_paper(
    body: PaperRequest,
    request: Request,
    user=Depends(require_role("faculty", "admin")),
):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    bind_llm_context(user.get("email"), course_code)
    sanitized_topics = [sanitize_text(t, MAX_TOPIC_LENGTH) for t in body.topics]
    topic_distribution = {
        sanitize_text(topic, MAX_TOPIC_LENGTH): max(0, min(1000, marks))
        for topic, marks in body.topic_distribution.items()
        if marks > 0
    }
    difficulty_distribution = {
        sanitize_text(level, 20): max(0, min(100, pct))
        for level, pct in body.difficulty_distribution.items()
        if pct > 0
    }
    sections = [
        {
            "name": sanitize_text(section.name, MAX_TOPIC_LENGTH),
            "question_type": section.question_type,
            "count": section.count,
            "marks_per_question": section.marks_per_question,
        }
        for section in body.sections
    ]
    query_str = (
        " ".join(sanitized_topics) if sanitized_topics else "overview of the course"
    )

    chunks = await request.app.state.rag.retrieve(
        query=query_str, course_code=course_code, top_k=body.top_k
    )

    if not chunks:
        raise HTTPException(404, "No course content found to generate a paper from.")

    try:
        paper = await generate_paper(
            course_code=course_code,
            total_marks=body.total_marks,
            difficulty=body.difficulty,
            topics=sanitized_topics,
            chunks=chunks,
            sections=sections,
            duration_mins=body.duration_mins,
            bloom_levels=body.bloom_levels,
            topic_distribution=topic_distribution,
            difficulty_distribution=difficulty_distribution,
        )
    except PaperMismatchError as e:
        raise HTTPException(502, f"Generated paper did not match the blueprint: {e}")
    except ValueError as e:  # provider failure: its message is internal
        logger.warning("paper generation failed: %s", e)
        raise HTTPException(502, "Paper generation failed. Please try again.") from e
    return paper


@router.post("/export-paper")
async def export_paper(
    body: PaperExportRequest,
    _=Depends(require_role("faculty", "admin")),
):
    paper = body.paper
    if not paper_sections(paper):
        raise HTTPException(400, "Paper has no sections to export.")
    # The paper comes from the client: only plain characters may reach the header.
    course_code = re.sub(r"[^A-Za-z0-9._-]+", "-", str(paper.get("course_code") or "")).strip("-.")[:50] or "paper"
    filename = f"{course_code}-question-paper"
    if body.format == "latex":
        return Response(
            content=paper_to_latex(paper),
            media_type="application/x-tex",
            headers={"Content-Disposition": f'attachment; filename="{filename}.tex"'},
        )
    return Response(
        content=await asyncio.to_thread(paper_to_pdf, paper),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"'},
    )
