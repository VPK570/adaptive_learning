"""What faculty change in a shared card or question reaches the copies students haven't answered (#209).

Rounds (`unit_cards`) and quizzes (`quiz_draft`) hold copies. They are brought up to date when they are next
used, not when faculty press the button, so a round that starts at that very moment can't slip through.
Nothing is ever cut out of the middle: ratings and answers are stored by position.

- Edited: every copy of a card gets the correction. Students rate cards themselves, so there is no grade it
  could contradict. A question that was answered keeps the text it was graded with.
- Removed: whatever wasn't answered is no longer asked. What was answered stays in the results.
- Replaced by another one (`made`): the same, except that a copy nobody has answered becomes the new one.
- Content made again: the rows of the old items are gone, and copies stay as they are.
"""
from typing import Any

from surrealdb import RecordID

from app.db import get_db
from app.reader import record_key

_COPIED = {"card": ("answer",), "question": ("options", "correct_index", "explanation")}


def copy_item(item: dict[str, Any], wording: str | None = None) -> dict[str, Any]:
    """A shared item as rounds and quizzes store it. `item_id` is the original, which reports are about.
    With `wording` the student reads that instead of the shared question, which is kept in `original`."""
    copy = {"item_id": str(item["id"]), "rev": item["rev"], "made": item.get("made") or 0,
            **{k: item.get(k) for k in ("question", *_COPIED[item["kind"]], "topic", "bloom_level", "source")}}
    return {**copy, "question": wording, "original": item["question"]} if wording else copy


def _replaced(copy: dict[str, Any], item: dict[str, Any]) -> bool:
    return copy.get("made", 0) != (item.get("made") or 0)


async def current_items(copies: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Item id -> the shared item as it is now, removed ones too. Made-again content is missing."""
    keys = {record_key(c["item_id"], "unit_item") for c in copies if c.get("item_id")} - {None}
    if not keys:
        return {}
    rows = await (await get_db()).query("SELECT * FROM $ids", {"ids": [RecordID("unit_item", k) for k in sorted(keys)]})
    return {str(r["id"]): r for r in rows or []}


def follow_cards(cards: list[dict], laps: list[dict], items: dict[str, dict]) -> tuple[list[dict], list[dict]] | None:
    """The cards and laps of a run after what faculty did, or None when nothing changes. Pure.
    `gone` cards are not asked any more. No laps at all: nothing is left of a round that hadn't begun."""
    rated = {card for lap in laps for card, _ in zip(lap["cards"], lap["ratings"])}
    after = []
    for i, card in enumerate(cards):
        item = items.get(card["item_id"])
        if item and not card.get("gone"):
            if item.get("removed_at") or (_replaced(card, item) and i in rated):
                card = {**card, "gone": True}
            elif card.get("rev") != item["rev"]:
                card = {**copy_item(item), **{k: card[k] for k in ("unit_id", "unit_title") if k in card}}
        after.append(card)
    lap = laps[-1]
    done = len(lap["ratings"])
    left = [c for c in lap["cards"][done:] if not after[c].get("gone")]
    new_laps = [*laps[:-1], {**lap, "cards": [*lap["cards"][:done], *left]}]
    # A round of old mistakes only is no round of this unit.
    if not done and (not left or (len(laps) == 1 and all(after[c].get("unit_id") for c in left))):
        new_laps.pop()
    return None if after == cards and new_laps == laps else (after, new_laps)


def follow_questions(questions: list[dict], answers: list[int], items: dict[str, dict]) -> list[dict] | None:
    """The same for a quiz: its questions with the changes, or None. Pure. Removed ones keep their place."""
    after = []
    for q, answer in zip(questions, answers):
        item = items.get(q.get("item_id") or "")
        if item and answer < 0 and not q.get("removed"):
            if item.get("removed_at"):
                q = {**q, "removed": True}
            elif q.get("rev") != item["rev"]:
                q = copy_item(item)
        after.append(q)
    return None if after == questions else after
