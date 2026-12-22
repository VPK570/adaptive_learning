from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.adaptive import get_due_reviews, recommend_practice
from app.auth import get_current_user_from_request
from app.bloom_classifier import classify_bloom_levels
from app.config import settings
from app.courses import build_course_context, course_topic_by_id, ensure_course_access
from app.db import get_db
from app.events import log_event
from app.knowledge_state import BLOOM_LABELS
from app.llm_calls import bind_llm_context
from app.llm_json import safe_json_parse
from app.planner import heuristic_topic
from app.provider_router import router as client
from app.rewards import award, item_key, merge_summaries, quiz_points
from app.schemas import AdaptiveQuizRequest, AnswerQuestionRequest, QuizRequest, SaveQuizRequest
from app.validation import MAX_TOPIC_LENGTH, sanitize_text, validate_course_code

router = APIRouter()

# Client-measured time on one question is clamped to this; longer means the student walked away.
MAX_LATENCY_MS = 10 * 60 * 1000
# An unsaved quiz older than this is not offered for resuming (the nightly job deletes drafts after 2 days).
RESUME_WINDOW_HOURS = 24


def _clamp_latency(value) -> int | None:
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return None
    return max(0, min(ms, MAX_LATENCY_MS))


def _avg_latency(questions: list[dict]) -> int | None:
    values = [q["latency_ms"] for q in questions
              if isinstance(q, dict) and isinstance(q.get("latency_ms"), int) and q.get("user_answer_index", -1) >= 0]
    return round(sum(values) / len(values)) if values else None


def _normalize_topic(topic: str, syllabus: list[str]) -> str:
    """Key knowledge-tracing state on the syllabus topic when the free-text topic matches one,
    so quiz evidence and chat (which the planner maps to syllabus topics) share one model."""
    match = heuristic_topic(topic, syllabus)
    return match if match != "general" else topic


