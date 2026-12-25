import logging
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app import evidence
from app.adaptive import get_due_reviews, recommend_practice
from app.auth import get_current_user_from_request
from app.bloom_classifier import classify_bloom_levels
from app.config import settings
from app.courses import (
    TransactionError,
    build_course_context,
    course_topic_by_id,
    ensure_course_access,
    run_transaction,
)
from app.db import get_db
from app.events import log_event
from app.item_updates import current_items, follow_questions
from app.knowledge_state import BLOOM_LABELS, _as_dt
from app.llm_calls import bind_llm_context
from app.llm_json import safe_json_parse
from app.note_sources import PROMPT_FIELDS, attach_sources, numbered
from app.planner import heuristic_topic
from app.practice_items import MAX_LATENCY_MS, RESUME_WINDOW_HOURS, _valid_questions, shared_text
from app.provider_router import router as client
from app.rewards import award, item_key, merge_summaries, quiz_points
from app.roadmap import StepLockedError, finish_step, progress_key, require_skip, skip_needs, skip_unit
from app.schemas import AdaptiveQuizRequest, AnswerQuestionRequest, QuizRequest, SaveQuizRequest
from app.unit_personal import personal_copies, personal_version
from app.validation import MAX_TOPIC_LENGTH, sanitize_text, validate_course_code

logger = logging.getLogger(__name__)

router = APIRouter()

# Fewer new questions than this make no quiz of their own (#207).
MIN_UNIT_QUESTIONS = 3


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


def is_record_id(value: str, *tables: str) -> bool:
    """Whether a client-sent id names a record of one of `tables`. Anything else would make
    type::record() fail the whole query, i.e. a 500 instead of a 404."""
    table, _, key = (value or "").partition(":")
    return table in tables and re.fullmatch(r"\w+|⟨[^⟨⟩\\]+⟩", key) is not None


def _normalize_topic(topic: str, syllabus: list[str]) -> str:
    """Key knowledge-tracing state on the syllabus topic when the free-text topic matches one,
    so quiz evidence and chat (which the planner maps to syllabus topics) share one model."""
    match = heuristic_topic(topic, syllabus)
    return match if match != "general" else topic


def _public_questions(questions: list[dict]) -> list[dict]:
    """What a student sees before answering: no answer key, explanation or source (its quote can
    give the answer away). They stay in the stored draft and are revealed per question by /quiz/answer
    (which locks that answer) or for the whole quiz by /quiz/save. `q_index` is the question's place in the
    draft: it has gaps where faculty took a question out (#209). Questions of a unit also name their item."""
    out = []
    for i, q in enumerate(questions):
        if q.get("removed"):
            continue
        out.append({
            "question": q.get("question", ""),
            "options": q.get("options", []),
            "bloom_level": q.get("bloom_level"),
            "q_index": i,
            "user_answer_index": -1,
            "is_correct": False,
            **({"item_id": q["item_id"], "rev": q.get("rev")} if q.get("item_id") else {}),
        })
    return out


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
    context = numbered(chunks, max_chars=1500)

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
{PROMPT_FIELDS}
Ensure the JSON is complete and valid. Do not truncate the output.

