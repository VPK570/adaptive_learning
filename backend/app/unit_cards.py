"""A student's flashcard rounds in a unit (#203).

Round 1 is the unit's first set of cards with a few old mistakes from other units among them (#208),
round 2 the cards that were wrong in round 1 plus new ones. After either round the student can go over
only the wrong cards again; a redo changes nothing about what counts as wrong in round 1. Finishing
round 2 finishes the step and gives the scoreboard (#204). Every rating is stored as it is given.

An old card has `unit_id` and `unit_title`: the unit it is from. Its ratings count for its own topic.
With a personal version (#211) that is ready when round 1 starts, the unit's own cards come in its order and
words, in both rounds. A run that started without one stays without one.
A card with `gone` was taken out by faculty (#209): it keeps its place and ratings, but isn't asked again.
"""
import hashlib
from datetime import datetime, timezone
from typing import Any

from app.courses import run_transaction
from app.db import get_db
from app.item_updates import current_items, follow_cards
from app.old_mistakes import old_mistakes
from app.practice_items import MAX_LATENCY_MS, shared_text
from app.rewards import merge_summaries
from app.roadmap import finish_step, require_step
from app.routers.flashcards import _review_card
from app.unit_content import load_unit, unit_items, waiting
from app.unit_personal import personal_copies, personal_version

_ATTEMPTS = 5


def _key(user_email: str, unit_id: str) -> str:
    return hashlib.sha256(f"{user_email}|{unit_id}".encode()).hexdigest()


async def _load(user_email: str, unit_id: str) -> dict[str, Any] | None:
    """The run with what faculty changed in its cards meanwhile. None when there is no run, or when
    nothing is left of one the student hadn't begun: it starts over from what the unit has now."""
    db = await get_db()
    for _ in range(_ATTEMPTS):
        rows = await db.query("SELECT * FROM type::record('unit_cards', $key)", {"key": _key(user_email, unit_id)})
        if not rows:
            return None
        run = rows[0]
        changed = follow_cards(run["cards"], run["laps"], await current_items(run["cards"]))
        if changed is None:
            return run
        cards, laps = changed
        if laps:
            await _store(run, cards, laps)
        else:
            await db.query("DELETE $id WHERE rev = $rev", {"id": run["id"], "rev": run["rev"]})
    return run


async def _store(run: dict[str, Any], cards: list[dict], laps: list[dict]) -> dict[str, Any] | None:
    """The run with these cards and laps; None when another request changed it first."""
    rows = await (await get_db()).query(
        "UPDATE $id SET cards = $cards, laps = $laps, rev += 1 WHERE rev = $rev RETURN AFTER",
        {"id": run["id"], "cards": cards, "laps": laps, "rev": run["rev"]})
    return rows[0] if rows else None


def _finished(lap: dict[str, Any]) -> bool:
    return len(lap["ratings"]) == len(lap["cards"])


def _wrong(run: dict[str, Any], lap: dict[str, Any]) -> list[int]:
    """What the lap's wrong cards are that can be asked again."""
    return [card for card, rating in zip(lap["cards"], lap["ratings"])
            if not rating["known"] and not run["cards"][card].get("gone")]


def _round(laps: list[dict], number: int) -> dict[str, Any] | None:
    return next((lap for lap in laps if lap["round"] == number and not lap["redo"]), None)


async def _new_cards(run: dict[str, Any]) -> list[dict[str, Any]]:
    """The unit's cards this student hasn't had. Matched by question too: remade content has new ids."""
    ids = {c["item_id"] for c in run["cards"]}
    questions = {shared_text(c) for c in run["cards"]}
    return [i for i in await unit_items(run["unit_id"], "card")
            if i["round"] == 2 and str(i["id"]) not in ids and i["question"] not in questions]


