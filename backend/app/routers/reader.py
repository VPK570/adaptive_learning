from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from app.auth import get_current_user_from_request, require_role
from app.courses import ensure_course_access
from app.reader import (
    MAX_HIGHLIGHTS_PER_COURSE,
    HighlightLimitError,
    add_highlight,
    delete_highlight,
    get_unit,
    list_highlights,
)
from app.roadmap import StepLockedError, require_step
from app.schemas import HighlightCreate
from app.unit_personal import queue_personal
from app.validation import MAX_PASSAGE_LENGTH, sanitize_text, strip_invisible, validate_course_code

router = APIRouter()


@router.get("/courses/{course_code}/units/{unit_id}")
async def unit(course_code: str, unit_id: str, after: BackgroundTasks, user: dict = Depends(get_current_user_from_request)):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    found = await get_unit(course_code, unit_id, drafts=user.get("role") != "student")
    if not found:
        raise HTTPException(404, "Unit not found")
    if user.get("role") != "student":
        return {**found, "read": False}
    try:
        state = await require_step(course_code, user["email"], found["id"], "read")
    except StepLockedError as e:
        raise HTTPException(403, str(e)) from e
    except LookupError:
        raise HTTPException(404, "Unit not found") from None
    # While they read, the background worker adapts the cards and quiz to them (#211).
    after.add_task(queue_personal, course_code, user["email"], found["id"])
    return {**found, "read": state == "done"}


@router.get("/students/me/highlights")
async def my_highlights(course_code: str, user: dict = Depends(require_role("student"))):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await list_highlights(user["email"], course_code)


@router.post("/students/me/highlights", status_code=201)
async def save_highlight(body: HighlightCreate, user: dict = Depends(require_role("student"))):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    # Half an emoji (an unpaired surrogate) can't be stored.
    text = body.text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    text = sanitize_text(strip_invisible(text), MAX_PASSAGE_LENGTH)
    if not text:
        raise HTTPException(422, "The highlight has no text")
    try:
        saved = await add_highlight(user["email"], course_code, body.document, body.page, text,
                                    [list(r) for r in body.rects])
    except HighlightLimitError:
        raise HTTPException(409, f"You can keep up to {MAX_HIGHLIGHTS_PER_COURSE} highlights per course. "
                                 "Delete some first.") from None
    if saved is None:
        raise HTTPException(404, "Document not found")
    return saved


@router.delete("/students/me/highlights/{highlight_id}")
async def remove_highlight(highlight_id: str, user: dict = Depends(require_role("student"))):
    if not await delete_highlight(user["email"], highlight_id):
        raise HTTPException(404, "Highlight not found")
    return {"status": "deleted"}
