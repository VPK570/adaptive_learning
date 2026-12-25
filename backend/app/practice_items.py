"""Turning what a model or a browser sends into usable flashcards and quiz questions. Pure."""
from app.rewards import item_key

MAX_CARD_TEXT = 4000
# An unsaved quiz older than this is not offered for resuming (the nightly job deletes drafts after 2 days).
RESUME_WINDOW_HOURS = 24
# Client-measured time on one question or card is clamped to this; longer means the student walked away.
MAX_LATENCY_MS = 10 * 60 * 1000


def shared_text(item: dict) -> str:
    """The question every student gets, also when this one reads it in other words (#211). XP and the
    learner model tell questions apart by it, or a new wording would count as a new question."""
    return str(item.get("original") or item.get("question") or "")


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


def _valid_questions(result, count: int | None = None) -> list[dict]:
    """The usable questions of a generated quiz, at most `count`: text, distinct options, a key
    that points at one of them, a Bloom level in 1-6. Repeats of a question are dropped."""
    if isinstance(result, dict):
        result = result.get("questions", [])
    if not isinstance(result, list):
        return []
    good: list[dict] = []
    seen: set[str] = set()
    for q in result:
        if not isinstance(q, dict):
            continue
        text = q.get("question")
        opts = q.get("options")
        if not isinstance(text, str) or not text.strip() or not isinstance(opts, list):
            continue
        opts = [str(o).strip() for o in opts if o is not None]
        # Repeated options make the key ambiguous: the student picks the right text and is marked wrong.
        if not 2 <= len(opts) <= 10 or len(opts) != len(q["options"]) or not all(opts) or len(set(opts)) != len(opts):
            continue
        raw_key = q.get("correct_index")
        try:
            ci = int(raw_key)
        except (TypeError, ValueError, OverflowError):
            continue
        if isinstance(raw_key, bool) or (isinstance(raw_key, float) and raw_key != ci) or not 0 <= ci < len(opts):
            continue
        key = item_key(text)
        if key in seen:
            continue
        seen.add(key)
        try:
            bl = int(q.get("bloom_level") or 2)
        except (TypeError, ValueError, OverflowError):
            bl = 2
        good.append({**q, "question": text.strip(), "correct_index": ci, "bloom_level": min(6, max(1, bl)),
                     "options": opts})
    return good if count is None else good[:count]