def _mix(own: int, old: int) -> list[int]:
    """The order of round 1: the old cards, stored after the unit's own, spread evenly between them."""
    order = list(range(own))
    for i in range(old):
        order.insert((i + 1) * own // (old + 1) + i, own + i)
    return order


def _scoreboard(run: dict[str, Any]) -> dict[str, Any]:
    """How both rounds went, from the saved ratings. A card's result is its last one in a round: right,
    wrong, or corrected when it was wrong in round 1 and right in round 2. A redo changes no result;
    `redone` says that it went right in one afterwards. The page keeps old cards apart by `from_unit`.
    A card that was taken out before it was ever rated isn't on it."""
    rounds = [lap for lap in (_round(run["laps"], 1), _round(run["laps"], 2)) if lap]
    known = [{card: r["known"] for card, r in zip(lap["cards"], lap["ratings"])} for lap in rounds]
    after = run["laps"][run["laps"].index(rounds[-1]) + 1:]
    redone = {card for lap in after for card, r in zip(lap["cards"], lap["ratings"]) if r["known"]}
    cards = []
    for i, card in enumerate(run["cards"]):
        given = [k.get(i) for k in known]
        last = [g for g in given if g is not None]
        if not last:
            continue
        cards.append({
            "question": card["question"], "answer": card["answer"], "topic": card["topic"],
            "source": card.get("source"), "from_unit": card.get("unit_title"), "rounds": given,
            "result": "wrong" if not last[-1] else "right" if all(last) else "corrected",
            "redone": not last[-1] and i in redone, "gone": bool(card.get("gone")),
        })
    return {"cards": cards, "ms": sum(min(r["latency_ms"] or 0, MAX_LATENCY_MS) for lap in rounds for r in lap["ratings"])}


async def _shown(run: dict[str, Any], unit: dict[str, Any]) -> dict[str, Any]:
    """The run as the page needs it. Finishes the step when the rounds are over, here rather than only
    after the last rating, so that a request that was cut short is made up for by the next one."""
    laps = run["laps"]
    lap = laps[-1]
    second = reward = None
    over = False
    if _finished(_round(laps, 1)) and not _round(laps, 2):
        second = {"wrong": len(_wrong(run, _round(laps, 1))), "new": len(await _new_cards(run))}
        if not second["wrong"] and not second["new"]:
            second, over = None, True
    elif _round(laps, 2):
        over = _finished(_round(laps, 2))
    if over:
        reward = await finish_step(run["course_code"], run["user_id"], run["unit_id"], "flashcards")
    return {
        "status": "ready", "unit": {"id": run["unit_id"], "title": unit["title"]},
        "lap": len(laps) - 1, "round": lap["round"], "redo": lap["redo"],
        # The source has a quote that can give the answer away, so not before the card is rated.
        "cards": [{**{k: run["cards"][i].get(k) for k in ("item_id", "rev", "question", "answer")},
                   "from_unit": run["cards"][i].get("unit_title"),
                   "source": run["cards"][i].get("source") if at < len(lap["ratings"]) else None}
                  for at, i in enumerate(lap["cards"])],
        "results": [r["known"] for r in lap["ratings"]],
        # What can come after this lap, once it is finished.
        "wrong": len(_wrong(run, lap)) if _finished(lap) else 0,
        "round_2": second, "finished": over, "scoreboard": _scoreboard(run) if over else None,
        # What finishing the step earned, in the one answer that finished it (#210).
        "step_reward": reward,
    }


async def _open(course_code: str, user_email: str, unit_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The unit and the student's run in it, if there is one. Raises like ``require_step``."""
    await require_step(course_code, user_email, unit_id, "flashcards")
    return await load_unit(course_code, unit_id), await _load(user_email, unit_id)


async def get_cards(course_code: str, user_email: str, unit_id: str) -> dict[str, Any]:
    """Where the student is in the flashcards; starts round 1 the first time."""
    unit, run = await _open(course_code, user_email, unit_id)
    if run is None:
        items = await unit_items(unit_id, "card")
        personal = await personal_version(user_email, unit_id)
        early = personal["early"] if personal else []
        first = [i for i in items if i["round"] == 1 or str(i["id"]) in early] or items
        if not first:
            return {**await waiting(course_code, unit_id), "unit": {"id": unit_id, "title": unit["title"]}}
        old = await old_mistakes(user_email, course_code, unit_id)
        # Two tabs at once: the second one gets what the first one made.
        await run_transaction(
            await get_db(),
            """BEGIN TRANSACTION;
            UPSERT type::record('unit_cards', $key) SET
                personal = IF cards = NONE { $personal } ELSE { personal },
                user_id = $uid, course_code = $cc, unit_id = $unit, cards = cards ?? $cards, laps = laps ?? $laps;
            COMMIT TRANSACTION;""",
            {"key": _key(user_email, unit_id), "uid": user_email, "cc": course_code, "unit": unit_id,
             "personal": personal is not None, "cards": [*personal_copies(first, personal), *old],
             "laps": [{"round": 1, "redo": False, "cards": _mix(len(first), len(old)), "ratings": []}]})
        run = await _load(user_email, unit_id)
        if run is None:  # faculty took these cards out at this very moment
            raise LookupError(unit_id)
    return await _shown(run, unit)


async def rate_card(course_code: str, user: dict[str, Any], unit_id: str, lap_no: int, position: int, known: bool,
                    latency_ms: int | None, seen: tuple[str | None, int | None] = (None, None)) -> dict[str, Any]:
    """Rate the next card of the lap. A rating that was already given stays as it is, so sending one again
    is harmless. `seen` is the id and `rev` of the card the student had in front of them: when that is no
    longer the one at this place, nothing is rated and the answer shows what is there now."""
    unit, run = await _open(course_code, user["email"], unit_id)
    rewards = None
    for _ in range(_ATTEMPTS):
        if run is None:
            return {**await get_cards(course_code, user["email"], unit_id), "rewards": None}
        laps = run["laps"]
        if lap_no != len(laps) - 1 or position != len(laps[-1]["ratings"]) or _finished(laps[-1]):
            break
        there = run["cards"][laps[-1]["cards"][position]]
        if any(a is not None and a != b for a, b in zip(seen, (there["item_id"], there.get("rev")))):
            break
        rating = {"known": known, "latency_ms": latency_ms, "at": datetime.now(timezone.utc)}
        saved = await _store(run, run["cards"], [*laps[:-1], {**laps[-1], "ratings": [*laps[-1]["ratings"], rating]}])
        if saved:
            run = saved
            index = laps[-1]["cards"][position]
            # The same mastery, XP and event log as a card of a saved deck; topic and unit are the card's own.
            card = run["cards"][index]
            deck = {"id": str(run["id"]), "course_code": course_code, "topic": card["topic"], "cards": run["cards"],
                    "unit_id": card.get("unit_id") or unit_id}
            rewards = (await _review_card(deck, index, known, user, f"{run['id']}|{lap_no}", latency_ms=latency_ms))["rewards"]
            break
        run = await _load(user["email"], unit_id)
    shown = await _shown(run, unit)
    return {**shown, "rewards": merge_summaries(rewards, shown["step_reward"])}


async def next_lap(course_code: str, user_email: str, unit_id: str, after: int, redo: bool) -> dict[str, Any]:
    """Start round 2, or the wrong cards of the last lap again. `after` is the lap the student has just
    finished: a second click finds the lap that the first one started."""
    unit, run = await _open(course_code, user_email, unit_id)
    if run is None:
        return await get_cards(course_code, user_email, unit_id)
    laps, cards = run["laps"], run["cards"]
    if after == len(laps) - 1 and _finished(laps[-1]):
        if redo:
            wanted = _wrong(run, laps[-1])
        elif _round(laps, 2):
            wanted = []
        else:
            new = await _new_cards(run)
            wanted = [*_wrong(run, _round(laps, 1)), *range(len(cards), len(cards) + len(new))]
            personal = await personal_version(user_email, unit_id) if run.get("personal") else None
            cards = [*cards, *personal_copies(new, personal)]
        if wanted:
            lap = {"round": laps[-1]["round"] if redo else 2, "redo": redo, "cards": wanted, "ratings": []}
            run = await _store(run, cards, [*laps, lap]) or await _load(user_email, unit_id)
    return await _shown(run, unit)
