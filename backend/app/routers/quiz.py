from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.adaptive import get_due_reviews, recommend_practice
from app.auth import get_current_user_from_request
from app.bloom_classifier import classify_bloom_levels
from app.config import settings
from app.courses import build_course_context, ensure_course_access
from app.db import get_db
from app.events import log_event
from app.knowledge_state import BLOOM_LABELS
from app.llm_json import safe_json_parse
from app.planner import heuristic_topic
from app.provider_router import router as client
from app.schemas import AdaptiveQuizRequest, QuizRequest, SaveQuizRequest
from app.validation import MAX_TOPIC_LENGTH, sanitize_text, validate_course_code

router = APIRouter()


def _normalize_topic(topic: str, syllabus: list[str]) -> str:
    """Key knowledge-tracing state on the syllabus topic when the free-text topic matches one,
    so quiz evidence and chat (which the planner maps to syllabus topics) share one model."""
    match = heuristic_topic(topic, syllabus)
    return match if match != "general" else topic


def _public_questions(questions: list[dict]) -> list[dict]:
    out = []
    for i, q in enumerate(questions):
        out.append({
            "question": q.get("question", ""),
            "options": q.get("options", []),
            "correct_index": q.get("correct_index"),
            "explanation": q.get("explanation", ""),
            "bloom_level": q.get("bloom_level"),
            "q_index": i,
            "user_answer_index": -1,
            "is_correct": False,
        })
    return out


def _valid_questions(result) -> list[dict]:
    if isinstance(result, dict):
        result = result.get("questions", [])
    if not isinstance(result, list):
        return []
    good = []
    for q in result:
        if not isinstance(q, dict):
            continue
        opts = q.get("options")
        try:
            ci = int(q.get("correct_index"))
        except (TypeError, ValueError):
            continue
        if not q.get("question") or not isinstance(opts, list) or len(opts) < 2 or not 0 <= ci < len(opts):
            continue
        try:
            bl = int(q.get("bloom_level") or 2)
        except (TypeError, ValueError):
            bl = 2
        good.append({**q, "correct_index": ci, "bloom_level": min(6, max(1, bl)),
                     "options": [str(o) for o in opts]})
    return good


async def _generate_questions(request: Request, course_code: str, topic: str, count: int,
                              bloom_levels: list[int] | None) -> list[dict]:
    course_ctx = await build_course_context(course_code)
    # Quiz generation retrieves on the topic itself plus one rephrasing; no planner call needed.
    all_chunks = await request.app.state.rag.retrieve_many([topic, f"{topic} key concepts and examples"],
                                                           course_code=course_code, top_k=5)
    if not all_chunks:
        raise HTTPException(404, "No materials found to generate a quiz.")

    chunks = all_chunks[:10]
    context = "\n".join(c["text"][:1500] for c in chunks if c.get("text"))

    bloom_instruction = ""
    if bloom_levels:
        labels = [f"{bl} ({BLOOM_LABELS.get(bl, bl)})" for bl in bloom_levels]
        bloom_instruction = (f"Spread the questions across these Bloom's Taxonomy levels: {', '.join(labels)}.\n"
                             "Tag each question with its level in 'bloom_level' (1-6).\n")

    prompt = f"""Based on the following course materials for {course_ctx.get('course_name', course_code)}, generate {count} multiple-choice quiz questions for the topic: {topic}.
{bloom_instruction}Return ONLY a JSON array of objects, each with:
- 'question': the question text
- 'options': an array of 4 string options (one clearly correct, three plausible distractors)
- 'correct_index': the 0-based index of the correct option
- 'explanation': a brief explanation of why that's correct
- 'bloom_level': an integer 1-6 indicating the Bloom's Taxonomy level

Ensure the JSON is complete and valid. Do not truncate the output.

MATERIALS:
{context}
"""
    response = await client.chat(
        [{"role": "user", "content": prompt}],
        model=settings.QUIZ_MODEL,
        temperature=0.3,
        max_tokens=4096,
    )
    questions = _valid_questions(safe_json_parse(response))
    if not questions:
        raise HTTPException(502, "Quiz generation failed. Please try again.")

    if settings.BLOOM_VALIDATION_ENABLED:
        detected = await classify_bloom_levels([q["question"] for q in questions])
        for i, d in enumerate(detected):
            if d is not None:
                questions[i]["bloom_level"] = d
    return questions


