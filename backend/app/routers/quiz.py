from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth import get_current_user_from_request
from app.bloom_classifier import classify_bloom_levels
from app.config import settings
from app.courses import build_course_context, ensure_course_access
from app.db import get_db
from app.knowledge_state import BLOOM_LABELS
from app.learning_data import bind_llm_context, item_key, previous_attempt, record_event
from app.llm_json import safe_json_parse
from app.provider_router import router as client
from app.query_enhancer import enhanced_queries
from app.rewards import award, quiz_points
from app.schemas import QuizAnswerRequest, QuizRequest, SaveQuizRequest
from app.validation import MAX_TOPIC_LENGTH, sanitize_text, validate_course_code

router = APIRouter()


@router.post("/quiz")
async def generate_quiz(
    body: QuizRequest,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    bind_llm_context(user["email"], course_code)
    topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)

    if not topic:
        raise HTTPException(400, "Quiz topic cannot be empty.")

    course_ctx = await build_course_context(course_code)
    search_queries = list(dict.fromkeys(await enhanced_queries(topic, course_ctx) + [topic]))
    all_chunks = await request.app.state.rag.retrieve_many(search_queries, course_code=course_code, top_k=5)

    if not all_chunks:
        raise HTTPException(404, "No materials found to generate a quiz.")

    chunks = all_chunks[:10]
    context = "\n".join(c["text"] for c in chunks if c.get("text"))

    bloom_instruction = ""
    if body.bloom_levels:
        labels = [BLOOM_LABELS.get(bl, f"Level {bl}") for bl in body.bloom_levels]
        bloom_instruction = f"Generate questions at these Bloom's Taxonomy levels: {', '.join(labels)}.\nEach question must be tagged with its Bloom's level in a 'bloom_level' field (1-6).\n"

    prompt = f"""Based on the following course materials, generate {body.count} multiple-choice quiz questions for the topic: {topic}.
{bloom_instruction}Return ONLY a JSON array of objects, each with:
- 'question': the question text
- 'options': an array of 4 string options
- 'correct_index': the 0-based index of the correct option
- 'explanation': a brief explanation of why that's correct
- 'bloom_level': an integer 1-6 indicating the Bloom's Taxonomy level
- 'user_answer_index': -1 (placeholder)
- 'is_correct': false (placeholder)

Ensure the JSON is complete and valid. Do not truncate the output.

MATERIALS:
{context}
"""
    response = await client.chat(
        [{"role": "user", "content": prompt}],
        model=settings.QUIZ_MODEL,
        temperature=0.3,
        max_tokens=4096,
        purpose="quiz",
    )

    result = safe_json_parse(response)
    if result is None:
        raise HTTPException(500, "Failed to generate valid JSON for quiz.")

    if settings.BLOOM_VALIDATION_ENABLED:
        questions = [q["question"] for q in result if isinstance(q, dict) and q.get("question")]
        if questions:
            detected = await classify_bloom_levels(questions)
            for i, d in enumerate(detected):
                if d is not None and i < len(result):
                    result[i]["bloom_level"] = d

    questions = _clean_questions(result)
    if not questions:
        raise HTTPException(500, "Quiz generation returned no usable questions.")
    return await _start_quiz(user["email"], course_code, topic, body.bloom_levels or [], questions)


def _clean_questions(raw) -> list[dict]:
    """Keep well-formed MCQs and reset answer state. The stored copy is the answer key."""
    out = []
    for q in raw if isinstance(raw, list) else []:
        if not isinstance(q, dict):
            continue
        text = q.get("question")
        options = q.get("options")
        correct = q.get("correct_index")
        if not isinstance(text, str) or not text.strip():
            continue
        if not isinstance(options, list) or len(options) < 2 or not all(isinstance(o, str) for o in options):
            continue
        if not isinstance(correct, int) or isinstance(correct, bool) or not 0 <= correct < len(options):
            continue
        bloom = q.get("bloom_level")
        bloom = bloom if isinstance(bloom, int) and not isinstance(bloom, bool) and 1 <= bloom <= 6 else None
        out.append({
            "question": text.strip(),
            "options": options,
            "correct_index": correct,
            "explanation": q.get("explanation") if isinstance(q.get("explanation"), str) else "",
            "bloom_level": bloom,
            "item_id": item_key(text),
            "user_answer_index": -1,
            "is_correct": False,
        })
    return out


def _is_answered(q: dict) -> bool:
    idx = q.get("user_answer_index")
    return isinstance(idx, int) and idx >= 0


def _public_question(q: dict) -> dict:
    """What the student sees before answering: no answer key."""
    return {"question": q["question"], "options": q["options"], "bloom_level": q.get("bloom_level")}


