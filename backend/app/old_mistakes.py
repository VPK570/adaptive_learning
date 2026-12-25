"""Cards a student got wrong in earlier units, for the first round of a new one (#208).

A card that was ever wrong is a candidate. The review schedule (`knowledge_state.next_review_at`, kept per
topic and Bloom level) decides: what is due comes first, and a card the student has got right since only
comes back when it is due again. Each right answer moves that date further away.
"""
from datetime import datetime, timezone
from typing import Any

from app.db import get_db
from app.knowledge_state import KnowledgeStateManager, _as_dt
from app.roadmap import published_units

MAX_OLD_CARDS = 3


def _histories(runs: list[dict[str, Any]]) -> dict[str, list[bool]]:
    """Item id -> its ratings from first to last, in its own unit and as an old card in others."""
    ratings: dict[str, list[tuple[datetime, bool]]] = {}
    for run in runs:
        for lap in run["laps"]:
            for card, rating in zip(lap["cards"], lap["ratings"]):
                ratings.setdefault(run["cards"][card]["item_id"], []).append((rating["at"], rating["known"]))
    return {item: [known for _, known in sorted(given, key=lambda r: r[0])] for item, given in ratings.items()}


def pick(cards: list[dict[str, Any]], histories: dict[str, list[bool]], due_at: dict[tuple[str, int], datetime | None],
         now: datetime) -> list[dict[str, Any]]:
    """At most MAX_OLD_CARDS of the cards, the most urgent first. Pure."""
    ranked = []
    for card in cards:
        history = histories.get(card["item_id"], [])
        if all(history):
            continue
        right_since = history[::-1].index(False)
        review = due_at.get((card["topic"], card["bloom_level"])) or now
        if review <= now or not right_since:
            ranked.append((review > now, right_since, review, card))
    return [r[-1] for r in sorted(ranked, key=lambda r: r[:3])[:MAX_OLD_CARDS]]


async def old_mistakes(user_email: str, course_code: str, unit_id: str) -> list[dict[str, Any]]:
    """The cards for a new run in `unit_id`, as `unit_cards` stores them, with the unit they are from."""
    db = await get_db()
    params = {"uid": user_email, "cc": course_code}
    runs = await db.query("SELECT * FROM unit_cards WHERE user_id = $uid AND course_code = $cc ORDER BY created_at", params) or []
    units = {str(u["id"]): u["title"] for u in await published_units(course_code)}
    # Only from the unit it belongs to: a run also holds the old cards it was given.
    mine = [{**card, "unit_id": run["unit_id"], "unit_title": units[run["unit_id"]]}
            for run in runs if run["unit_id"] != unit_id and run["unit_id"] in units
            for card in run["cards"] if not card.get("unit_id")]
    if not mine:
        return []
    # As it is now: a card that faculty corrected comes back corrected, one they took out or replaced doesn't.
    now_in = {str(i["id"]): i for i in await db.query(
        "SELECT * FROM unit_item WHERE course_code = $cc AND kind = 'card' AND unit_id IN $units",
        {**params, "units": sorted({c["unit_id"] for c in mine})}) or []}
    cards = []
    for card in mine:
        item = now_in.get(card["item_id"])
        if item and (item["edited"] or item["question"] == card["question"]):
            cards.append({**card, "question": item["question"], "answer": item["answer"], "source": item["source"]})
    states = await KnowledgeStateManager().get_student_course_states(user_email, course_code)
    due_at = {(s["topic_id"], int(s["bloom_level"])): _as_dt(s.get("next_review_at")) for s in states}
    return pick(cards, _histories(runs), due_at, datetime.now(timezone.utc))