MATERIALS:
{context}
"""
    try:
        response = await client.chat(
            [{"role": "user", "content": prompt}],
            model=settings.QUIZ_MODEL,
            temperature=0.3,
            max_tokens=4096,
            purpose="quiz",
        )
    except ValueError as e:  # provider failure: its message is not for students
        logger.warning("quiz generation failed: %s", e)
        raise HTTPException(502, "Quiz generation failed. Please try again.") from e
    questions = _valid_questions(safe_json_parse(response), count)
    if not questions:
        raise HTTPException(502, "Quiz generation failed. Please try again.")
    questions = await attach_sources(questions, chunks, course_code)

    if settings.BLOOM_VALIDATION_ENABLED:
        detected = await classify_bloom_levels([q["question"] for q in questions])
        for i, d in enumerate(detected):
            if d is not None:
                questions[i]["bloom_level"] = d
    return questions


_CREATE_DRAFT = (
    "CREATE quiz_draft CONTENT { user_id: $uid, course_code: $cc, topic: $t, questions: $q, adaptive: $a, "
    "reason: $r, answers: $ans, latencies: $lat, retake_of: $ro, bloom_levels: $bls, unit_id: $unit, "
    "skip: $skip, created_at: time::now() } RETURN id")


def _draft(user_email: str, course_code: str, topic: str, questions: list[dict],
           adaptive: bool, reason: str | None = None, retake_of: str | None = None,
           bloom_levels: list[int] | None = None, unit_id: str | None = None, skip: bool = False) -> dict:
    """The parameters of _CREATE_DRAFT."""
    return {"uid": user_email, "cc": course_code, "t": topic, "q": questions, "a": adaptive, "r": reason,
            "ans": [-1] * len(questions), "lat": [None] * len(questions), "ro": retake_of, "bls": bloom_levels or [],
            "unit": unit_id, "skip": skip}


async def _store_draft(*args, **kwargs) -> str:
    """An attempt in progress, see ``_draft``. Answers lock on first submission (/quiz/answer), for first
    attempts and retakes alike, so a revealed key can never be used to change an answer."""
    res = await (await get_db()).query(_CREATE_DRAFT, _draft(*args, **kwargs))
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
    return source_id.split(":", 1)[0] if is_record_id(source_id, "quiz_draft", "quiz") else ""


async def _load_source_row(source_id: str, user_email: str) -> dict | None:
    if not _source_table(source_id):
        return None
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM type::record($id) WHERE user_id = $uid",
        {"id": source_id, "uid": user_email},
    ) or []
    return rows[0] if rows else None


async def _follow(row: dict) -> dict:
    """A quiz in progress with what faculty changed in its questions meanwhile (#209)."""
    db = await get_db()
    for _ in range(5):
        stored = list(row.get("questions") or [])
        questions = follow_questions(stored, _locked_answers(row, len(stored)), await current_items(stored))
        if questions is None:
            return row
        saved = await db.query("UPDATE type::record($id) SET questions = $q WHERE answers = $answers RETURN AFTER",
                               {"id": str(row["id"]), "q": questions, "answers": row.get("answers")})
        if saved:
            return saved[0]
        # It was answered, or handed in, at the same time.
        fresh = await _load_source_row(str(row["id"]), row["user_id"])
        if fresh is None:
            return row
        row = fresh
    return row


def _asked(row: dict) -> bool:
    """Whether a draft still has questions. Faculty may have taken out all of them."""
    return any(not q.get("removed") for q in row.get("questions") or [])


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


def _answer_index(raw, options: list) -> int:
    """The option a client says it picked, or -1 (unanswered) for anything that is not one."""
    try:
        index = int(raw)
    except (TypeError, ValueError, OverflowError):
        return -1
    return index if 0 <= index < len(options) else -1


@router.post("/quiz/answer")
async def answer_question(
    body: AnswerQuestionRequest,
    user: dict = Depends(get_current_user_from_request),
):
    """Grade one question for immediate feedback. On a first attempt (quiz_draft) the first answer
    is locked, so the revealed key cannot be used to change it before /quiz/save."""
    user_email = user.get("email", "")
    if _source_table(body.quiz_id) != "quiz_draft":
        # Saved quizzes are retaken through POST /quiz/saved/{id}/retake, which starts a draft.
        raise HTTPException(409, "Start a retake before answering this quiz")
    row = await _load_source_row(body.quiz_id, user_email)
    if row is None:
        raise HTTPException(404, "Quiz not found")
    await ensure_course_access(user, row.get("course_code") or "")
    row = await _follow(row)
    if not 0 <= body.q_index < len(row.get("questions") or []):
        raise HTTPException(400, "Question index out of range")

    answer = body.answer_index
    client_latency = _clamp_latency(body.latency_ms) if body.latency_ms is not None else None
    locked_now: dict | None = None
    db = await get_db()
    for _ in range(5):
        questions = list(row["questions"])
        q = questions[body.q_index]
        locked = _locked_answers(row, len(questions))
        if locked[body.q_index] >= 0:
            answer = locked[body.q_index]
            break
        # The answer was to something else than what is stored now: the page loads the quiz again.
        if q.get("removed"):
            raise HTTPException(409, "Your faculty has just taken this question out")
        if body.rev is not None and body.rev != q.get("rev"):
            raise HTTPException(409, "Your faculty has just corrected this question. Here is the new version.")
        if body.answer_index >= len(q.get("options") or []):
            raise HTTPException(400, "Answer index out of range")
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
            "(answers = $old OR answers = NONE) AND (questions[$i].rev ?? -1) = $rev "
            "AND !questions[$i].removed RETURN AFTER",
            {"id": body.quiz_id, "uid": user_email, "new": new, "lat": latencies, "i": body.q_index, "rev": q.get("rev", -1),
             "old": row.get("answers") if isinstance(row.get("answers"), list) else locked},
        )
        if updated:
            locked_now = updated[0] if isinstance(updated, list) else updated
            break
        row = await _load_source_row(body.quiz_id, user_email)
        if row is None:
            raise HTTPException(404, "Quiz not found")
        row = await _follow(row)
    else:
        raise HTTPException(409, "Could not record the answer, please retry")

    if locked_now is not None:
        options = q.get("options") or []
        ci = q.get("correct_index")
        await log_event(user_email, row.get("course_code"), "quiz_question_answered", {
            "quiz_id": body.quiz_id, "q_index": body.q_index, "item_id": item_key(shared_text(q)),
            "topic": q.get("topic") or row.get("topic"), "bloom": q.get("bloom_level"), "adaptive": bool(row.get("adaptive")),
            "retake": bool(row.get("retake_of")),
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
        "source": q.get("source"),
    }


async def _saved_result(draft_id: str, user_email: str, course_code: str) -> dict | None:
    """The /quiz/save response for a draft that was already saved, or None. The XP for the answers was
    paid by the save that stored the quiz."""
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM quiz WHERE user_id = $uid AND course_code = $cc AND draft_id = $did LIMIT 1",
        {"uid": user_email, "cc": course_code, "did": draft_id},
    )
    if not rows:
        return None
    quiz = rows[0]
    # Nothing, unless the request that saved it was cut short before it got here.
    step_reward = await _finish_unit_quiz(user_email, course_code, quiz)
    return {"status": "saved", **_result(quiz), "rewards": step_reward, "step_reward": step_reward}