def _saved_question(q: dict) -> dict:
    """A question in a finished quiz. The key is shown only for questions the student answered:
    otherwise saving an unanswered quiz would reveal answers to farm XP on the retake."""
    if _is_answered(q):
        return q
    return {**_public_question(q), "user_answer_index": -1, "is_correct": False}


def _quiz_record_id(quiz_id: str) -> str:
    table, _, raw = quiz_id.partition(":")
    if not raw:
        raw, table = table, "quiz"
    if table != "quiz" or not raw or len(raw) > 64 or not raw.replace("_", "").replace("-", "").isalnum():
        raise HTTPException(404, "Quiz not found")
    return raw


async def _load_quiz(quiz_id: str, user_email: str) -> tuple[str, dict]:
    rid = _quiz_record_id(quiz_id)
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM type::record('quiz', $rid) WHERE user_id = $uid", {"rid": rid, "uid": user_email}
    ) or []
    if not rows:
        raise HTTPException(404, "Quiz not found or not owned by you")
    return rid, rows[0]


async def _start_quiz(
    user_email: str, course_code: str, topic: str, bloom_levels: list[int], questions: list[dict],
    retake_of: str | None = None,
) -> dict:
    db = await get_db()
    row = {
        "user_id": user_email,
        "course_code": course_code,
        "topic": topic,
        "bloom_levels": bloom_levels,
        "questions": questions,
        "score": 0,
        "total": len(questions),
        "status": "in_progress",
    }
    if retake_of:
        row["retake_of"] = retake_of
    result = await db.query("CREATE quiz CONTENT $row", {"row": row})
    quiz_id = str(result[0]["id"]) if result else None
    return {
        "quiz_id": quiz_id,
        "status": "in_progress",
        "topic": topic,
        "questions": [_public_question(q) for q in questions],
    }


