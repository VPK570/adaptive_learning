import csv
import io
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, Response

from app.analytics import (
    get_all_questions,
    get_analytics,
    get_class_mastery,
    get_coverage,
    get_my_analytics,
    get_student_stats,
    get_unanswered_questions,
)
from app.auth import get_current_user_from_request, require_role
from app.courses import build_course_context, ensure_course_access
from app.gap_detection import detect_gaps
from app.schemas import StudyTimeReport
from app.study_plan import build_study_plan
from app.study_time import add_study_time, get_study_time
from app.topics import get_topic_coverage
from app.validation import validate_course_code

router = APIRouter()


@router.get("/students/me/stats")
async def my_stats(current_user: dict = Depends(get_current_user_from_request)):
    return await get_student_stats(current_user["email"])


@router.get("/students/me/study-plan")
async def my_study_plan(course_code: str, current_user: dict = Depends(get_current_user_from_request)):
    course_code = validate_course_code(course_code)
    await ensure_course_access(current_user, course_code)
    topics = (await build_course_context(course_code)).get("topic_names") or []
    return {"course_code": course_code, "items": await build_study_plan(current_user["email"], course_code, topics)}


@router.post("/students/me/study-time")
async def report_study_time(body: StudyTimeReport, user: dict = Depends(require_role("student"))):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    return {"added": await add_study_time(user["email"], course_code, body.activity, body.seconds)}


@router.get("/students/me/study-time")
async def my_study_time(days: int = Query(7, ge=0, le=366), user: dict = Depends(require_role("student"))):
    return await get_study_time(user["email"], days)


@router.get("/analytics/me")
async def my_analytics(course_code: str = "BAECE102", current_user: dict = Depends(get_current_user_from_request)):
    course_code = validate_course_code(course_code)
    await ensure_course_access(current_user, course_code)
    return await get_my_analytics(current_user["email"], course_code)


@router.get("/analytics")
async def analytics(course_code: str = "BAECE102", user=Depends(require_role("faculty", "admin"))):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await get_analytics(course_code)


@router.get("/analytics/unanswered")
async def unanswered(course_code: str = "BAECE102", user=Depends(require_role("faculty", "admin"))):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await get_unanswered_questions(course_code)


@router.get("/analytics/coverage")
async def coverage(course_code: str = "BAECE102", user=Depends(require_role("faculty", "admin"))):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await get_coverage(course_code)


@router.get("/analytics/mastery")
async def class_mastery(course_code: str, user=Depends(require_role("faculty", "admin"))):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await get_class_mastery(course_code)


@router.get("/questions")
async def questions(course_code: str = "BAECE102", user=Depends(require_role("faculty", "admin"))):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await get_all_questions(course_code)


def _cell(value) -> str:
    """Text for a CSV cell. Questions are typed by students, and a spreadsheet would run one that
    starts like a formula, so those get a leading apostrophe."""
    text = str(value if value is not None else "")
    return f"'{text}" if text.lstrip()[:1] in ("=", "+", "-", "@") or text[:1] in ("\t", "\r") else text


def _questions_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Asked (UTC)", "Question", "In the course"])
    for r in rows:
        writer.writerow([(r["timestamp"] or "")[:16].replace("T", " "), _cell(r["question"]),
                         "no" if r["out_of_scope"] else "yes"])
    return "\ufeff" + out.getvalue()  # the mark makes Excel read it as UTF-8


@router.get("/analytics/report/{course_code}")
async def analytics_report(course_code: str, format: Literal["json", "csv"] = "json",
                           user=Depends(require_role("faculty", "admin"))):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    if format == "csv":
        name = f'analytics_{course_code}_{datetime.now(timezone.utc).strftime("%Y%m%d")}.csv'
        return Response(_questions_csv(await get_all_questions(course_code, limit=None)), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    analytics_data = await get_analytics(course_code)
    coverage_data = await get_coverage(course_code)
    topic_coverage = await get_topic_coverage(course_code)
    unanswered = await get_unanswered_questions(course_code, limit=None)
    now = datetime.now(timezone.utc)
    return JSONResponse(
        content={
            "generated_at": now.isoformat(),
            "course_code": course_code,
            "analytics": analytics_data,
            "document_coverage": coverage_data,
            "topic_coverage": topic_coverage,
            "unanswered_questions": unanswered,
        },
        headers={"Content-Disposition": f'attachment; filename="analytics_{course_code}_{now.strftime("%Y%m%d")}.json"'},
    )


@router.get("/analytics/gaps")
async def gaps(
    course_code: str = "BAECE102",
    topic_id: str | None = None,
    current_user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(current_user, course_code)
    result = await detect_gaps(current_user["email"], course_code, topic_id)
    return {"gaps": result}