def _result(quiz: dict) -> dict:
    """A saved quiz with the answers and the key, as after /quiz/save. `skip` is only there for a skip
    quiz: did it skip the unit, and how many right answers that takes."""
    questions = quiz.get("questions") or []
    needed = skip_needs(quiz["total"])
    return {"id": str(quiz["id"]), "score": quiz["score"], "total": quiz["total"], "questions": questions,
            "avg_latency_ms": _avg_latency(questions),
            "skip": {"passed": quiz["score"] >= needed, "needed": needed} if quiz.get("skip") else None}


async def _finish_unit_quiz(user_email: str, course_code: str, quiz: dict) -> dict | None:
    """Any score finishes the quiz of a unit, as long as every question was answered (#206). A skip quiz
    needs a good one, and changes nothing otherwise (#207). Returns what the step earned, if anything."""
    unit_id, graded = quiz.get("unit_id"), quiz.get("questions") or []
    if not unit_id:
        return None
    if quiz.get("skip"):
        passed = graded and quiz["score"] >= skip_needs(quiz["total"])
        return await skip_unit(course_code, user_email, unit_id) if passed else None
    if any(q.get("user_answer_index", -1) < 0 for q in graded):
        return None
    try:
        return await finish_step(course_code, user_email, unit_id, "quiz")
    except (LookupError, StepLockedError):
        logger.info("quiz of %s finished, but the unit was changed meanwhile", unit_id)
        return None


