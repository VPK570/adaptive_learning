"""The test at the end of a module: making and publishing it (#212), and taking it (#213), its
report card (#216), and what faculty do with the scripts (#217, #218)."""
import logging

from fastapi import APIRouter, Depends, HTTPException

from app.auth import require_role
from app.courses import ensure_course_access
from app.llm_calls import bind_llm_context
from app.module_test import (
    cancel_question,
    correct_key,
    delete_question,
    edit_question,
    faculty_test,
    publish_test,
    queue_test,
    remake_question,
)
from app.report_card import report_card
from app.roadmap import StepLockedError
from app.schemas import RecheckRequest, ScriptMarks, TestAnswers, TestKey, TestQuestionEdit
from app.script import ScriptClosedError, open_test, save_answers, start_test, submit_test
from app.script_review import RecheckError, ask_recheck, list_scripts, read_script, set_marks
from app.unit_content import ContentError
from app.validation import validate_course_code

logger = logging.getLogger(__name__)

router = APIRouter()
student = require_role("student")
staff = require_role("faculty", "admin")
TEST = "/courses/{course_code}/modules/{module_no}/test"


async def _course(course_code: str, user: dict) -> str:
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return course_code


# ── The paper, for faculty ──

async def _paper(course_code: str, module_no: int, user: dict, change=None, *args) -> dict:
    """The paper with its answers, after `change` (a function of the course code, the module and `args`)."""
    course_code = await _course(course_code, user)
    try:
        if change:
            await change(course_code, module_no, *args)
    except LookupError:
        raise HTTPException(404, "This question no longer exists") from None
    except ContentError as e:
        raise HTTPException(422, str(e)) from e
    return await faculty_test(course_code, module_no)


@router.get(TEST + "/paper")
async def test_paper(course_code: str, module_no: int, user: dict = Depends(staff)):
    return await _paper(course_code, module_no, user)


@router.post(TEST + "/paper", status_code=202)
async def make_test_paper(course_code: str, module_no: int, user: dict = Depends(staff)):
    return await _paper(course_code, module_no, user, queue_test, user["email"])


@router.post(TEST + "/paper/publish")
async def publish_test_paper(course_code: str, module_no: int, user: dict = Depends(staff)):
    return await _paper(course_code, module_no, user, publish_test, True)


@router.post(TEST + "/paper/unpublish")
async def unpublish_test_paper(course_code: str, module_no: int, user: dict = Depends(staff)):
    return await _paper(course_code, module_no, user, publish_test, False)


QUESTION = TEST + "/paper/questions/{question_id}"


@router.put(QUESTION)
async def change_question(course_code: str, module_no: int, question_id: str, body: TestQuestionEdit,
                          user: dict = Depends(staff)):
    return await _paper(course_code, module_no, user, edit_question, question_id, body.model_dump())


@router.delete(QUESTION)
async def remove_question(course_code: str, module_no: int, question_id: str, user: dict = Depends(staff)):
    return await _paper(course_code, module_no, user, delete_question, question_id)


@router.post(QUESTION + "/remake")
async def replace_question(course_code: str, module_no: int, question_id: str, user: dict = Depends(staff)):
    async def change(code: str, no: int) -> None:
        bind_llm_context(user["email"], code)
        try:
            await remake_question(code, no, question_id)
        except ContentError:
            raise
        except ValueError as e:  # the provider failed; its message is not for people
            logger.warning("remaking test question %s failed: %s", question_id, e)
            raise HTTPException(502, "The AI service didn't answer. Please try again.") from e
    return await _paper(course_code, module_no, user, change)


@router.post(QUESTION + "/key")
async def change_key(course_code: str, module_no: int, question_id: str, body: TestKey, user: dict = Depends(staff)):
    return await _paper(course_code, module_no, user, correct_key, question_id, body.correct_index)


@router.post(QUESTION + "/cancel")
async def call_off_question(course_code: str, module_no: int, question_id: str, user: dict = Depends(staff)):
    return await _paper(course_code, module_no, user, cancel_question, question_id)


# ── Taking it, for students ──

async def _taking(work):
    try:
        return await work
    except LookupError:
        raise HTTPException(404, "This module has no test") from None
    except StepLockedError as e:
        raise HTTPException(403, str(e)) from e
    except ScriptClosedError as e:
        raise HTTPException(409, str(e)) from e
    except RecheckError as e:
        raise HTTPException(422, str(e)) from e


@router.get(TEST)
async def get_module_test(course_code: str, module_no: int, user: dict = Depends(student)):
    return await _taking(open_test(await _course(course_code, user), module_no, user["email"]))


@router.post(TEST + "/start")
async def start_module_test(course_code: str, module_no: int, user: dict = Depends(student)):
    return await _taking(start_test(await _course(course_code, user), module_no, user["email"]))


@router.put(TEST + "/answers")
async def save_test_answers(course_code: str, module_no: int, body: TestAnswers, user: dict = Depends(student)):
    return await _taking(save_answers(await _course(course_code, user), module_no, user["email"],
                                      [a.model_dump() for a in body.answers]))


@router.post(TEST + "/submit")
async def submit_module_test(course_code: str, module_no: int, body: TestAnswers, user: dict = Depends(student)):
    return await _taking(submit_test(await _course(course_code, user), module_no, user["email"],
                                     [a.model_dump() for a in body.answers]))


@router.get(TEST + "/report")
async def test_report(course_code: str, module_no: int, user: dict = Depends(student)):
    return await _taking(report_card(await _course(course_code, user), module_no, user["email"]))


@router.post(TEST + "/report/questions/{question_id}/recheck")
async def request_recheck(course_code: str, module_no: int, question_id: str, body: RecheckRequest, user: dict = Depends(student)):
    course_code = await _course(course_code, user)
    await _taking(ask_recheck(course_code, module_no, user["email"], question_id, body.reason))
    return await _taking(report_card(course_code, module_no, user["email"]))


# ── The scripts, for faculty: the only place with students' names ──

async def _reading(work):
    try:
        return await work
    except LookupError:
        raise HTTPException(404, "Script not found") from None
    except RecheckError as e:
        raise HTTPException(422, str(e)) from e


@router.get(TEST + "/scripts")
async def test_scripts(course_code: str, module_no: int, user: dict = Depends(staff)):
    return await list_scripts(await _course(course_code, user), module_no)


@router.get(TEST + "/scripts/{script}")
async def test_script(course_code: str, module_no: int, script: str, user: dict = Depends(staff)):
    return await _reading(read_script(await _course(course_code, user), module_no, script))


@router.put(TEST + "/scripts/{script}/questions/{question_id}")
async def change_marks(course_code: str, module_no: int, script: str, question_id: str, body: ScriptMarks,
                       user: dict = Depends(staff)):
    course_code = await _course(course_code, user)
    await _reading(set_marks(course_code, module_no, script, question_id, body.points, body.note, body.seen, user["email"]))
    return await _reading(read_script(course_code, module_no, script))
