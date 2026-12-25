import logging
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from app.auth import require_role
from app.courses import ensure_course_access
from app.item_reports import dismiss_reports, my_reports, report_item, reported_items
from app.llm_calls import bind_llm_context
from app.module_test import course_tests, summary
from app.roadmap import StepLockedError, finish_step, get_exams, get_roadmap, published_units, require_step, set_exam
from app.routers.quiz import start_skip_quiz, start_unit_quiz
from app.schemas import CardRating, ExamPortions, ItemReport, ModuleUnits, NextLap, UnitItemEdit
from app.script import module_tests
from app.script_review import open_rechecks
from app.unit_cards import get_cards, next_lap, rate_card
from app.unit_content import (
    ContentError,
    delete_item,
    edit_item,
    faculty_content,
    load_unit,
    queue_content,
    queue_missing,
    remake_item,
    unit_items,
    waiting,
)
from app.unit_personal import queue_personal
from app.units import UnitConflictError, UnitError, faculty_units, publish_module, save_module, split_course
from app.validation import sanitize_text, validate_course_code

logger = logging.getLogger(__name__)

router = APIRouter()
student = require_role("student")
staff = require_role("faculty", "admin")


async def _course(course_code: str, user: dict) -> str:
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return course_code


async def _units(course_code: str) -> dict:
    """The units, with how far the test of each module is."""
    units, tests = await faculty_units(course_code), await course_tests(course_code)
    published, rechecks = await published_units(course_code), await open_rechecks(course_code, tests)
    for module in units["modules"]:
        no = module["module_no"]
        module["test"] = summary(tests.get(no), [u for u in published if u["module_no"] == no])
        module["test"]["rechecks"] = rechecks.get(no, 0)
    return units


async def _changed(course_code: str, change, user: dict) -> dict:
    """Await a change to the units and answer with all of them. Units that are published now get their
    cards and quiz made in the background."""
    try:
        await change
    except UnitConflictError as e:
        raise HTTPException(409, str(e)) from e
    except UnitError as e:
        raise HTTPException(422, str(e)) from e
    await queue_missing(course_code, user["email"])
    return await _units(course_code)


@router.get("/courses/{course_code}/units")
async def list_units(course_code: str, user: dict = Depends(staff)):
    return await _units(await _course(course_code, user))


@router.post("/courses/{course_code}/units/split")
async def split_units(course_code: str, user: dict = Depends(staff)):
    course_code = await _course(course_code, user)
    return await _changed(course_code, split_course(course_code), user)


@router.put("/courses/{course_code}/modules/{module_no}/units")
async def save_units(course_code: str, module_no: int, body: ModuleUnits, user: dict = Depends(staff)):
    course_code = await _course(course_code, user)
    wanted = [u.model_dump() for u in body.units]
    for u in wanted:
        u["title"] = sanitize_text(u["title"], 120)
        if not u["title"]:
            raise HTTPException(422, "Every unit needs a name")
    return await _changed(course_code, save_module(course_code, module_no, wanted), user)


@router.post("/courses/{course_code}/modules/{module_no}/publish")
async def publish_units(course_code: str, module_no: int, user: dict = Depends(staff)):
    course_code = await _course(course_code, user)
    return await _changed(course_code, publish_module(course_code, module_no), user)


# ── Cards and quiz of a unit, for faculty ──

async def _content(course_code: str, unit_id: str, user: dict, change=None) -> dict:
    """The unit's cards and questions, after `change` (a function of the course code and the unit)."""
    course_code = await _course(course_code, user)
    unit = await load_unit(course_code, unit_id)
    if unit is None:
        raise HTTPException(404, "Unit not found")
    try:
        if change:
            await change(course_code, unit)
    except LookupError:
        raise HTTPException(404, "This card or question no longer exists") from None
    except ContentError as e:
        raise HTTPException(422, str(e)) from e
    return await faculty_content(unit)


@router.get("/courses/{course_code}/units/{unit_id}/content")
async def unit_content(course_code: str, unit_id: str, user: dict = Depends(staff)):
    return await _content(course_code, unit_id, user)


@router.post("/courses/{course_code}/units/{unit_id}/content", status_code=202)
async def make_unit_content(course_code: str, unit_id: str, user: dict = Depends(staff)):
    async def change(code, unit):
        if unit["status"] != "published":
            raise ContentError("Publish the unit first. Its cards and quiz are made then.")
        await queue_content(code, [str(unit["id"])], user["email"])
    return await _content(course_code, unit_id, user, change)


@router.put("/courses/{course_code}/units/{unit_id}/items/{item_id}")
async def change_unit_item(course_code: str, unit_id: str, item_id: str, body: UnitItemEdit,
                           user: dict = Depends(staff)):
    return await _content(course_code, unit_id, user,
                          lambda _, unit: edit_item(str(unit["id"]), item_id, body.model_dump()))


@router.delete("/courses/{course_code}/units/{unit_id}/items/{item_id}")
async def remove_unit_item(course_code: str, unit_id: str, item_id: str, user: dict = Depends(staff)):
    return await _content(course_code, unit_id, user, lambda _, unit: delete_item(str(unit["id"]), item_id))


