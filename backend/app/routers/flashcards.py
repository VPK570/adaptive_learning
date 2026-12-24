import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app import evidence, rewards
from app.auth import get_current_user_from_request
from app.config import settings
from app.courses import build_course_context, course_topic_by_id, ensure_course_access
from app.db import get_db
from app.events import log_event_once
from app.knowledge_state import BLOOM_LABELS, KnowledgeStateManager
from app.llm_calls import bind_llm_context
from app.llm_json import safe_json_parse
from app.note_sources import PROMPT_FIELDS, attach_sources, numbered, recheck_sources
from app.planner import heuristic_topic
from app.provider_router import router as client
from app.rewards import FLASHCARD_XP, award, item_key, merge_summaries
from app.routers.quiz import is_record_id
from app.schemas import FlashcardRequest, FlashcardReviewRequest, RecordFlashcardRequest, SaveFlashcardRequest
from app.validation import MAX_TOPIC_LENGTH, sanitize_id, sanitize_text, validate_course_code

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_CARDS = 200  # FlashcardReviewRequest.card_index stops there
MAX_CARD_TEXT = 4000


def _card_bloom(card: dict) -> int:
    try:
        bloom = int(card.get("bloom_level") or 1)
    except (TypeError, ValueError, OverflowError):
        bloom = 1
    return min(6, max(1, bloom))


def _clean_cards(cards, extra: tuple[str, ...] = ()) -> list[dict]:
    """The cards that have both a question and an answer, reduced to the fields a card has. `extra`
    fields are kept as they came, for the caller to check."""
    out = []
    for card in cards if isinstance(cards, list) else []:
        if not isinstance(card, dict):
            continue
        question, answer = (
            str(card[k]).strip()[:MAX_CARD_TEXT] if isinstance(card.get(k), (str, int, float)) else ""
            for k in ("question", "answer")
        )
        if question and answer:
            out.append({"question": question, "answer": answer, "bloom_level": _card_bloom(card),
                        **{k: card[k] for k in extra if k in card}})
    return out


def _card_outcomes(cards: list[dict], results: list[bool]) -> list[tuple[int, bool]]:
    if len(cards) != len(results):
        raise ValueError("results must match the saved card count")
    return [(_card_bloom(card if isinstance(card, dict) else {}), bool(known)) for card, known in zip(cards, results)]