async def _claim_and_store(draft_id: str, user_email: str, quiz: dict) -> str | None:
    """Turn a draft into a saved quiz in one transaction and return the quiz's id: of two concurrent
    saves only one finds the draft (the other gets None), and a failed write leaves the draft in
    place so the student can save again."""
    try:
        results = await run_transaction(
            await get_db(),
            "BEGIN TRANSACTION; "
            "LET $claimed = (DELETE type::record($id) WHERE user_id = $uid RETURN BEFORE); "
            "IF array::len($claimed) = 0 { THROW 'quiz_already_saved' }; "
            "LET $saved = (CREATE quiz CONTENT object::extend($quiz, "
            "{ created_at: time::now(), completed_at: time::now() })); "
            "RETURN { saved_id: $saved[0].id }; "
            "COMMIT TRANSACTION;",
            {"id": draft_id, "uid": user_email, "quiz": quiz},
        )
    except TransactionError as e:
        if "quiz_already_saved" in str(e):
            return None
        raise
    return next(str(r["result"]["saved_id"]) for r in results
                if isinstance(r.get("result"), dict) and r["result"].get("saved_id"))


@router.post("/quiz/save")
async def save_quiz(
    body: SaveQuizRequest,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    """Grade and store an attempt. Idempotent per draft: a repeat (the first response was lost, or a
    double submit) returns the stored result without touching mastery, XP or the event log again."""
    ks = request.app.state.knowledge_state
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)
    user_email = user.get("email", "")

    if not body.quiz_id:
        # Without a quiz id there is no stored answer key to grade against, and client-reported
        # correctness/score is never trusted.
        raise HTTPException(400, "quiz_id is required")
    if _source_table(body.quiz_id) != "quiz_draft":
        raise HTTPException(409, "Start a retake before saving this quiz")
    row = await _load_source_row(body.quiz_id, user_email)
    if row is None:
        saved = await _saved_result(body.quiz_id, user_email, course_code)
        if saved:
            return saved
    if row is None or (row.get("course_code") and row.get("course_code") != course_code):
        raise HTTPException(404, "Quiz not found")
    row = await _follow(row)
    stored = list(row.get("questions") or [])
    if stored and not _asked(row):
        raise HTTPException(409, "Your faculty has taken out all questions of this quiz")
    topic = row.get("topic") or topic
    retake = bool(row.get("retake_of"))

    # By the place each question says it has, else in order: the page doesn't show questions that were taken out.
    sent = {q["q_index"] if isinstance(q.get("q_index"), int) else i: q for i, q in enumerate(body.questions)}
    live = [i for i, q in enumerate(stored) if not q.get("removed")]
    if len(body.questions) != len(stored) and not set(live) <= sent.keys():
        raise HTTPException(400, "Answer count does not match the quiz")
    answers = [sent.get(i, {}).get("user_answer_index", -1) for i in range(len(stored))]
    # What /quiz/answer locked (its key was already revealed) wins over what the client sends now,
    # and so does the time recorded with it.
    locked = _locked_answers(row, len(stored))
    answers = [lk if lk >= 0 else a for lk, a in zip(locked, answers)]
    latencies = [r if r is not None else _clamp_latency(sent.get(i, {}).get("latency_ms"))
                 for i, r in enumerate(_stored_latencies(row, len(stored)))]

    # Grade only from the stored key; client is_correct/score are ignored.
    graded: list[dict] = []
    for q, raw, latency in ((stored[i], answers[i], latencies[i]) for i in live):
        ans = _answer_index(raw, q.get("options") or [])
        graded.append({**q, "user_answer_index": ans, "is_correct": ans >= 0 and ans == q.get("correct_index"),
                       **({"latency_ms": latency} if ans >= 0 and latency is not None else {})})

    score = sum(1 for q in graded if q.get("is_correct"))
    source = "quiz_retake" if retake else "quiz"

    adaptive = bool(row.get("adaptive", body.adaptive))
    quiz = {
        "user_id": user_email, "course_code": course_code, "topic": topic,
        "bloom_levels": body.bloom_levels or row.get("bloom_levels") or [], "questions": graded,
        "score": score, "total": len(graded), "draft_id": body.quiz_id, "adaptive": adaptive,
        **({"retake_of": row["retake_of"]} if retake else {}),
        **({"unit_id": row["unit_id"]} if row.get("unit_id") else {}),
        **({"skip": True} if row.get("skip") else {}),
    }
    saved_id = await _claim_and_store(body.quiz_id, user_email, quiz)
    if saved_id is None:  # a concurrent save of the same draft won
        saved = await _saved_result(body.quiz_id, user_email, course_code)
        if saved:
            return saved
        raise HTTPException(404, "Quiz not found")
    step_reward = await _finish_unit_quiz(user_email, course_code, quiz)
    now = datetime.now(timezone.utc)
    answered = await evidence.quiz_answers(user_email, body.quiz_id)
    times = {i: _as_dt(a.get("timestamp")) or now for i, a in answered.items()}
    turns = await evidence.recent_help(user_email, course_code, min(times.values(), default=now))
    for i, q in zip(live, graded):
        bloom_level = q.get("bloom_level")
        if q.get("user_answer_index", -1) < 0:
            continue  # unanswered: no evidence either way
        if isinstance(bloom_level, int) and 1 <= bloom_level <= 6:
            about = q.get("topic") or topic  # the questions of a unit are on several topics
            try:
                await ks.update_state(user_email, course_code, about, bloom_level, bool(q.get("is_correct")),
                                      source=source, item_id=item_key(shared_text(q)), evidence={
                                          **evidence.help_before(turns, about, times.get(i, now)),
                                          "latency_ms": answered.get(i, {}).get("latency_ms"),
                                          "quiz_id": saved_id, "q_index": i, "adaptive": adaptive,
                                      })
            except Exception:
                # The quiz is saved; one lost observation must not turn that into an error.
                logger.exception("mastery update failed (quiz=%s, topic=%s)", saved_id, about)
    await log_event(user_email, course_code, "quiz_completed", {
        "quiz_id": saved_id, "source_id": body.quiz_id, "retake_of": row.get("retake_of"),
        "topic": topic, "score": score, "total": len(graded), "trusted": True, "retake": retake,
        "adaptive": adaptive, "skip": bool(row.get("skip")),
        "items": [{"item_id": item_key(shared_text(q)), "bloom": q.get("bloom_level"),
                   "answer": q.get("user_answer_index"), "correct": bool(q.get("is_correct")),
                   "latency_ms": q.get("latency_ms")} for q in graded],
    })
    rewards = merge_summaries(step_reward, await _award_quiz(user, course_code, graded, saved_id, retake))
    return {"status": "saved", **_result({**quiz, "id": saved_id}), "rewards": rewards, "step_reward": step_reward}


