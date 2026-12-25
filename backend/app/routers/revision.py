"""Revision for students: what went wrong in a module (#219), practising it again, the notes on it (#220), and
how far each subject is (#221).

Every route on a module checks its lock on the server, in the function it calls (`revision.open_module`)."""
from fastapi import APIRouter, Depends, HTTPException

from app.auth import require_role
from app.courses import ensure_course_access, get_visible_courses
from app.goals import subject_goals
from app.revision import module_revision, revision_overview
from app.revision_notes import ask_for_notes, get_notes
from app.revision_practice import RoundChangedError, answer, current_round, open_round, rate, start_round
from app.roadmap import StepLockedError
from app.schemas import RevisionAnswer, RevisionRating, RevisionStart
from app.validation import validate_course_code

router = APIRouter()
student = require_role("student")
REVISION = "/courses/{course_code}/modules/{module_no}/revision"


async def _course(course_code: str, user: dict) -> str:
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return course_code


async def _open(work):
    try:
        return await work
    except LookupError:
        raise HTTPException(404, "There is nothing to revise here") from None
    except StepLockedError as e:
        raise HTTPException(403, str(e)) from e
    except RoundChangedError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/students/me/goals")
async def my_goals(user: dict = Depends(student)):
    return {"subjects": await subject_goals(user)}


@router.get("/students/me/revision")
async def my_revision(user: dict = Depends(student)):
    return {"subjects": await revision_overview(await get_visible_courses(user), user["email"])}


@router.get(REVISION)
async def get_module_revision(course_code: str, module_no: int, user: dict = Depends(student)):
    course_code = await _course(course_code, user)
    shown = await _open(module_revision(course_code, module_no, user["email"]))
    return {**shown, "round": await _open(open_round(course_code, module_no, user["email"]))}


@router.get(REVISION + "/practice")
async def get_practice(course_code: str, module_no: int, user: dict = Depends(student)):
    return {"round": await _open(current_round(await _course(course_code, user), module_no, user["email"]))}


@router.post(REVISION + "/practice")
async def start_practice(course_code: str, module_no: int, body: RevisionStart, user: dict = Depends(student)):
    return {"round": await _open(start_round(await _course(course_code, user), module_no, user["email"], body.keys))}


@router.post(REVISION + "/practice/answer")
async def answer_practice(course_code: str, module_no: int, body: RevisionAnswer, user: dict = Depends(student)):
    return await _practised(answer(await _course(course_code, user), module_no, user, body.round, body.position, body.version,
                                   body.choice, body.text, body.latency_ms))


@router.post(REVISION + "/practice/rate")
async def rate_practice(course_code: str, module_no: int, body: RevisionRating, user: dict = Depends(student)):
    return await _practised(rate(await _course(course_code, user), module_no, user, body.round, body.position, body.known, body.points))


async def _practised(work) -> dict:
    done = await _open(work)
    return {"rewards": done.pop("rewards"), "round": done}


@router.get(REVISION + "/notes")
async def get_revision_notes(course_code: str, module_no: int, user: dict = Depends(student)):
    return await _open(get_notes(await _course(course_code, user), module_no, user["email"]))


@router.post(REVISION + "/notes", status_code=202)
async def write_revision_notes(course_code: str, module_no: int, user: dict = Depends(student)):
    return await _open(ask_for_notes(await _course(course_code, user), module_no, user["email"]))
