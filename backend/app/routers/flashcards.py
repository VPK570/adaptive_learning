import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth import get_current_user_from_request
from app.config import settings
from app.courses import build_course_context, ensure_course_access
from app.db import get_db
from app.knowledge_state import BLOOM_LABELS, KnowledgeStateManager
from app.learning_data import bind_llm_context, item_key, previous_attempt, record_event
from app.llm_json import safe_json_parse
from app.provider_router import router as client
from app.query_enhancer import enhanced_queries
from app.rewards import FLASHCARD_XP, award, today_utc
from app.schemas import FlashcardRequest, FlashcardReviewRequest, RecordFlashcardRequest, SaveFlashcardRequest
from app.validation import MAX_TOPIC_LENGTH, sanitize_id, sanitize_text, validate_course_code

router = APIRouter()


def _card_outcomes(cards: list[dict], results: list[bool]) -> list[tuple[int, bool]]:
    if len(cards) != len(results):
        raise ValueError("results must match the saved card count")
    return [(_card_bloom(card), bool(known)) for card, known in zip(cards, results)]


@router.post("/flashcards")
async def generate_flashcards(
    body: FlashcardRequest,
    request: Request,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    bind_llm_context(user["email"], course_code)
    topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)

    course_ctx = await build_course_context(course_code)
    search_queries = list(dict.fromkeys(await enhanced_queries(topic, course_ctx) + [topic]))

    all_chunks = await request.app.state.rag.retrieve_many(search_queries, course_code=course_code, top_k=5)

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
        purpose="flashcards",
    )

    result = safe_json_parse(response)
    if result is None:
        raise HTTPException(500, "Failed to generate valid JSON for flashcards.")
    return result


@router.post("/flashcards/save")
async def save_flashcards(
    body: SaveFlashcardRequest,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)
    user_email = user.get("email", "")

    from app.db import get_db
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


async def _load_set(set_id: str, user_email: str) -> dict:
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM flashcard_set WHERE id = type::record($id) AND user_id = $uid",
        {"id": set_id, "uid": user_email},
    ) or []
    if not rows:
        raise HTTPException(404, "Flashcard set not found or not owned by you")
    return rows[0]


def _card_bloom(card: dict) -> int:
    try:
        bloom = int(card.get("bloom_level") or 1)
    except (TypeError, ValueError):
        bloom = 1
    return min(6, max(1, bloom))


async def _review_card(
    flashcard_set: dict, card_index: int, known: bool, user: dict, session_id: str,
    latency_ms: int | None = None, client_ts: str | None = None,
) -> dict:
    """Log one card review, update mastery and award XP. A repeat of the same card in the same
    session is ignored; XP is given at most once per card per UTC day."""
    user_email = user["email"]
    cards = flashcard_set.get("cards") or []
    card = cards[card_index] if isinstance(cards[card_index], dict) else {}
    item_id = item_key(str(card.get("question", "")))
    db = await get_db()
    dup = await db.query(
        "SELECT id FROM learning_event WHERE user_id = $uid AND item_id = $iid "
        "AND event_type = 'flashcard_reviewed' AND session_id = $sid LIMIT 1",
        {"uid": user_email, "iid": item_id, "sid": session_id},
    ) or []
    if dup:
        return {"card_index": card_index, "recorded": False, "rewards": None}
    attempt_no, retry_of = await previous_attempt(user_email, item_id, "flashcard_reviewed")
    course_code = flashcard_set.get("course_code", "")
    topic = flashcard_set.get("topic") or "general"
    bloom = _card_bloom(card)
    await record_event(
        user_email, course_code, "flashcard_reviewed",
        session_id=session_id, topic_id=topic, bloom_level=bloom, item_id=item_id,
        attempt_no=attempt_no, retry_of=retry_of, is_correct=known,
        answer_given="good" if known else "again", latency_ms=latency_ms, source="flashcard",
        metadata={"set_id": str(flashcard_set.get("id")), "card_index": card_index, "client_ts": client_ts},
    )
    await KnowledgeStateManager().update_state(user_email, course_code, topic, bloom, known, source="flashcard")
    reward = await award(
        user, course_code, "flashcard_review", FLASHCARD_XP, "flashcard_card_day",
        f"{item_id}:{today_utc().isoformat()}",
    )
    return {"card_index": card_index, "recorded": True, "attempt_no": attempt_no, "rewards": reward}


@router.post("/flashcards/saved/{set_id}/review")
async def review_flashcard(
    set_id: str,
    body: FlashcardReviewRequest,
    user: dict = Depends(get_current_user_from_request),
):
    current = await _load_set(set_id, user["email"])
    cards = current.get("cards") or []
    if body.card_index >= len(cards):
        raise HTTPException(400, "card_index out of range")
    session_id = sanitize_id(body.session_id) if body.session_id else f"fc-{uuid.uuid4().hex[:12]}"
    result = await _review_card(
        current, body.card_index, body.rating == "good", user, session_id,
        latency_ms=body.latency_ms, client_ts=body.client_ts,
    )
    return {**result, "rating": body.rating, "session_id": session_id}


@router.post("/flashcards/saved/{set_id}/record")
async def record_flashcard_study(
    set_id: str,
    body: RecordFlashcardRequest,
    user: dict = Depends(get_current_user_from_request),
):
    """Update the set's study aggregates. Per-card data goes through /review; `results` is the
    older all-at-once form and is logged as one review per card."""
    current = await _load_set(set_id, user["email"])
    if body.results is not None and len(body.results) != body.total:
        raise HTTPException(400, "results must match total")
    if body.results is not None:
        try:
            _card_outcomes(current.get("cards") or [], body.results)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    known_count = sum(body.results) if body.results is not None else body.known_count
    if known_count > body.total:
        raise HTTPException(400, "known_count cannot exceed total")
    recall = round(known_count / body.total * 100)
    times = (current.get("times_studied") or 0) + 1
    best = max(current.get("best_recall") or 0, recall)
    db = await get_db()
    await db.query(
        "UPDATE flashcard_set SET times_studied = $ts, best_recall = $br, last_recall = $lr WHERE id = type::record($id) AND user_id = $uid",
        {"id": set_id, "uid": user["email"], "ts": times, "br": best, "lr": recall},
    )
    reward = None
    if body.results is not None:
        session_id = sanitize_id(body.session_id) if body.session_id else f"fc-{uuid.uuid4().hex[:12]}"
        for idx, known in enumerate(body.results):
            reviewed = await _review_card(current, idx, bool(known), user, session_id)
            if reviewed.get("rewards"):
                gained = (reward or {}).get("xp_awarded", 0) + reviewed["rewards"]["xp_awarded"]
                badges = (reward or {}).get("new_badges", []) + reviewed["rewards"]["new_badges"]
                reward = {**reviewed["rewards"], "xp_awarded": gained, "new_badges": badges}
    else:
        # Aggregate-only study: no per-card data, so no XP, but the day still counts for the streak.
        reward = await award(user, current.get("course_code", ""), "flashcard_review", 0, "flashcard_set", set_id)
    return {
        "id": set_id, "times_studied": times, "best_recall": best, "last_recall": recall,
        "status": "recorded", "rewards": reward,
    }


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