async def _award_quiz(user: dict, course_code: str, graded: list[dict], quiz_id: str, retake: bool) -> dict | None:
    """XP for a graded quiz (#99). Each question pays 5 x Bloom the first time it is answered right,
    ever (keyed by its text), so a retake or a replayed save earns nothing new. Completing the quiz
    counts toward the streak and the quiz badges; a quiz handed in with every question blank is
    not activity and counts toward nothing."""
    if all(q.get("user_answer_index", -1) < 0 for q in graded):
        return None
    summary = None
    for q in graded:
        if q.get("is_correct"):
            summary = merge_summaries(summary, await award(
                user, course_code, "quiz_correct", quiz_points(q.get("bloom_level")),
                "quiz_question", item_key(shared_text(q)),
            ))
    perfect = not retake and len(graded) >= 3 and all(q.get("is_correct") for q in graded)
    return merge_summaries(summary, await award(
        user, course_code, "quiz_completed", 0, "quiz", quiz_id, badge_context={"perfect_quiz": perfect},
    ))


def _resume_payload(row: dict) -> dict:
    """An open quiz as the student left it: answered questions carry their result, key,
    explanation and source (already revealed by /quiz/answer); unanswered ones carry no key."""
    stored = list(row.get("questions") or [])
    answers = _locked_answers(row, len(stored))
    latencies = _stored_latencies(row, len(stored))
    questions = _public_questions(stored)
    for out in questions:
        q, ans, lat = (of[out["q_index"]] for of in (stored, answers, latencies))
        if ans >= 0:
            out.update({"user_answer_index": ans, "is_correct": ans == q.get("correct_index"),
                        "correct_index": q.get("correct_index"), "explanation": q.get("explanation", ""),
                        "source": q.get("source"), "latency_ms": lat})
    return {
        "quiz_id": str(row["id"]),
        "course_code": row.get("course_code"),
        "topic": row.get("topic"),
        "adaptive": bool(row.get("adaptive")),
        "retake": bool(row.get("retake_of")),
        "skip": bool(row.get("skip")),
        "reason": row.get("reason"),
        "bloom_levels": row.get("bloom_levels") or [],
        "answered": sum(1 for a in answers if a >= 0),
        "total": len(questions),
        "created_at": str(row.get("created_at")) if row.get("created_at") else None,
        "questions": questions,
    }


