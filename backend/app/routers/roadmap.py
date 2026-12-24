from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from app.auth import require_role
from app.courses import ensure_course_access
from app.roadmap import StepLockedError, finish_step, get_exams, get_roadmap, set_exam
from app.schemas import ExamPortions, ModuleUnits
from app.units import UnitConflictError, UnitError, faculty_units, publish_module, save_module, split_course
from app.validation import sanitize_text, validate_course_code

router = APIRouter()
staff = require_role("faculty", "admin")


async def _course(course_code: str, user: dict) -> str:
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return course_code


async def _changed(course_code: str, change) -> dict:
    """Await a change to the units and answer with all of them."""
    try:
        await change
    except UnitConflictError as e:
        raise HTTPException(409, str(e)) from e
    except UnitError as e:
        raise HTTPException(422, str(e)) from e
    return await faculty_units(course_code)


@router.get("/courses/{course_code}/units")
async def list_units(course_code: str, user: dict = Depends(staff)):
    return await faculty_units(await _course(course_code, user))


@router.post("/courses/{course_code}/units/split")
async def split_units(course_code: str, user: dict = Depends(staff)):
    course_code = await _course(course_code, user)
    return await _changed(course_code, split_course(course_code))


@router.put("/courses/{course_code}/modules/{module_no}/units")
async def save_units(course_code: str, module_no: int, body: ModuleUnits, user: dict = Depends(staff)):
    course_code = await _course(course_code, user)
    wanted = [u.model_dump() for u in body.units]
    for u in wanted:
        u["title"] = sanitize_text(u["title"], 120)
        if not u["title"]:
            raise HTTPException(422, "Every unit needs a name")
    return await _changed(course_code, save_module(course_code, module_no, wanted))


@router.post("/courses/{course_code}/modules/{module_no}/publish")
async def publish_units(course_code: str, module_no: int, user: dict = Depends(staff)):
    course_code = await _course(course_code, user)
    return await _changed(course_code, publish_module(course_code, module_no))


@router.get("/courses/{course_code}/exams")
async def list_exams(course_code: str, user: dict = Depends(staff)):
    return await get_exams(await _course(course_code, user))


@router.put("/courses/{course_code}/exams/{name}")
async def save_exam(course_code: str, name: Literal["CAT1", "CAT2", "FAT"], body: ExamPortions,
                    user: dict = Depends(staff)):
    course_code = await _course(course_code, user)
    try:
        await set_exam(course_code, name, body.modules, body.confirmed)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return await get_exams(course_code)


@router.get("/courses/{course_code}/roadmap")
async def roadmap(course_code: str, user: dict = Depends(require_role("student"))):
    return await get_roadmap(await _course(course_code, user), user["email"])


@router.post("/courses/{course_code}/units/{unit_id}/read")
async def done_reading(course_code: str, unit_id: str, user: dict = Depends(require_role("student"))):
    course_code = await _course(course_code, user)
    try:
        await finish_step(course_code, user["email"], unit_id, "read")
    except LookupError:
        raise HTTPException(404, "Unit not found") from None
    except StepLockedError as e:
        raise HTTPException(403, str(e)) from e
    return await get_roadmap(course_code, user["email"])