@router.post("/flashcards")
async def generate_flashcards(
    body: FlashcardRequest,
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
        raise HTTPException(400, "Flashcard topic cannot be empty.")

    # A curriculum topic's module goes into the rephrasing so same-named topics in two modules differ.
    second = f"{topic} {module} key concepts and definitions" if module else f"{topic} key concepts and definitions"
    all_chunks = await request.app.state.rag.retrieve_many([topic, second], course_code=course_code, top_k=5)

    if not all_chunks:
        raise HTTPException(404, "No materials found to generate flashcards.")

    chunks = all_chunks[:10]
    context = numbered(chunks)

    bloom_instruction = ""
    if body.bloom_levels:
        labels = [BLOOM_LABELS.get(bl, f"Level {bl}") for bl in body.bloom_levels]
        bloom_instruction = f" Generate flashcards at these Bloom's Taxonomy levels: {', '.join(labels)}."

    topic_text = f"{topic} ({module})" if module else topic
    prompt = f"""Based on the following course materials, generate {body.count} flashcards for the topic: {topic_text}.
{bloom_instruction}Return ONLY a JSON array of objects, each with:
- 'question' and 'answer': the two sides of the card
- 'bloom_level': an integer 1-6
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
            purpose="flashcards",
        )
    except ValueError as e:  # provider failure: its message is not for students
        logger.warning("flashcard generation failed: %s", e)
        raise HTTPException(502, "Flashcard generation failed. Please try again.") from e

    result = safe_json_parse(response)
    if isinstance(result, dict):
        result = result.get("flashcards") or result.get("cards")
    cards = _clean_cards(result, extra=("source", "quote"))[:body.count]
    if not cards:
        raise HTTPException(502, "Flashcard generation failed. Please try again.")
    return await attach_sources(cards, chunks, course_code)


@router.post("/flashcards/save")
async def save_flashcards(
    body: SaveFlashcardRequest,
    user: dict = Depends(get_current_user_from_request),
):
    course_code = validate_course_code(body.course_code)
    await ensure_course_access(user, course_code)
    cards = _clean_cards(body.cards, extra=("source",))
    if not cards or len(cards) != len(body.cards):
        raise HTTPException(400, "A flashcard set needs a topic, and every card a question and an answer.")
    if len(cards) > MAX_CARDS:
        raise HTTPException(400, f"A flashcard set can hold at most {MAX_CARDS} cards.")
    cards = await recheck_sources(cards, course_code)
    user_email = user.get("email", "")
    if body.topic_id:
        topic = (await course_topic_by_id(course_code, body.topic_id))["topic_name"]
    else:
        topic = sanitize_text(body.topic, MAX_TOPIC_LENGTH)
        if not topic:
            raise HTTPException(400, "A flashcard set needs a topic, and every card a question and an answer.")
        course_ctx = await build_course_context(course_code)
        match = heuristic_topic(topic, course_ctx.get("topic_names") or [])
        topic = match if match != "general" else topic

    db = await get_db()
    result = await db.query(
        "CREATE flashcard_set CONTENT { user_id: $uid, course_code: $cc, topic: $t, cards: $c, created_at: time::now() }",
        {"uid": user_email, "cc": course_code, "t": topic, "c": cards},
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
    last_studied = await _last_reviewed_by_set(user["email"], course_code)
    return [
        {
            "id": str(r["id"]),
            "course_code": r.get("course_code"),
            "topic": r.get("topic"),
            "cards": r.get("cards"),
            "times_studied": r.get("times_studied") or 0,
            "best_recall": r.get("best_recall"),
            "last_recall": r.get("last_recall"),
            "last_studied_at": last_studied.get(str(r["id"])),
            "created_at": str(r.get("created_at")) if r.get("created_at") else None,
        }
        for r in (rows or [])
    ]


async def _last_reviewed_by_set(user_email: str, course_code: str) -> dict[str, str]:
    """Set id -> time of its latest card review. `times_studied` only counts finished sessions
    (/record), so this is what marks a set studied as soon as one card was reviewed."""
    db = await get_db()
    rows = await db.query(
        "SELECT payload.set_id AS set_id, time::max(timestamp) AS last FROM learning_event "
        "WHERE student_id = $uid AND course_code = $cc AND event_type = 'flashcard_reviewed' GROUP BY set_id",
        {"uid": user_email, "cc": course_code},
    ) or []
    return {str(r["set_id"]): str(r["last"]) for r in rows if r.get("set_id") and r.get("last")}


async def _load_set(set_id: str, user_email: str) -> dict:
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM type::record($id) WHERE user_id = $uid",
        {"id": set_id, "uid": user_email},
    ) or [] if is_record_id(set_id, "flashcard_set") else []
    if not rows:
        raise HTTPException(404, "Flashcard set not found or not owned by you")
    return rows[0]


def _session_id(raw: str | None) -> str:
    return sanitize_id(raw) if raw else f"fc-{uuid.uuid4().hex[:12]}"


async def _review_card(flashcard_set: dict, card_index: int, known: bool, user: dict, session_id: str,
                       latency_ms: int | None = None, client_ts: str | None = None) -> dict:
    """Log one card review (#98), update mastery and award XP (#99).

    A card logged twice in one study session is ignored (no second event, no second mastery
    update). XP is 1 per card per UTC day, keyed by the card's text, so re-reviewing a card, or
    the same card saved in another set, never earns again that day; flashcard XP also has its own
    daily sub-cap inside the overall daily cap (see app.rewards)."""
    user_email = user["email"]
    cards = flashcard_set.get("cards") or []
    card = cards[card_index] if isinstance(cards[card_index], dict) else {}
    iid = item_key(str(card.get("question", "")))
    course_code = flashcard_set.get("course_code", "")
    topic = flashcard_set.get("topic") or "general"
    bloom = _card_bloom(card)
    # The event is keyed by (session, card) in its record id, so a /review and a /record racing on
    # the same card can't both get past this point: the loser touches neither mastery nor XP.
    first = await log_event_once(user_email, course_code, "flashcard_reviewed", f"{session_id}|{iid}", {
        "set_id": str(flashcard_set.get("id")), "card_index": card_index, "item_id": iid,
        "session_id": session_id, "topic": topic, "bloom": bloom, "rating": "good" if known else "again",
        "known": known, "client_latency_ms": latency_ms, "client_ts": client_ts,
    })
    if not first:
        return {"card_index": card_index, "recorded": False, "rewards": None}
    await KnowledgeStateManager().update_state(user_email, course_code, topic, bloom, known, source="flashcard", item_id=iid, evidence={
        **evidence.help_before(await evidence.recent_help(user_email, course_code), topic, datetime.now(timezone.utc)),
        "client_latency_ms": latency_ms, "session_id": session_id,
    })
    reward = await award(user, course_code, "flashcard_review", FLASHCARD_XP, "flashcard_card",
                         f"{iid}:{rewards.today_utc().isoformat()}")
    return {"card_index": card_index, "recorded": True, "rewards": reward}


@router.post("/flashcards/saved/{set_id}/review")
async def review_flashcard(
    set_id: str,
    body: FlashcardReviewRequest,
    user: dict = Depends(get_current_user_from_request),
):
    """One card, as the student rates it. The study page calls this per card, then /record once."""
    current = await _load_set(set_id, user["email"])
    await ensure_course_access(user, current.get("course_code") or "")
    if body.card_index >= len(current.get("cards") or []):
        raise HTTPException(400, "card_index out of range")
    session_id = _session_id(body.session_id)
    result = await _review_card(current, body.card_index, body.rating == "good", user, session_id,
                                latency_ms=body.latency_ms, client_ts=body.client_ts)
    return {**result, "rating": body.rating, "session_id": session_id}


@router.post("/flashcards/saved/{set_id}/record")
async def record_flashcard_study(
    set_id: str,
    body: RecordFlashcardRequest,
    user: dict = Depends(get_current_user_from_request),
):
    """Update the set's study totals. Per-card data normally arrives through /review; `results`
    (all cards at once) is still accepted and logged as one review per card. A session counts
    once per set, however often its /record is sent; cards it missed are still logged."""
    current = await _load_set(set_id, user["email"])
    await ensure_course_access(user, current.get("course_code") or "")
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
    reward = None
    session_id = _session_id(body.session_id)
    if body.results is not None:
        for idx, known in enumerate(body.results):
            reviewed = await _review_card(current, idx, bool(known), user, session_id)
            reward = merge_summaries(reward, reviewed.get("rewards"))
    else:
        # Totals only, no per-card data: no XP, but the day still counts toward the streak.
        reward = await award(user, current.get("course_code", ""), "flashcard_review", 0, "flashcard_set", set_id)
    first = await log_event_once(
        user["email"], current.get("course_code"), "flashcards_studied", f"{session_id}|{set_id}",
        {"set_id": set_id, "topic": current.get("topic"), "recall": recall, "total": body.total,
         "per_card": body.results is not None, "session_id": body.session_id})
    if first:
        db = await get_db()
        updated = await db.query(
            "UPDATE type::record($id) SET times_studied = (times_studied ?? 0) + 1, "
            "best_recall = math::max([best_recall ?? 0, $lr]), last_recall = $lr WHERE user_id = $uid RETURN AFTER",
            {"id": set_id, "uid": user["email"], "lr": recall},
        )
        current = updated[0] if updated else current
    else:
        current = await _load_set(set_id, user["email"])
    return {"id": set_id, "times_studied": current.get("times_studied") or 0,
            "best_recall": current.get("best_recall"), "last_recall": current.get("last_recall"),
            "status": "recorded", "rewards": reward}


@router.delete("/flashcards/saved/{set_id}")
async def delete_saved_flashcards(set_id: str, user: dict = Depends(get_current_user_from_request)):
    if not is_record_id(set_id, "flashcard_set"):
        raise HTTPException(404, "Flashcard set not found or not owned by you")
    db = await get_db()
    result = await db.query(
        "DELETE type::record($id) WHERE user_id = $uid RETURN BEFORE",
        {"id": set_id, "uid": user["email"]},
    )
    if not result:
        raise HTTPException(404, "Flashcard set not found or not owned by you")
    return {"status": "deleted"}