def _copies(items: list[dict], personal: dict | None = None) -> list[dict]:
    """Questions of a unit as a quiz stores them, easy ones first. The student's own version (#211) can
    change their words and the order within a level."""
    return sorted(personal_copies(items, personal), key=lambda q: q["bloom_level"])


_MY_UNIT = "WHERE user_id = $uid AND course_code = $cc AND unit_id = $unit"
# `!!skip`: drafts from before units could be skipped have no such field.
_LEFT_OPEN = (f"SELECT * FROM quiz_draft {_MY_UNIT} AND !!skip = $skip "
              "AND created_at > time::now() - <duration>$window ORDER BY created_at DESC LIMIT 1")


async def _left_open(params: dict) -> dict | None:
    """The quiz of a unit that the student left open. One without any questions left is thrown away, and a
    skip quiz then gives the student's one try back: they never got to use it."""
    db = await get_db()
    rows = await db.query(_LEFT_OPEN, params)
    if not rows:
        return None
    row = await _follow(rows[0])
    if _asked(row):
        return row
    await run_transaction(
        db,
        """BEGIN TRANSACTION;
        LET $gone = DELETE $id RETURN BEFORE;
        IF $skip AND array::len($gone) > 0 {
            UPDATE unit_progress SET skip_items = NONE WHERE user_id = $uid AND unit_id = $unit;
        };
        COMMIT TRANSACTION;""", {**params, "id": row["id"]})
    return None


async def start_unit_quiz(user_email: str, course_code: str, unit_id: str, title: str, items: list[dict]) -> dict:
    """The quiz of a unit from its shared questions: the one the student left open, else a new attempt.

    It asks what the student hasn't seen the answers of, as after a failed skip quiz. When that is not
    enough for a quiz it asks everything again, as a retake: right answers then prove less (#207)."""
    db = await get_db()
    params = {"uid": user_email, "cc": course_code, "unit": unit_id, "window": f"{RESUME_WINDOW_HOURS}h", "skip": False}
    row = await _left_open(params)
    if not row:
        before = await db.query(f"SELECT id, questions, created_at FROM quiz {_MY_UNIT} ORDER BY created_at DESC", params) or []
        seen = set(await db.query("SELECT VALUE skip_items FROM ONLY type::record('unit_progress', $key)",
                                  {"key": progress_key(user_email, unit_id)}) or [])
        for q in (q for quiz in before for q in quiz["questions"]):
            seen |= {q.get("item_id"), shared_text(q)}
        # Matched by text too: questions that were all made again have new ids.
        new = [i for i in items if str(i["id"]) not in seen and i["question"] not in seen]
        if len(new) >= MIN_UNIT_QUESTIONS:
            items = new
        await _store_draft(user_email, course_code, title[:MAX_TOPIC_LENGTH],
                           _copies(items, await personal_version(user_email, unit_id)), adaptive=False,
                           retake_of=str(before[0]["id"]) if before and items is not new else None, unit_id=unit_id)
        row = (await db.query(_LEFT_OPEN, params))[0]
    return _resume_payload(row)