async def _store_draft(user_email: str, course_code: str, topic: str, questions: list[dict],
                       adaptive: bool, reason: str | None = None) -> str:
    db = await get_db()
    res = await db.query(
        "CREATE quiz_draft CONTENT { user_id: $uid, course_code: $cc, topic: $t, questions: $q, adaptive: $a, "
        "reason: $r, created_at: time::now() } RETURN id",
        {"uid": user_email, "cc": course_code, "t": topic, "q": questions, "a": adaptive, "r": reason},
    )
    return str(res[0]["id"])


@router.post("/quiz")
async def generate_quiz(
    body: QuizRequest,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)
    if not topic:
        raise HTTPException(400, "Quiz topic cannot be empty.")
    course_ctx = await build_course_context(course_code)
    topic = _normalize_topic(topic, course_ctx.get("topic_names") or [])
    questions = await _generate_questions(request, course_code, topic, body.count, body.bloom_levels)
    quiz_id = await _store_draft(user.get("email", ""), course_code, topic, questions, adaptive=False)
    return {"quiz_id": quiz_id, "topic": topic, "adaptive": False, "questions": _public_questions(questions)}


@router.post("/quiz/adaptive")
async def generate_adaptive_quiz(
    body: AdaptiveQuizRequest,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    """Quiz on the topic and Bloom levels the learner model picks (due review, ZPD, weakest)."""
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    course_ctx = await build_course_context(course_code)
    rec = await recommend_practice(user.get("email", ""), course_code, course_ctx.get("topic_names") or [],
                                   request.app.state.knowledge_state)
    if not rec["topic"]:
        raise HTTPException(404, "This course has no syllabus topics yet. Pick a topic manually.")
    questions = await _generate_questions(request, course_code, rec["topic"], body.count, rec["bloom_levels"])
    quiz_id = await _store_draft(user.get("email", ""), course_code, rec["topic"], questions,
                                 adaptive=True, reason=rec["reason"])
    return {"quiz_id": quiz_id, "topic": rec["topic"], "adaptive": True, "reason": rec["reason"],
            "bloom_levels": rec["bloom_levels"], "questions": _public_questions(questions)}


@router.get("/review/due")
async def review_due(course_code: str, request: Request, user: dict = Depends(get_current_user_from_request)):
    course_code = validate_course_code(course_code)
    await ensure_course_access(user, course_code)
    due = await get_due_reviews(user.get("email", ""), course_code, request.app.state.knowledge_state)
    course_ctx = await build_course_context(course_code)
    rec = await recommend_practice(user.get("email", ""), course_code, course_ctx.get("topic_names") or [],
                                   request.app.state.knowledge_state)
    return {"due": due, "recommended": rec}


async def _load_source_questions(source_id: str, user_email: str) -> tuple[list[dict], str, bool] | None:
    """Questions with the answer key, from a draft (first attempt) or a saved quiz (retake)."""
    db = await get_db()
    table = source_id.split(":", 1)[0] if ":" in source_id else ""
    if table not in ("quiz_draft", "quiz"):
        return None
    rows = await db.query(
        f"SELECT * FROM {table} WHERE id = type::record($id) AND user_id = $uid LIMIT 1",
        {"id": source_id, "uid": user_email},
    ) or []
    if not rows:
        return None
    row = rows[0]
    return list(row.get("questions") or []), row.get("topic") or "", table == "quiz"


@router.post("/quiz/save")
async def save_quiz(
    body: SaveQuizRequest,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    ks = request.app.state.knowledge_state
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)
    user_email = user.get("email", "")

    answers = [q.get("user_answer_index", -1) if isinstance(q, dict) else -1 for q in body.questions]
    graded: list[dict] = []
    trusted = False
    retake = False
    if body.quiz_id:
        loaded = await _load_source_questions(body.quiz_id, user_email)
        if loaded is None:
            raise HTTPException(404, "Quiz not found")
        stored, stored_topic, retake = loaded
        topic = stored_topic or topic
        if len(answers) != len(stored):
            raise HTTPException(400, "Answer count does not match the quiz")
        for q, ans in zip(stored, answers):
            try:
                ans = int(ans)
            except (TypeError, ValueError):
                ans = -1
            graded.append({**q, "user_answer_index": ans, "is_correct": ans == q.get("correct_index")})
        trusted = True
    else:
        # Legacy client without a quiz id: store for the student's history, but client-reported
        # correctness is never used as evidence about what they know.
        graded = list(body.questions)

    score = sum(1 for q in graded if q.get("is_correct"))
    source = "quiz_retake" if retake else "quiz"
    if trusted:
        for q in graded:
            bloom_level = q.get("bloom_level")
            if q.get("user_answer_index", -1) < 0:
                continue  # unanswered: no evidence either way
            if isinstance(bloom_level, int) and 1 <= bloom_level <= 6:
                await ks.update_state(user_email, course_code, topic, bloom_level, bool(q.get("is_correct")), source=source)

    db = await get_db()
    result = await db.query(
        "CREATE quiz CONTENT { user_id: $uid, course_code: $cc, topic: $t, bloom_levels: $bls, questions: $q, "
        "score: $s, total: $tot, draft_id: $did, adaptive: $ad, created_at: time::now(), completed_at: time::now() }",
        {"uid": user_email, "cc": course_code, "t": topic, "bls": body.bloom_levels or [], "q": graded,
         "s": score, "tot": len(graded), "did": body.quiz_id, "ad": body.adaptive},
    )
    if body.quiz_id and body.quiz_id.startswith("quiz_draft:"):
        await db.query("DELETE type::record($id)", {"id": body.quiz_id})
    await log_event(user_email, course_code, "quiz_completed", {
        "topic": topic, "score": score, "total": len(graded), "trusted": trusted, "retake": retake,
        "adaptive": bool(body.adaptive),
        "items": [{"bloom": q.get("bloom_level"), "correct": bool(q.get("is_correct"))} for q in graded],
    })
    return {"id": str(result[0]["id"]) if result else None, "status": "saved", "score": score,
            "total": len(graded), "questions": graded}


@router.get("/quiz/saved")
async def list_saved_quizzes(course: str = Query(...), user: dict = Depends(get_current_user_from_request)):
    course_code = validate_course_code(course)
    await ensure_course_access(user, course_code)
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM quiz WHERE course_code = $cc AND user_id = $uid ORDER BY created_at DESC",
        {"cc": course_code, "uid": user["email"]},
    )
    return [
        {
            "id": str(r["id"]),
            "course_code": r.get("course_code"),
            "topic": r.get("topic"),
            "score": r.get("score"),
            "total": r.get("total"),
            "questions": r.get("questions"),
            "bloom_levels": r.get("bloom_levels"),
            "created_at": str(r.get("created_at")) if r.get("created_at") else None,
        }
        for r in (rows or [])
    ]


@router.delete("/quiz/saved/{quiz_id}")
async def delete_saved_quiz(quiz_id: str, user: dict = Depends(get_current_user_from_request)):
    db = await get_db()
    result = await db.query(
        "DELETE quiz WHERE id = type::record($id) AND user_id = $uid RETURN BEFORE",
        {"id": quiz_id, "uid": user["email"]},
    )
    if not result:
        raise HTTPException(404, "Quiz not found or not owned by you")
    return {"status": "deleted"}