@router.post("/courses/{course_code}/units/{unit_id}/items/{item_id}/remake")
async def remake_unit_item(course_code: str, unit_id: str, item_id: str, user: dict = Depends(staff)):
    async def change(code, unit):
        bind_llm_context(user["email"], code)
        try:
            await remake_item(code, unit, item_id)
        except ContentError:
            raise
        except ValueError as e:  # the provider failed; its message is not for people
            logger.warning("remaking %s failed: %s", item_id, e)
            raise HTTPException(502, "The AI service didn't answer. Please try again.") from e
    return await _content(course_code, unit_id, user, change)


# ── Reports ──

@router.get("/courses/{course_code}/reports")
async def list_reports(course_code: str, user: dict = Depends(staff)):
    return await reported_items(await _course(course_code, user))


@router.post("/courses/{course_code}/reports/{item_id}/dismiss")
async def dismiss_item_reports(course_code: str, item_id: str, user: dict = Depends(staff)):
    course_code = await _course(course_code, user)
    await dismiss_reports(course_code, item_id)
    return await reported_items(course_code)


@router.get("/courses/{course_code}/reports/mine")
async def list_my_reports(course_code: str, user: dict = Depends(student)):
    return await my_reports(await _course(course_code, user), user["email"])


@router.post("/courses/{course_code}/items/{item_id}/report")
async def report(course_code: str, item_id: str, body: ItemReport, user: dict = Depends(student)):
    course_code = await _course(course_code, user)
    if body.reason == "other" and not body.note.strip():
        raise HTTPException(422, "Write a few words about what is wrong")
    try:
        return {"status": await report_item(course_code, user["email"], item_id, body.reason, body.note)}
    except LookupError:
        raise HTTPException(404, "You can only report cards and questions you were given") from None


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


async def _roadmap(course_code: str, user_email: str) -> dict:
    out, tests = await get_roadmap(course_code, user_email), await module_tests(course_code, user_email)
    return {**out, "modules": [{**m, "test": tests.get(m["module_no"])} for m in out["modules"]]}


@router.get("/courses/{course_code}/roadmap")
async def roadmap(course_code: str, user: dict = Depends(require_role("student"))):
    return await _roadmap(await _course(course_code, user), user["email"])


async def _step(work):
    """Await something a student does in a unit, with the errors of locked and unknown units."""
    try:
        return await work
    except LookupError:
        raise HTTPException(404, "Unit not found") from None
    except StepLockedError as e:
        raise HTTPException(403, str(e)) from e


@router.post("/courses/{course_code}/units/{unit_id}/read")
async def done_reading(course_code: str, unit_id: str, user: dict = Depends(student)):
    course_code = await _course(course_code, user)
    reward = await _step(finish_step(course_code, user["email"], unit_id, "read"))
    return {**await _roadmap(course_code, user["email"]), "step_reward": reward}


@router.get("/courses/{course_code}/units/{unit_id}/flashcards")
async def unit_flashcards(course_code: str, unit_id: str, after: BackgroundTasks, user: dict = Depends(student)):
    course_code = await _course(course_code, user)
    cards = await _step(get_cards(course_code, user["email"], unit_id))
    # Too late for these cards if it wasn't asked for before, but in time for the quiz (#211).
    after.add_task(queue_personal, course_code, user["email"], unit_id)
    return cards


@router.post("/courses/{course_code}/units/{unit_id}/flashcards/rate")
async def rate_unit_card(course_code: str, unit_id: str, body: CardRating, user: dict = Depends(student)):
    course_code = await _course(course_code, user)
    return await _step(rate_card(course_code, user, unit_id, body.lap, body.position, body.known, body.latency_ms,
                                 (body.item_id, body.rev)))


@router.post("/courses/{course_code}/units/{unit_id}/flashcards/next")
async def next_unit_cards(course_code: str, unit_id: str, body: NextLap, user: dict = Depends(student)):
    course_code = await _course(course_code, user)
    return await _step(next_lap(course_code, user["email"], unit_id, body.after, body.redo))


async def _start_quiz(course_code: str, unit_id: str, user: dict, start) -> dict:
    """`start` makes or picks up the quiz from the unit's questions, once there are any."""
    questions = await unit_items(unit_id, "question")
    if not questions:
        return await waiting(course_code, unit_id)
    unit = await load_unit(course_code, unit_id)
    return {"status": "ready", **await _step(start(user["email"], course_code, unit_id, unit["title"], questions))}


@router.post("/courses/{course_code}/units/{unit_id}/quiz")
async def unit_quiz(course_code: str, unit_id: str, user: dict = Depends(student)):
    course_code = await _course(course_code, user)
    await _step(require_step(course_code, user["email"], unit_id, "quiz"))
    return await _start_quiz(course_code, unit_id, user, start_unit_quiz)


@router.post("/courses/{course_code}/units/{unit_id}/skip")
async def skip_quiz(course_code: str, unit_id: str, user: dict = Depends(student)):
    """"I already know this": the quiz that can skip the unit."""
    course_code = await _course(course_code, user)
    # Reading is open whenever skipping is; start_skip_quiz checks the rest.
    await _step(require_step(course_code, user["email"], unit_id, "read"))
    return await _start_quiz(course_code, unit_id, user, start_skip_quiz)
