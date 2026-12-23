import asyncio
import copy
import logging
import re
import uuid
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.auth import require_role
from app.courses import course_topics_by_id, ensure_course_access
from app.db import get_db
from app.llm_calls import bind_llm_context
from app.paper_export import paper_sections, paper_to_latex, paper_to_pdf
from app.paper_generator import PaperMismatchError, generate_paper, generate_question
from app.schemas import PaperExportRequest, PaperQuestionEdit, PaperRequest
from app.validation import MAX_TOPIC_LENGTH, sanitize_text, validate_course_code

logger = logging.getLogger(__name__)

router = APIRouter()

_PAPER_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_MAX_OPTION_LENGTH = 1000
_LIST_LIMIT = 50
_WRITE_RETRIES = 3


def _ts(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _sections(paper: Any) -> list:
    sections = paper.get("sections") if isinstance(paper, dict) else None
    return sections if isinstance(sections, list) else []


def _totals(paper: dict) -> tuple[int, int]:
    """(total marks, question count) of a paper, from its questions."""
    marks = count = 0
    for section in _sections(paper):
        for question in section.get("questions") or []:
            count += 1
            try:
                marks += int(question.get("marks") or 0)
            except (TypeError, ValueError):
                pass
    return marks, count


def _paper_title(topics: list[str]) -> str:
    if not topics:
        return "Whole course"
    title = ", ".join(topics[:3])
    if len(topics) > 3:
        title += f" +{len(topics) - 3} more"
    return title[:200]


def _summary(row: dict) -> dict:
    return {
        "paper_id": row.get("paper_id"),
        "course_code": row.get("course_code"),
        "title": row.get("title"),
        "total_marks": row.get("total_marks") or 0,
        "duration_mins": row.get("duration_mins") or 0,
        "question_count": row.get("question_count") or 0,
        "created_at": _ts(row.get("created_at")),
        "updated_at": _ts(row.get("updated_at")),
    }


def _full(row: dict) -> dict:
    return {**_summary(row), "paper": row.get("paper") or {}}


async def _save_paper(user: dict, course_code: str, paper: dict, title: str, spec: dict) -> dict:
    total, count = _totals(paper)
    db = await get_db()
    rows = await db.query(
        "CREATE question_paper CONTENT { paper_id: $pid, course_code: $cc, owner_email: $owner, title: $title, "
        "total_marks: $total, duration_mins: $dur, question_count: $count, paper: $paper, spec: $spec, rev: 0 }",
        {
            "pid": uuid.uuid4().hex, "cc": course_code, "owner": user["email"], "title": title,
            "total": int(paper.get("total_marks") or total), "dur": int(paper.get("duration_mins") or 0),
            "count": count, "paper": paper, "spec": spec,
        },
    ) or []
    return rows[0]


async def _load_owned(paper_id: str, user: dict) -> dict:
    """The saved paper if the caller generated it (404 otherwise, so ids of other people's papers
    are not confirmed) and still has access to its course."""
    if not _PAPER_ID_RE.match(paper_id or ""):
        raise HTTPException(404, "Paper not found")
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM question_paper WHERE paper_id = $pid AND owner_email = $owner LIMIT 1",
        {"pid": paper_id, "owner": user["email"]},
    ) or []
    if not rows:
        raise HTTPException(404, "Paper not found")
    await ensure_course_access(user, rows[0]["course_code"])
    return rows[0]


def _question_at(paper: dict, section_index: int, question_index: int) -> tuple[dict, dict]:
    sections = _sections(paper)
    if not 0 <= section_index < len(sections):
        raise HTTPException(404, "Section not found")
    questions = sections[section_index].get("questions") or []
    if not 0 <= question_index < len(questions) or not isinstance(questions[question_index], dict):
        raise HTTPException(404, "Question not found")
    return sections[section_index], questions[question_index]


async def _update_question(
    paper_id: str, user: dict, section_index: int, question_index: int, change: Callable[[dict], dict],
) -> dict:
    """Replace one question with ``change(old_question)`` and store the paper. Re-reads and
    re-applies on a concurrent write, so edits to other questions are never lost."""
    db = await get_db()
    for _ in range(_WRITE_RETRIES):
        row = await _load_owned(paper_id, user)
        paper = copy.deepcopy(row.get("paper") or {})
        section, question = _question_at(paper, section_index, question_index)
        section["questions"][question_index] = change(question)
        total, count = _totals(paper)
        paper["total_marks"] = total
        updated = await db.query(
            "UPDATE question_paper SET paper = $paper, total_marks = $total, question_count = $count, "
            "rev = rev + 1, updated_at = time::now() WHERE paper_id = $pid AND rev = $rev RETURN AFTER",
            {"paper": paper, "total": total, "count": count, "pid": paper_id, "rev": row.get("rev") or 0},
        ) or []
        if updated:
            return _full(updated[0])
    raise HTTPException(409, "This paper is being changed elsewhere. Reload it and try again.")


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
    # Curriculum picker ids: resolve to this course's topics (400 for any other id). Same-named
    # topics from two modules get the module in their label so the prompt can tell them apart.
    picked = await course_topics_by_id(course_code, [*body.topic_ids, *body.topic_id_distribution])
    label_of = {t["id"]: t["label"] for t in picked}
    for tid in body.topic_ids:
        label = label_of.get(tid.strip())
        if label and label not in sanitized_topics:
            sanitized_topics.append(label)
    for tid, marks in body.topic_id_distribution.items():
        label = label_of.get(tid.strip())
        if label and marks > 0:
            topic_distribution[label] = max(0, min(1000, marks))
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

    # Every generated paper is kept (#170) so it survives leaving the page and can be edited.
    saved = await _save_paper(user, course_code, paper, _paper_title(sanitized_topics), {
        "topics": sanitized_topics, "difficulty": body.difficulty, "top_k": body.top_k,
    })
    return {**paper, **_summary(saved)}


