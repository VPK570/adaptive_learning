from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth import get_current_user_from_request
from app.config import settings
from app.courses import build_course_context, ensure_course_access
from app.db import get_db
from app.events import log_event
from app.knowledge_state import BLOOM_LABELS, KnowledgeStateManager
from app.llm_json import safe_json_parse
from app.planner import heuristic_topic
from app.provider_router import router as client
from app.schemas import FlashcardRequest, RecordFlashcardRequest, SaveFlashcardRequest
from app.validation import MAX_TOPIC_LENGTH, sanitize_text, validate_course_code

router = APIRouter()


def _card_outcomes(cards: list[dict], results: list[bool]) -> list[tuple[int, bool]]:
    if len(cards) != len(results):
        raise ValueError("results must match the saved card count")
    outcomes = []
    for card, known in zip(cards, results):
        try:
            bloom = int(card.get("bloom_level") or 1)
        except (TypeError, ValueError):
            bloom = 1
        outcomes.append((min(6, max(1, bloom)), bool(known)))
    return outcomes


@router.post("/flashcards")
async def generate_flashcards(
    body: FlashcardRequest,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)

    all_chunks = await request.app.state.rag.retrieve_many(
        [topic, f"{topic} key concepts and definitions"], course_code=course_code, top_k=5)

    if not all_chunks:
        raise HTTPException(404, "No materials found to generate flashcards.")

    chunks = all_chunks[:10]
    context = "\n".join(c["text"] for c in chunks if c.get("text"))

    bloom_instruction = ""
    if body.bloom_levels:
        labels = [BLOOM_LABELS.get(bl, f"Level {bl}") for bl in body.bloom_levels]
        bloom_instruction = f" Generate flashcards at these Bloom's Taxonomy levels: {', '.join(labels)}."

    prompt = f"""Based on the following course materials, generate {body.count} flashcards for the topic: {topic}.
{bloom_instruction}Return ONLY a JSON array of objects, each with 'question', 'answer', and 'bloom_level' (integer 1-6) fields.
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

    result = safe_json_parse(response)
    if isinstance(result, dict):
        result = result.get("flashcards") or result.get("cards")
    if not isinstance(result, list):
        raise HTTPException(502, "Flashcard generation failed. Please try again.")
    return [c for c in result if isinstance(c, dict) and c.get("question") and c.get("answer")]


@router.post("/flashcards/save")
async def save_flashcards(
    body: SaveFlashcardRequest,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)
    user_email = user.get("email", "")
    course_ctx = await build_course_context(course_code)
    match = heuristic_topic(topic, course_ctx.get("topic_names") or [])
    topic = match if match != "general" else topic

    db = await get_db()
    result = await db.query(
        "CREATE flashcard_set CONTENT { user_id: $uid, course_code: $cc, topic: $t, cards: $c, created_at: time::now() }",
        {"uid": user_email, "cc": course_code, "t": topic, "c": body.cards},
    )
    return {"id": str(result[0]["id"]) if result else None, "status": "saved"}


@router.get("/flashcards/saved")
async def list_saved_flashcards(course: str = Query(...), user: dict = Depends(get_current_user_from_request)):
    course_code = validate_course_code(course)
    await ensure_course_access(user, course_code)
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM flashcard_set WHERE course_code = $cc AND user_id = $uid ORDER BY created_at DESC",
        {"cc": course_code, "uid": user["email"]},
    )
    return [
        {
            "id": str(r["id"]),
            "course_code": r.get("course_code"),
            "topic": r.get("topic"),
            "cards": r.get("cards"),
            "times_studied": r.get("times_studied") or 0,
            "best_recall": r.get("best_recall"),
            "last_recall": r.get("last_recall"),
            "created_at": str(r.get("created_at")) if r.get("created_at") else None,
        }
        for r in (rows or [])
    ]


@router.post("/flashcards/saved/{set_id}/record")
async def record_flashcard_study(
    set_id: str,
    body: RecordFlashcardRequest,
    user: dict = Depends(get_current_user_from_request),
):
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM flashcard_set WHERE id = type::record($id) AND user_id = $uid",
        {"id": set_id, "uid": user["email"]},
    ) or []
    if not rows:
        raise HTTPException(404, "Flashcard set not found or not owned by you")
    if body.results is not None and len(body.results) != body.total:
        raise HTTPException(400, "results must match total")
    known_count = sum(body.results) if body.results is not None else body.known_count
    recall = round(known_count / body.total * 100)
    current = rows[0]
    outcomes = None
    if body.results is not None:
        try:
            outcomes = _card_outcomes(current.get("cards") or [], body.results)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    times = (current.get("times_studied") or 0) + 1
    best = max(current.get("best_recall") or 0, recall)
    await db.query(
        "UPDATE flashcard_set SET times_studied = $ts, best_recall = $br, last_recall = $lr WHERE id = type::record($id) AND user_id = $uid",
        {"id": set_id, "uid": user["email"], "ts": times, "br": best, "lr": recall},
    )
    if outcomes:
        ks = KnowledgeStateManager()
        topic = current.get("topic") or "general"
        for bloom_level, is_correct in outcomes:
            await ks.update_state(
                user["email"], current["course_code"], topic, bloom_level, is_correct, source="flashcard"
            )
    await log_event(user["email"], current.get("course_code"), "flashcards_studied",
                    {"topic": current.get("topic"), "recall": recall, "total": body.total,
                     "per_card": body.results is not None})
    return {"id": set_id, "times_studied": times, "best_recall": best, "last_recall": recall, "status": "recorded"}


@router.delete("/flashcards/saved/{set_id}")
async def delete_saved_flashcards(set_id: str, user: dict = Depends(get_current_user_from_request)):
    db = await get_db()
    result = await db.query(
        "DELETE flashcard_set WHERE id = type::record($id) AND user_id = $uid RETURN BEFORE",
        {"id": set_id, "uid": user["email"]},
    )
    if not result:
        raise HTTPException(404, "Flashcard set not found or not owned by you")
    return {"status": "deleted"}