@router.post("/quiz/{quiz_id}/answer")
async def answer_question(
    quiz_id: str,
    body: QuizAnswerRequest,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    """Grade one answer on the server, timestamp it, and log it. Re-sending an answered question
    returns the first result without logging again."""
    user_email = user["email"]
    rid, quiz = await _load_quiz(quiz_id, user_email)
    questions = quiz.get("questions") or []
    if not 0 <= body.question_index < len(questions):
        raise HTTPException(400, "question_index out of range")
    q = questions[body.question_index]
    if not 0 <= body.selected_index < len(q.get("options") or []):
        raise HTTPException(400, "selected_index out of range")

    def _result(question: dict, first: bool) -> dict:
        return {
            "question_index": body.question_index,
            "selected_index": question.get("user_answer_index"),
            "is_correct": bool(question.get("is_correct")),
            "correct_index": question.get("correct_index"),
            "explanation": question.get("explanation") or "",
            "recorded": first,
        }

    if _is_answered(q):
        return _result(q, False)
    if quiz.get("status") != "in_progress":
        raise HTTPException(409, "Quiz is not in progress")

    is_correct = body.selected_index == q.get("correct_index")
    started = quiz.get("last_answer_at") or quiz.get("created_at")
    now = datetime.now(timezone.utc)
    latency_ms = int((now - started).total_seconds() * 1000) if isinstance(started, datetime) else None

    db = await get_db()
    # Conditional update: only the first answer to this question wins, even under double-submit.
    updated = await db.query(
        "UPDATE type::record('quiz', $rid) SET "
        "questions[$i].user_answer_index = $sel, questions[$i].is_correct = $ok, "
        "questions[$i].answered_at = time::now(), last_answer_at = time::now() "
        "WHERE user_id = $uid AND status = 'in_progress' AND questions[$i].user_answer_index = -1 "
        "RETURN AFTER",
        {"rid": rid, "i": body.question_index, "sel": body.selected_index, "ok": is_correct, "uid": user_email},
    ) or []
    if not updated:
        _, quiz = await _load_quiz(quiz_id, user_email)
        q = (quiz.get("questions") or [])[body.question_index]
        if _is_answered(q):
            return _result(q, False)
        raise HTTPException(409, "Quiz is not in progress")

    course_code = quiz.get("course_code", "")
    topic = quiz.get("topic") or "general"
    bloom = q.get("bloom_level")
    item_id = q.get("item_id") or item_key(q.get("question", ""))
    options = q.get("options") or []
    attempt_no, retry_of = await previous_attempt(user_email, item_id, "quiz_question_answered")
    await record_event(
        user_email, course_code, "quiz_question_answered",
        session_id=f"quiz:{rid}", topic_id=topic, bloom_level=bloom, item_id=item_id,
        attempt_no=attempt_no, retry_of=retry_of, is_correct=is_correct,
        answer_given=options[body.selected_index],
        answer_expected=options[q["correct_index"]] if 0 <= q.get("correct_index", -1) < len(options) else None,
        latency_ms=latency_ms, source="quiz",
        metadata={
            "quiz_id": f"quiz:{rid}",
            "question_index": body.question_index,
            "selected_index": body.selected_index,
            "client_ts": body.client_ts,
            "client_latency_ms": body.client_latency_ms,
        },
    )
    if bloom and 1 <= bloom <= 6:
        # Also writes question_log, which existing readers still use.
        await request.app.state.knowledge_state.update_state(
            user_email, course_code, topic, bloom, is_correct, source="quiz"
        )
    # XP only for the first correct answer to a question, ever: retakes don't farm XP.
    reward = await award(
        user, course_code, "quiz_correct", quiz_points(bloom) if is_correct else 0, "quiz_item", item_id,
    )
    answered = {**q, "user_answer_index": body.selected_index, "is_correct": is_correct}
    return {**_result(answered, True), "rewards": reward}


@router.post("/quiz/save")
async def save_quiz(
    body: SaveQuizRequest,
    user: dict = Depends(get_current_user_from_request),
):
    """Finalize a quiz: score it from the stored answers. Safe to call more than once."""
    user_email = user["email"]
    rid, quiz = await _load_quiz(body.quiz_id, user_email)
    await ensure_course_access(user, quiz.get("course_code", ""))
    questions = quiz.get("questions") or []
    score = sum(1 for q in questions if q.get("is_correct"))
    answered = sum(1 for q in questions if _is_answered(q))
    first_completion = False
    reward = None

    if quiz.get("status") == "in_progress":
        db = await get_db()
        updated = await db.query(
            "UPDATE type::record('quiz', $rid) SET status = 'completed', completed_at = time::now(), "
            "score = $score, total = $total WHERE user_id = $uid AND status = 'in_progress' RETURN AFTER",
            {"rid": rid, "score": score, "total": len(questions), "uid": user_email},
        ) or []
        first_completion = bool(updated)
        if first_completion:
            await record_event(
                user_email, quiz.get("course_code", ""), "quiz_completed",
                session_id=f"quiz:{rid}", topic_id=quiz.get("topic"), source="quiz",
                metadata={
                    "quiz_id": f"quiz:{rid}", "score": score, "total": len(questions),
                    "answered": answered, "retake_of": quiz.get("retake_of"),
                },
            )
            reward = await award(
                user, quiz.get("course_code", ""), "quiz_completed", 0, "quiz", f"quiz:{rid}",
                badge_context={"perfect_quiz": len(questions) >= 3 and score == len(questions)},
            )
        else:
            _, quiz = await _load_quiz(body.quiz_id, user_email)
    elif quiz.get("status") not in (None, "completed"):
        raise HTTPException(409, "Quiz cannot be completed")

    return {
        "id": f"quiz:{rid}",
        "status": "saved",
        "score": score if first_completion else quiz.get("score", score),
        "total": len(questions),
        "answered": answered,
        "first_completion": first_completion,
        "rewards": reward,
    }


@router.post("/quiz/{quiz_id}/retake")
async def retake_quiz(quiz_id: str, user: dict = Depends(get_current_user_from_request)):
    """Start a fresh attempt at the same questions."""
    rid, quiz = await _load_quiz(quiz_id, user["email"])
    course_code = quiz.get("course_code", "")
    await ensure_course_access(user, course_code)
    questions = _clean_questions(quiz.get("questions") or [])
    if not questions:
        raise HTTPException(400, "This quiz has no questions to retake")
    return await _start_quiz(
        user["email"], course_code, quiz.get("topic") or "general", quiz.get("bloom_levels") or [],
        questions, retake_of=f"quiz:{rid}",
    )


@router.get("/quiz/saved")
async def list_saved_quizzes(course: str = Query(...), user: dict = Depends(get_current_user_from_request)):
    course_code = validate_course_code(course)
    await ensure_course_access(user, course_code)
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM quiz WHERE course_code = $cc AND user_id = $uid "
        "AND (status = NONE OR status = 'completed') ORDER BY created_at DESC",
        {"cc": course_code, "uid": user["email"]},
    )
    return [
        {
            "id": str(r["id"]),
            "course_code": r.get("course_code"),
            "topic": r.get("topic"),
            "score": r.get("score"),
            "total": r.get("total"),
            "questions": [_saved_question(q) for q in (r.get("questions") or []) if isinstance(q, dict)],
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