@router.get("/papers")
async def list_papers(
    course: str = Query(..., max_length=64),
    user=Depends(require_role("faculty", "admin")),
):
    """The caller's saved papers for a course, newest first."""
    course_code = validate_course_code(course)
    await ensure_course_access(user, course_code)
    db = await get_db()
    rows = await db.query(
        "SELECT paper_id, course_code, title, total_marks, duration_mins, question_count, created_at, updated_at "
        "FROM question_paper WHERE owner_email = $owner AND course_code = $cc "
        f"ORDER BY created_at DESC LIMIT {_LIST_LIMIT}",
        {"owner": user["email"], "cc": course_code},
    ) or []
    return [_summary(r) for r in rows]


@router.get("/papers/{paper_id}")
async def get_paper(paper_id: str, user=Depends(require_role("faculty", "admin"))):
    return _full(await _load_owned(paper_id, user))


@router.delete("/papers/{paper_id}")
async def delete_paper(paper_id: str, user=Depends(require_role("faculty", "admin"))):
    await _load_owned(paper_id, user)
    db = await get_db()
    await db.query(
        "DELETE question_paper WHERE paper_id = $pid AND owner_email = $owner",
        {"pid": paper_id, "owner": user["email"]},
    )
    return {"status": "deleted", "paper_id": paper_id}


@router.patch("/papers/{paper_id}/sections/{section_index}/questions/{question_index}")
async def edit_question(
    paper_id: str,
    section_index: int,
    question_index: int,
    body: PaperQuestionEdit,
    user=Depends(require_role("faculty", "admin")),
):
    """Hand-edit one question's text, marks, answer or options; returns the stored paper."""
    edit = body.model_dump(exclude_none=True)
    if "question" in edit:
        edit["question"] = edit["question"].strip()
        if not edit["question"]:
            raise HTTPException(400, "Question text cannot be empty.")
    if "answer" in edit:
        edit["answer"] = edit["answer"].strip()
    if "options" in edit:
        edit["options"] = [sanitize_text(o, _MAX_OPTION_LENGTH) for o in edit["options"]]
        if any(not o for o in edit["options"]):
            raise HTTPException(400, "Options cannot be empty.")
        # A section's type never changes after generation, so checking it before the write is safe.
        row = await _load_owned(paper_id, user)
        section, _ = _question_at(row.get("paper") or {}, section_index, question_index)
        if section.get("question_type") == "mcq" and len(edit["options"]) != 4:
            raise HTTPException(422, "A multiple-choice question needs exactly 4 options.")
    if not edit:
        raise HTTPException(400, "Nothing to change.")
    return await _update_question(paper_id, user, section_index, question_index, lambda q: {**q, **edit})


@router.post("/papers/{paper_id}/sections/{section_index}/questions/{question_index}/regenerate")
async def regenerate_question(
    paper_id: str,
    section_index: int,
    question_index: int,
    request: Request,
    user=Depends(require_role("faculty", "admin")),
):
    """Replace one question with a new one of the same section type, marks, Bloom level,
    difficulty and topic; the rest of the paper is untouched. Returns the stored paper."""
    row = await _load_owned(paper_id, user)
    paper = row.get("paper") or {}
    section, old = _question_at(paper, section_index, question_index)
    spec = row.get("spec") if isinstance(row.get("spec"), dict) else {}
    course_code = row["course_code"]
    bind_llm_context(user.get("email"), course_code)

    topic = str(old.get("topic") or ", ".join(spec.get("topics") or []))[:MAX_TOPIC_LENGTH * 3]
    chunks = await request.app.state.rag.retrieve(
        query=topic or str(old.get("question") or "overview of the course"),
        course_code=course_code,
        top_k=int(spec.get("top_k") or 10),
    )
    if not chunks:
        raise HTTPException(404, "No course content found to write a question from.")
    avoid = [
        str(q.get("question") or "")[:300]
        for s in _sections(paper) for q in (s.get("questions") or []) if isinstance(q, dict)
    ][:100]
    try:
        marks = int(old.get("marks") or 1)
    except (TypeError, ValueError):
        marks = 1
    try:
        new = await generate_question(
            course_code=course_code,
            question_type=str(section.get("question_type") or "short_answer"),
            marks=marks,
            taxonomy=str(old.get("taxonomy") or ""),
            difficulty=str(old.get("difficulty") or spec.get("difficulty") or "Medium"),
            topic=topic,
            chunks=chunks,
            avoid=avoid,
        )
    except PaperMismatchError as e:
        raise HTTPException(502, f"Could not write a replacement question: {e}") from e
    except ValueError as e:  # provider failure: its message is internal
        logger.warning("question regeneration failed: %s", e)
        raise HTTPException(502, "Could not write a replacement question. Please try again.") from e

    def replace(current: dict) -> dict:
        # Keep any fields we don't generate (e.g. extra metadata) and the stored topic as is.
        merged = {**current, **new}
        if current.get("topic"):
            merged["topic"] = current["topic"]
        if "options" not in new:
            merged.pop("options", None)
        return merged

    return await _update_question(paper_id, user, section_index, question_index, replace)


@router.post("/export-paper")
async def export_paper(
    body: PaperExportRequest,
    user=Depends(require_role("faculty", "admin")),
):
    if body.paper_id:
        paper = (await _load_owned(body.paper_id, user)).get("paper") or {}
    elif body.paper is not None:
        paper = body.paper
    else:
        raise HTTPException(400, "Give a paper_id or a paper to export.")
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
