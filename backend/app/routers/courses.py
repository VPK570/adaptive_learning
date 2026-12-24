from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth import get_current_user_from_request, get_user_by_email, require_role
from app.courses import (
    add_owner_names,
    create_course,
    delete_course,
    ensure_course_access,
    get_all_courses_data,
    get_visible_courses,
    update_course,
)
from app.schemas import CourseCreate, CourseUpdate
from app.validation import validate_course_code

router = APIRouter()


@router.get("/courses/{course_code}")
async def get_course(
    course_code: str,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    courses = await get_all_courses_data()
    course = next((c for c in courses if c["course_code"] == course_code), None)
    if not course:
        raise HTTPException(404, f"Course {course_code} not found")
    stats = await request.app.state.rag.get_course_stats(course_code)
    course["doc_count"] = len(stats.get("documents", []))
    course["chunk_count"] = stats.get("total_chunks", 0)
    course["documents"] = stats.get("documents", [])
    await add_owner_names([course])
    return course


@router.get("/courses")
async def list_courses(
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    courses = await get_visible_courses(user)
    if not courses:
        return courses
    codes = [c["course_code"] for c in courses]
    stats_map = await request.app.state.rag.get_batch_stats(codes)
    for course in courses:
        stats = stats_map.get(course["course_code"], {})
        course["doc_count"] = stats.get("doc_count", 0)
        course["chunk_count"] = stats.get("chunk_count", 0)
        course["student_count"] = stats.get("student_count", 0)
        course["total_queries"] = stats.get("total_queries", 0)
    return await add_owner_names(courses)


@router.post("/courses")
async def create_new_course(
    body: CourseCreate,
    user: dict = Depends(require_role("faculty", "admin")),
):
    # Faculty own what they create; an admin's course is unassigned unless they pick a faculty owner.
    owner_email = None if user.get("role") == "admin" else user.get("email")
    if body.owner_email:
        if user.get("role") != "admin":
            raise HTTPException(403, "Only admins can choose a course owner")
        owner = await get_user_by_email(body.owner_email.strip().lower())
        if not owner or owner.get("role") != "faculty":
            raise HTTPException(400, "Course owner must be an existing faculty user")
        owner_email = owner["email"]
    try:
        course_code = validate_course_code(body.course_code)
        new_course = await create_course(
            course_code, body.course_name, body.description, body.icon,
            owner_email=owner_email,
        )
        return (await add_owner_names([new_course]))[0]
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.put("/courses/{course_code}")
async def edit_course(
    course_code: str,
    body: CourseUpdate,
    user: dict = Depends(require_role("faculty", "admin")),
):
    try:
        course_code = validate_course_code(course_code)
        await ensure_course_access(user, course_code)
        owner_email = None
        if body.owner_email is not None:
            if user.get("role") != "admin":
                raise HTTPException(403, "Only admins can reassign course ownership")
            owner = await get_user_by_email(body.owner_email)
            if not owner or owner.get("role") != "faculty":
                raise HTTPException(400, "Course owner must be an existing faculty user")
            owner_email = owner["email"]
        updated = await update_course(
            course_code, body.course_name, body.description, body.icon,
            owner_email=owner_email,
        )
        return (await add_owner_names([updated]))[0]
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.delete("/courses/{course_code}")
async def remove_course(
    course_code: str,
    user: dict = Depends(require_role("faculty", "admin")),
):
    try:
        course_code = validate_course_code(course_code)
        await ensure_course_access(user, course_code)
        await delete_course(course_code)
        return {"status": "success"}
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.get("/curriculum/topics")
async def get_course_topics(
    request: Request,
    course: str = Query(...),
    user: dict = Depends(get_current_user_from_request),
):
    course = validate_course_code(course)
    await ensure_course_access(user, course)
    return await request.app.state.curriculum.get_curriculum_topics(course)


@router.get("/curriculum")
async def list_curriculum_files(
    request: Request,
    course: str = Query(...),
    user: dict = Depends(get_current_user_from_request),
):
    course = validate_course_code(course)
    await ensure_course_access(user, course)
    return await request.app.state.curriculum.list_curriculum(course)


@router.get("/courses/{course_code}/topics")
async def get_structured_topics(
    course_code: str,
    user: dict = Depends(get_current_user_from_request),
):
    from app.topics import get_course_topics as get_topics
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await get_topics(course_code)


@router.get("/courses/{course_code}/curriculum")
async def get_course_curriculum(
    course_code: str,
    user: dict = Depends(get_current_user_from_request),
):
    """Approved curriculum (modules -> topics, course outcomes and their mapping),
    readable by the course's faculty and enrolled students. Drafts never appear here."""
    from app.topics import get_curriculum_structure
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await get_curriculum_structure(course_code)


@router.get("/courses/{course_code}/student-map")
async def student_course_map(course_code: str, user: dict = Depends(get_current_user_from_request)):
    from app.analytics import get_student_course_map as get_map
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await get_map(user.get("email", ""), course_code)


@router.get("/courses/{course_code}/guardrail-log")
async def get_guardrail_log(
    course_code: str,
    limit: int = Query(200, ge=1, le=1000),
    user: dict = Depends(require_role("faculty", "admin")),
):
    """Read-only log of refused and out-of-scope questions for a course (owner faculty / admin)."""
    from app.guardrail_log import guardrail_log

    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    return await guardrail_log(course_code, limit)