def _public_questions(questions: list[dict]) -> list[dict]:
    """What a student sees before answering: no answer key and no explanation. Both stay in the
    stored draft; the key is revealed per question by /quiz/answer (which locks that answer) or
    for the whole quiz by /quiz/save."""
    out = []
    for i, q in enumerate(questions):
        out.append({
            "question": q.get("question", ""),
            "options": q.get("options", []),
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
                              bloom_levels: list[int] | None, module: str = "") -> list[dict]:
    course_ctx = await build_course_context(course_code)
    # Quiz generation retrieves on the topic itself plus one rephrasing; no planner call needed.
    # A curriculum topic's module goes into the rephrasing so same-named topics in two modules differ.
    second = f"{topic} {module} key concepts and examples" if module else f"{topic} key concepts and examples"
    all_chunks = await request.app.state.rag.retrieve_many([topic, second], course_code=course_code, top_k=5)
    if not all_chunks:
        raise HTTPException(404, "No materials found to generate a quiz.")

    chunks = all_chunks[:10]
    context = "\n".join(c["text"][:1500] for c in chunks if c.get("text"))

    bloom_instruction = ""
    if bloom_levels:
        labels = [f"{bl} ({BLOOM_LABELS.get(bl, bl)})" for bl in bloom_levels]
        bloom_instruction = (f"Spread the questions across these Bloom's Taxonomy levels: {', '.join(labels)}.\n"
                             "Tag each question with its level in 'bloom_level' (1-6).\n")

    topic_text = f"{topic} ({module})" if module else topic
    prompt = f"""Based on the following course materials for {course_ctx.get('course_name', course_code)}, generate {count} multiple-choice quiz questions for the topic: {topic_text}.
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
        purpose="quiz",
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
                       adaptive: bool, reason: str | None = None, bloom_levels: list[int] | None = None) -> str:
    db = await get_db()
    res = await db.query(
        "CREATE quiz_draft CONTENT { user_id: $uid, course_code: $cc, topic: $t, questions: $q, adaptive: $a, "
        "reason: $r, answers: $ans, latencies: $lat, bloom_levels: $bls, created_at: time::now() } RETURN id",
        {"uid": user_email, "cc": course_code, "t": topic, "q": questions, "a": adaptive, "r": reason,
         "ans": [-1] * len(questions), "lat": [None] * len(questions), "bls": bloom_levels or []},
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
    bind_llm_context(user.get("email"), course_code)
    module = ""
    if body.topic_id:
        picked = await course_topic_by_id(course_code, body.topic_id)
        topic, module = picked["topic_name"], picked["module_title"]
    else:
        topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)
        if not topic:
            raise HTTPException(400, "Quiz topic cannot be empty.")
        course_ctx = await build_course_context(course_code)
        topic = _normalize_topic(topic, course_ctx.get("topic_names") or [])
    questions = await _generate_questions(request, course_code, topic, body.count, body.bloom_levels, module)
    quiz_id = await _store_draft(user.get("email", ""), course_code, topic, questions, adaptive=False,
                                 bloom_levels=body.bloom_levels)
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
    bind_llm_context(user.get("email"), course_code)
    course_ctx = await build_course_context(course_code)
    rec = await recommend_practice(user.get("email", ""), course_code, course_ctx.get("topic_names") or [],
                                   request.app.state.knowledge_state)
    if not rec["topic"]:
        raise HTTPException(404, "This course has no syllabus topics yet. Pick a topic manually.")
    questions = await _generate_questions(request, course_code, rec["topic"], body.count, rec["bloom_levels"])
    quiz_id = await _store_draft(user.get("email", ""), course_code, rec["topic"], questions,
                                 adaptive=True, reason=rec["reason"], bloom_levels=rec["bloom_levels"])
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


def _source_table(source_id: str) -> str:
    table = source_id.split(":", 1)[0] if ":" in source_id else ""
    return table if table in ("quiz_draft", "quiz") else ""


async def _load_source_row(source_id: str, user_email: str) -> dict | None:
    table = _source_table(source_id)
    if not table:
        return None
    db = await get_db()
    rows = await db.query(
        f"SELECT * FROM {table} WHERE id = type::record($id) AND user_id = $uid LIMIT 1",
        {"id": source_id, "uid": user_email},
    ) or []
    return rows[0] if rows else None


def _stored_latencies(row: dict, n: int) -> list[int | None]:
    raw = row.get("latencies")
    if not isinstance(raw, list) or len(raw) != n:
        return [None] * n
    return [_clamp_latency(v) if v is not None else None for v in raw]


def _locked_answers(row: dict, n: int) -> list[int]:
    raw = row.get("answers")
    if not isinstance(raw, list) or len(raw) != n:
        return [-1] * n
    out = []
    for a in raw:
        try:
            out.append(int(a))
        except (TypeError, ValueError):
            out.append(-1)
    return out


@router.post("/quiz/answer")
async def answer_question(
    body: AnswerQuestionRequest,
    user: dict = Depends(get_current_user_from_request),
):
    """Grade one question for immediate feedback. On a first attempt (quiz_draft) the first answer
    is locked, so the revealed key cannot be used to change it before /quiz/save."""
    user_email = user.get("email", "")
    row = await _load_source_row(body.quiz_id, user_email)
    if row is None:
        raise HTTPException(404, "Quiz not found")
    await ensure_course_access(user, row.get("course_code") or "")
    questions = list(row.get("questions") or [])
    if not 0 <= body.q_index < len(questions):
        raise HTTPException(400, "Question index out of range")
    q = questions[body.q_index]
    if not 0 <= body.answer_index < len(q.get("options") or []):
        raise HTTPException(400, "Answer index out of range")

    answer = body.answer_index
    client_latency = _clamp_latency(body.latency_ms) if body.latency_ms is not None else None
    locked_now: dict | None = None
    if _source_table(body.quiz_id) == "quiz_draft":
        db = await get_db()
        for _ in range(5):
            locked = _locked_answers(row, len(questions))
            if locked[body.q_index] >= 0:
                answer = locked[body.q_index]
                break
            new = list(locked)
            new[body.q_index] = body.answer_index
            latencies = _stored_latencies(row, len(questions))
            latencies[body.q_index] = client_latency
            # compare-and-set so concurrent answers to the same draft cannot overwrite each other
            # Server-side answer timing (#98): time since the previous locked answer, or since the
            # quiz was generated for the first one.
            updated = await db.query(
                "UPDATE type::record($id) SET "
                "answer_latency_ms = duration::millis(time::now() - (last_answer_at ?? created_at)), "
                "last_answer_at = time::now(), answers = $new, latencies = $lat WHERE user_id = $uid AND "
                "(answers = $old OR answers = NONE) RETURN AFTER",
                {"id": body.quiz_id, "uid": user_email, "new": new, "lat": latencies,
                 "old": row.get("answers") if isinstance(row.get("answers"), list) else locked},
            )
            if updated:
                locked_now = updated[0] if isinstance(updated, list) else updated
                break
            row = await _load_source_row(body.quiz_id, user_email)
            if row is None:
                raise HTTPException(404, "Quiz not found")
        else:
            raise HTTPException(409, "Could not record the answer, please retry")

    if locked_now is not None:
        options = q.get("options") or []
        ci = q.get("correct_index")
        await log_event(user_email, row.get("course_code"), "quiz_question_answered", {
            "quiz_id": body.quiz_id, "q_index": body.q_index, "item_id": item_key(q.get("question", "")),
            "topic": row.get("topic"), "bloom": q.get("bloom_level"), "adaptive": bool(row.get("adaptive")),
            "selected_index": answer, "correct_index": ci, "is_correct": answer == ci,
            "answer_given": str(options[answer])[:500],
            "answer_expected": str(options[ci])[:500] if isinstance(ci, int) and 0 <= ci < len(options) else None,
            # time on the question as the student saw it (explanation time excluded); the server's own
            # measure since the previous answer is kept alongside, and used when the client sent none
            "latency_ms": client_latency if client_latency is not None else locked_now.get("answer_latency_ms"),
            "server_latency_ms": locked_now.get("answer_latency_ms"),
        })

    return {
        "q_index": body.q_index,
        "user_answer_index": answer,
        "is_correct": answer == q.get("correct_index"),
        "correct_index": q.get("correct_index"),
        "explanation": q.get("explanation", ""),
    }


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

    if not body.quiz_id:
        # Without a quiz id there is no stored answer key to grade against, and client-reported
        # correctness/score is never trusted.
        raise HTTPException(400, "quiz_id is required")
    row = await _load_source_row(body.quiz_id, user_email)
    if row is None or (row.get("course_code") and row.get("course_code") != course_code):
        raise HTTPException(404, "Quiz not found")
    stored = list(row.get("questions") or [])
    topic = row.get("topic") or topic
    retake = _source_table(body.quiz_id) == "quiz"

    answers = [q.get("user_answer_index", -1) if isinstance(q, dict) else -1 for q in body.questions]
    if len(answers) != len(stored):
        raise HTTPException(400, "Answer count does not match the quiz")
    latencies = [_clamp_latency(q.get("latency_ms")) if isinstance(q, dict) else None for q in body.questions]
    if not retake:
        # an answer locked by /quiz/answer (its key was already revealed) wins over what the client sends now,
        # and so does the time recorded with it
        locked = _locked_answers(row, len(stored))
        answers = [lk if lk >= 0 else a for lk, a in zip(locked, answers)]
        recorded = _stored_latencies(row, len(stored))
        latencies = [r if r is not None else c for r, c in zip(recorded, latencies)]

    # Grade only from the stored key; client is_correct/score are ignored.
    graded: list[dict] = []
    for q, ans, lat in zip(stored, answers, latencies):
        try:
            ans = int(ans)
        except (TypeError, ValueError):
            ans = -1
        graded.append({**q, "user_answer_index": ans, "is_correct": ans == q.get("correct_index"),
                       "latency_ms": lat if ans >= 0 else None})

    score = sum(1 for q in graded if q.get("is_correct"))
    source = "quiz_retake" if retake else "quiz"

    db = await get_db()
    if not retake:
        # Claim the draft before touching mastery: of two concurrent saves only one gets the row back.
        claimed = await db.query("DELETE type::record($id) RETURN BEFORE", {"id": body.quiz_id})
        if not claimed:
            raise HTTPException(409, "Quiz already saved")
    for q in graded:
        bloom_level = q.get("bloom_level")
        if q.get("user_answer_index", -1) < 0:
            continue  # unanswered: no evidence either way
        if isinstance(bloom_level, int) and 1 <= bloom_level <= 6:
            await ks.update_state(user_email, course_code, topic, bloom_level, bool(q.get("is_correct")), source=source)

    result = await db.query(
        "CREATE quiz CONTENT { user_id: $uid, course_code: $cc, topic: $t, bloom_levels: $bls, questions: $q, "
        "score: $s, total: $tot, draft_id: $did, adaptive: $ad, created_at: time::now(), completed_at: time::now() }",
        {"uid": user_email, "cc": course_code, "t": topic, "q": graded,
         "bls": body.bloom_levels or row.get("bloom_levels") or [],
         "s": score, "tot": len(graded), "did": body.quiz_id, "ad": body.adaptive},
    )
    saved_id = str(result[0]["id"]) if result else None
    await log_event(user_email, course_code, "quiz_completed", {
        "quiz_id": saved_id, "source_id": body.quiz_id,
        "topic": topic, "score": score, "total": len(graded), "trusted": True, "retake": retake,
        "adaptive": bool(body.adaptive),
        "items": [{"item_id": item_key(q.get("question", "")), "bloom": q.get("bloom_level"),
                   "answer": q.get("user_answer_index"), "correct": bool(q.get("is_correct")),
                   "latency_ms": q.get("latency_ms")} for q in graded],
    })
    rewards = await _award_quiz(user, course_code, graded, saved_id or body.quiz_id, retake)
    return {"id": saved_id, "status": "saved", "score": score, "total": len(graded), "questions": graded,
            "avg_latency_ms": _avg_latency(graded), "rewards": rewards}


async def _award_quiz(user: dict, course_code: str, graded: list[dict], quiz_id: str, retake: bool) -> dict | None:
    """XP for a graded quiz (#99). Each question pays 5 x Bloom the first time it is answered right,
    ever (keyed by its text), so a retake or a replayed save earns nothing new. Completing the quiz
    counts toward the streak and the quiz badges."""
    summary = None
    for q in graded:
        if q.get("is_correct"):
            summary = merge_summaries(summary, await award(
                user, course_code, "quiz_correct", quiz_points(q.get("bloom_level")),
                "quiz_question", item_key(q.get("question", "")),
            ))
    perfect = not retake and len(graded) >= 3 and all(q.get("is_correct") for q in graded)
    return merge_summaries(summary, await award(
        user, course_code, "quiz_completed", 0, "quiz", quiz_id, badge_context={"perfect_quiz": perfect},
    ))


def _resume_payload(row: dict) -> dict:
    """An open quiz as the student left it: answered questions carry their result, key and
    explanation (already revealed by /quiz/answer); unanswered ones carry no key."""
    stored = list(row.get("questions") or [])
    answers = _locked_answers(row, len(stored))
    latencies = _stored_latencies(row, len(stored))
    questions = _public_questions(stored)
    for out, q, ans, lat in zip(questions, stored, answers, latencies):
        if ans >= 0:
            out.update({"user_answer_index": ans, "is_correct": ans == q.get("correct_index"),
                        "correct_index": q.get("correct_index"), "explanation": q.get("explanation", ""),
                        "latency_ms": lat})
    return {
        "quiz_id": str(row["id"]),
        "course_code": row.get("course_code"),
        "topic": row.get("topic"),
        "adaptive": bool(row.get("adaptive")),
        "reason": row.get("reason"),
        "bloom_levels": row.get("bloom_levels") or [],
        "answered": sum(1 for a in answers if a >= 0),
        "total": len(stored),
        "created_at": str(row.get("created_at")) if row.get("created_at") else None,
        "questions": questions,
    }


@router.get("/quiz/open")
async def latest_open_quiz(course: str = Query(...), user: dict = Depends(get_current_user_from_request)):
    """The student's most recent unsaved quiz in this course, to offer resuming it; null if none."""
    course_code = validate_course_code(course)
    await ensure_course_access(user, course_code)
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM quiz_draft WHERE user_id = $uid AND course_code = $cc "
        "AND created_at > time::now() - <duration>$window ORDER BY created_at DESC LIMIT 1",
        {"uid": user.get("email", ""), "cc": course_code, "window": f"{RESUME_WINDOW_HOURS}h"},
    ) or []
    if not rows:
        return None
    payload = _resume_payload(rows[0])
    payload.pop("questions")  # the banner needs only the summary; /quiz/open/{id} loads the quiz
    return payload


@router.get("/quiz/open/{quiz_id}")
async def get_open_quiz(quiz_id: str, user: dict = Depends(get_current_user_from_request)):
    """Load an unsaved quiz to resume it after a refresh. Owner only; no key for unanswered questions.

    Drafts older than RESUME_WINDOW_HOURS are 404, matching GET /quiz/open, so an old URL cannot resume them.
    """
    if _source_table(quiz_id) != "quiz_draft":
        raise HTTPException(404, "Quiz not found")
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM quiz_draft WHERE id = type::record($id) AND user_id = $uid "
        "AND created_at > time::now() - <duration>$window LIMIT 1",
        {"id": quiz_id, "uid": user.get("email", ""), "window": f"{RESUME_WINDOW_HOURS}h"},
    ) or []
    row = rows[0] if rows else None
    if row is None:
        raise HTTPException(404, "Quiz not found")
    await ensure_course_access(user, row.get("course_code") or "")
    return _resume_payload(row)