def _skip_questions(items: list[dict]) -> list[dict]:
    """Every other question, from easy to hard: the rest stays new for the unit's own quiz, should the
    student need it. All of them when half would be too few for a quiz."""
    items = sorted(items, key=lambda i: i["bloom_level"])
    return items[::2] if len(items) // 2 >= MIN_UNIT_QUESTIONS else items


async def start_skip_quiz(user_email: str, course_code: str, unit_id: str, title: str, items: list[dict]) -> dict:
    """The quiz that can skip a unit (#207): the one left open, or the student's only try. Using up the try
    and making the quiz is one transaction, so two tabs can't get two quizzes and answer the second from
    what the first one showed. Raises like ``require_skip``."""
    db = await get_db()
    params = {"uid": user_email, "cc": course_code, "unit": unit_id, "window": f"{RESUME_WINDOW_HOURS}h", "skip": True}
    row = await _left_open(params)
    if not row:
        await require_skip(course_code, user_email, unit_id)
        questions = _copies(_skip_questions(items))
        try:
            await run_transaction(
                db,
                f"""BEGIN TRANSACTION;
                LET $id = type::record('unit_progress', $key);
                IF (SELECT VALUE skip_items FROM ONLY $id) != NONE {{ THROW 'skip_used' }};
                UPSERT $id SET user_id = $uid, course_code = $cc, unit_id = $unit, skip_items = $items;
                {_CREATE_DRAFT};
                COMMIT TRANSACTION;""",
                {"key": progress_key(user_email, unit_id), "items": [q["item_id"] for q in questions],
                 **_draft(user_email, course_code, title[:MAX_TOPIC_LENGTH], questions, adaptive=False,
                          unit_id=unit_id, skip=True)})
        except TransactionError as e:
            if "skip_used" not in str(e):
                raise
        rows = await db.query(_LEFT_OPEN, params)
        if not rows:
            await require_skip(course_code, user_email, unit_id)
        row = rows[0]
    return _resume_payload(row)


@router.get("/quiz/open")
async def latest_open_quiz(course: str = Query(...), user: dict = Depends(get_current_user_from_request)):
    """The student's most recent unsaved quiz in this course, to offer resuming it; null if none. The quiz
    of a unit is picked up from the roadmap instead."""
    course_code = validate_course_code(course)
    await ensure_course_access(user, course_code)
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM quiz_draft WHERE user_id = $uid AND course_code = $cc AND !unit_id "
        "AND created_at > time::now() - <duration>$window ORDER BY created_at DESC LIMIT 1",
        {"uid": user.get("email", ""), "cc": course_code, "window": f"{RESUME_WINDOW_HOURS}h"},
    ) or []
    if not rows:
        return None
    payload = _resume_payload(await _follow(rows[0]))
    if not payload["total"]:
        return None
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
    row = await _follow(rows[0]) if rows else None
    if row is None or not _asked(row):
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
        "SELECT id, course_code, topic, score, total, bloom_levels, created_at, draft_id, retake_of, "
        "array::len(questions ?? []) AS question_count, "
        "questions.*.{ latency_ms, user_answer_index } AS timings "
        "FROM quiz WHERE course_code = $cc AND user_id = $uid ORDER BY created_at DESC",
        {"cc": course_code, "uid": user["email"]},
    )
    rows = rows or []
    # A retake names the quiz it retook; follow that chain to the first attempt so the history can
    # show one row per quiz. If a link was deleted, its id still groups the rest.
    by_id = {str(r["id"]): r for r in rows}

    def parent_of(r: dict) -> str:
        # Retakes saved before `retake_of` existed carry the retaken quiz's id as their draft_id.
        parent = str(r.get("retake_of") or r.get("draft_id") or "")
        return parent if _source_table(parent) == "quiz" else ""

    def root_of(r: dict) -> str:
        rid, seen = str(r["id"]), set()
        while rid not in seen:
            seen.add(rid)
            parent = parent_of(by_id[rid]) if rid in by_id else ""
            if not parent:
                return rid
            rid = parent
        return rid

    # Never send stored questions here: they hold the answer key, and a retake reuses the same
    # questions, so exposing them would defeat server-side grading. Retake loads from the server.
    return [
        {
            "id": str(r["id"]),
            "root_id": root_of(r),
            "retake": bool(parent_of(r)),
            "avg_latency_ms": _avg_latency(r.get("timings") or []),
            "course_code": r.get("course_code"),
            "topic": r.get("topic"),
            "score": r.get("score"),
            "total": r.get("total"),
            "question_count": r.get("question_count") or 0,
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


@router.get("/quiz/saved/{quiz_id}/result")
async def get_quiz_result(quiz_id: str, user: dict = Depends(get_current_user_from_request)):
    """The results page of a quiz the student handed in, to come back to. It has the answer key, which
    /quiz/save showed them already."""
    row = await _load_source_row(quiz_id, user.get("email", "")) if _source_table(quiz_id) == "quiz" else None
    if row is None:
        raise HTTPException(404, "Quiz not found")
    await ensure_course_access(user, row.get("course_code") or "")
    return {**_result(row), "topic": row.get("topic"), "course_code": row.get("course_code"),
            "bloom_levels": row.get("bloom_levels") or []}


@router.post("/quiz/saved/{quiz_id}/retake")
async def start_retake(quiz_id: str, user: dict = Depends(get_current_user_from_request)):
    """Start a retake of a saved quiz: a fresh draft of the same questions, without the answer
    key. Answers lock on first submission, exactly like a first attempt."""
    if _source_table(quiz_id) != "quiz":
        raise HTTPException(404, "Quiz not found")
    user_email = user.get("email", "")
    row = await _load_source_row(quiz_id, user_email)
    if row is None:
        raise HTTPException(404, "Quiz not found")
    course_code = row.get("course_code") or ""
    await ensure_course_access(user, course_code)
    # Strip the previous attempt's grading; keep the key server-side only.
    questions = [{k: v for k, v in q.items() if k not in ("user_answer_index", "is_correct")}
                 for q in (row.get("questions") or []) if isinstance(q, dict)]
    # As faculty have them now: nothing in a new attempt is answered yet.
    questions = follow_questions(questions, [-1] * len(questions), await current_items(questions)) or questions
    questions = [q for q in questions if not q.get("removed")]
    if not questions:
        raise HTTPException(400, "This quiz has no questions to retake")
    draft_id = await _store_draft(user_email, course_code, row.get("topic") or "", questions,
                                  adaptive=bool(row.get("adaptive")), retake_of=str(row["id"]),
                                  bloom_levels=row.get("bloom_levels") or [],
                                  # A skip quiz can't be tried again: repeated, it is free practice.
                                  unit_id=None if row.get("skip") else row.get("unit_id"))
    return {
        "quiz_id": draft_id,
        "topic": row.get("topic"),
        "bloom_levels": row.get("bloom_levels") or [],
        "questions": _public_questions(questions),
    }


@router.delete("/quiz/saved/{quiz_id}")
async def delete_saved_quiz(quiz_id: str, user: dict = Depends(get_current_user_from_request)):
    if _source_table(quiz_id) != "quiz":
        raise HTTPException(404, "Quiz not found or not owned by you")
    db = await get_db()
    result = await db.query(
        "DELETE type::record($id) WHERE user_id = $uid RETURN BEFORE",
        {"id": quiz_id, "uid": user["email"]},
    )
    if not result:
        raise HTTPException(404, "Quiz not found or not owned by you")
    return {"status": "deleted"}