@router.delete("/quiz/open/{quiz_id}")
async def discard_open_quiz(quiz_id: str, user: dict = Depends(get_current_user_from_request)):
    """Throw away an unsaved quiz (the student chose not to resume it)."""
    if _source_table(quiz_id) != "quiz_draft":
        raise HTTPException(404, "Quiz not found")
    db = await get_db()
    result = await db.query(
        "DELETE quiz_draft WHERE id = type::record($id) AND user_id = $uid RETURN BEFORE",
        {"id": quiz_id, "uid": user.get("email", "")},
    )
    if not result:
        raise HTTPException(404, "Quiz not found")
    return {"status": "discarded"}


@router.get("/quiz/saved")
async def list_saved_quizzes(course: str = Query(...), user: dict = Depends(get_current_user_from_request)):
    course_code = validate_course_code(course)
    await ensure_course_access(user, course_code)
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM quiz WHERE course_code = $cc AND user_id = $uid ORDER BY created_at DESC",
        {"cc": course_code, "uid": user["email"]},
    )
    rows = rows or []
    # A retake is saved with draft_id = the quiz it retook; follow that chain to the first attempt so
    # the history can show one row per quiz. If a link was deleted, its id still groups the rest.
    by_id = {str(r["id"]): r for r in rows}

    def root_of(r: dict) -> str:
        rid, seen = str(r["id"]), set()
        while rid not in seen:
            seen.add(rid)
            parent = str(by_id[rid].get("draft_id") or "") if rid in by_id else ""
            if _source_table(parent) != "quiz":
                return rid
            rid = parent
        return rid

    # Never send stored questions here: they hold the answer key, and a retake reuses the same
    # questions, so exposing them would defeat server-side grading. Retake loads from the server.
    return [
        {
            "id": str(r["id"]),
            "root_id": root_of(r),
            "retake": _source_table(str(r.get("draft_id") or "")) == "quiz",
            "avg_latency_ms": _avg_latency(list(r.get("questions") or [])),
            "course_code": r.get("course_code"),
            "topic": r.get("topic"),
            "score": r.get("score"),
            "total": r.get("total"),
            "question_count": len(r.get("questions") or []),
            "bloom_levels": r.get("bloom_levels"),
            "created_at": str(r.get("created_at")) if r.get("created_at") else None,
        }
        for r in rows
    ]


@router.get("/quiz/saved/{quiz_id}")
async def get_saved_quiz(quiz_id: str, user: dict = Depends(get_current_user_from_request)):
    """Questions of one saved quiz for a retake, without the answer key: /quiz/answer reveals it
    per question and /quiz/save grades against the stored copy."""
    if _source_table(quiz_id) != "quiz":
        raise HTTPException(404, "Quiz not found")
    row = await _load_source_row(quiz_id, user.get("email", ""))
    if row is None:
        raise HTTPException(404, "Quiz not found")
    await ensure_course_access(user, row.get("course_code") or "")
    return {
        "quiz_id": str(row["id"]),
        "topic": row.get("topic"),
        "bloom_levels": row.get("bloom_levels") or [],
        "questions": _public_questions(list(row.get("questions") or [])),
    }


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
