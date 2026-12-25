"""Practising what went wrong again (#219): a short round of questions from one module's list.

**Answers stay here until they are given.** The page gets a question, and only after the student has answered it
the correct answer. A multiple-choice question is graded. For a card or a written question the student first
writes or thinks of an answer (``answer``), then sees the model answer and says themselves how it went (``rate``).

**What it counts for.** They have seen all of this before: a graded answer is `quiz_retake` evidence for the
mastery model, a card is a `flashcard` like any other, and a written answer they check themselves a `self_check`.
A question pays the XP of a quiz question once ever and a card once a day, as everywhere, so repeating the same
one earns nothing. Every answer has an id made from the round and its place, so sending it twice counts once.

A round holds no copies: it names questions of the list (`refs`), and what they say is looked up each time. One
that faculty remove meanwhile is `gone`; one they changed can't be answered in its old version (`version`).
"""
import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from app import evidence
from app.courses import TransactionError, run_transaction
from app.db import get_db
from app.events import log_event_once
from app.knowledge_state import KnowledgeStateManager
from app.marking import is_right
from app.practice_items import MAX_LATENCY_MS
from app.revision import module_entries, why
from app.rewards import FLASHCARD_XP, award, item_key, quiz_points, today_utc

ROUND_SIZE = 10
_ATTEMPTS = 6


class RoundChangedError(ValueError):
    """What the student answered is no longer what is on the server; the message says why."""


OTHER_ROUND = "You’ve started another round since. Here it is."
CORRECTED = "Your faculty has just corrected this question. Here is the new version."


def _key(user_email: str, course_code: str, module_no: int) -> str:
    return hashlib.sha256(f"{user_email}|{course_code}|{module_no}".encode()).hexdigest()


def _version(item: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps([item[k] for k in ("question", "options", "correct_index", "answer") if k in item]).encode()).hexdigest()[:12]


async def _load(user_email: str, course_code: str, module_no: int) -> dict[str, Any] | None:
    rows = await (await get_db()).query("SELECT * FROM type::record('revision_run', $key)",
                                        {"key": _key(user_email, course_code, module_no)})
    return rows[0] if rows else None


def _matched(run: dict[str, Any], entries: list[dict[str, Any]]) -> list[dict[str, Any] | None]:
    """The entry of the list each question of the round is about, None when it is gone."""
    by_ref = {ref: e for e in entries for ref in e["refs"]}
    return [next((by_ref[r] for r in i["refs"] if r in by_ref), None) for i in run["items"]]


def _done(item: dict[str, Any]) -> bool:
    return bool(item.get("result"))


def _shown(run: dict[str, Any] | None, entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The round as the page needs it. No key, answer, explanation, marking point, topic or source before the
    student has answered."""
    if run is None:
        return None
    items = []
    for place, (state, entry) in enumerate(zip(run["items"], _matched(run, entries), strict=True)):
        if entry is None:
            if not _done(state):
                continue
            # Answered, and taken out since: it still counts in the round.
            items.append({"position": place, "state": "gone", "result": state["result"]})
            continue
        item = entry["item"]
        shown = {"position": place, "key": entry["key"], "kind": item["kind"], "question": item["question"], "version": _version(item),
                 "why": state["why"], "options": item.get("options"), "marks": item.get("marks") if item["kind"] == "written" else None,
                 "state": "done" if _done(state) else "answered" if state.get("answered") else "open"}
        if state.get("answered"):
            shown |= {"choice": state.get("choice"), "text": state.get("text") or "", "result": state.get("result"), "corrected": entry["corrected"], "topic": item["topic"],
                      "source": item.get("source"), "correct_index": item.get("correct_index"),
                      "answer": (item.get("explanation") or "") if item["kind"] == "mcq" else item["answer"],
                      "points": [{**p, "made": bool(state["points"][i]) if i < len(state.get("points") or []) else None}
                                 for i, p in enumerate(item.get("points") or [])] if item["kind"] == "written" else None}
        items.append(shown)
    return {"round": run["round"], "items": items, "left": sum(i["state"] in ("open", "answered") for i in items)}


def round_summary(run: dict[str, Any] | None, entries: list[dict[str, Any]]) -> dict[str, int] | None:
    """For the list: a round that can be gone on with."""
    shown = _shown(run, entries)
    return {"left": shown["left"], "total": len(shown["items"])} if shown and shown["left"] else None


async def current_round(course_code: str, module_no: int, user_email: str) -> dict[str, Any] | None:
    entries = await module_entries(course_code, module_no, user_email)
    return _shown(await _load(user_email, course_code, module_no), entries)


async def open_round(course_code: str, module_no: int, user_email: str) -> dict[str, int] | None:
    entries = await module_entries(course_code, module_no, user_email)
    return round_summary(await _load(user_email, course_code, module_no), entries)


async def start_round(course_code: str, module_no: int, user_email: str, keys: list[str] | None) -> dict[str, Any]:
    """A round of these questions, else of the most urgent ones that aren't corrected, else of all. Asked for
    twice, by a double click or in two tabs, it is the same round as long as it isn't finished."""
    entries = await module_entries(course_code, module_no, user_email)
    if keys is None:
        wanted = ([e for e in entries if not e["corrected"]] or entries[::-1])[:ROUND_SIZE]
    else:
        wanted = [e for e in entries if e["key"] in keys][:ROUND_SIZE]
    if not wanted:
        raise RoundChangedError("There is nothing here to practise any more. Reload the page.")
    items = [{"refs": e["refs"], "why": why(e)} for e in wanted]
    for _ in range(_ATTEMPTS):
        run = await _load(user_email, course_code, module_no)
        if run:
            left = [i for i, e in zip(run["items"], _matched(run, entries)) if e and not _done(i)]
            same = {r for i in run["items"] for r in i["refs"]} >= {r for i in items for r in i["refs"]}
            if left and (keys is None or same):
                return _shown(run, entries)
        number = run["round"] + 1 if run else 1
        try:
            await run_transaction(
                await get_db(),
                """BEGIN TRANSACTION;
                LET $id = type::record('revision_run', $key);
                IF ((SELECT VALUE rev FROM ONLY $id) ?? -1) != $rev { THROW 'round_changed' };
                UPSERT $id SET user_id = $uid, course_code = $cc, module_no = $no, round = $round, items = $items, rev = $rev + 1;
                COMMIT TRANSACTION;""",
                {"key": _key(user_email, course_code, module_no), "rev": run["rev"] if run else -1, "uid": user_email, "cc": course_code,
                 "no": module_no, "round": number, "items": items})
        except TransactionError as e:
            if "round_changed" not in str(e):
                raise
    raise RuntimeError("The round kept changing")


# ── Answering ────────────────────────────────────────────────────────────────

async def _change(course_code: str, module_no: int, user: dict[str, Any], round_no: int, place: int, change) -> dict[str, Any]:
    """Apply `change(state, item)`, which gives the new state of the question or None when nothing is to be done.
    A question that this finishes is stored as an answer in the same write."""
    email = user["email"]
    rewards = None
    for _ in range(_ATTEMPTS):
        entries = await module_entries(course_code, module_no, email)
        run = await _load(email, course_code, module_no)
        if run is None or run["round"] != round_no:
            raise RoundChangedError(OTHER_ROUND)
        if not 0 <= place < len(run["items"]):
            raise LookupError(place)
        state, entry = run["items"][place], _matched(run, entries)[place]
        if entry is None:
            break
        new = change(state, entry["item"])
        key = hashlib.sha256(f"{run['id']}|{run['round']}|{place}".encode()).hexdigest()
        if new is not None:
            ended = _done(new)
            answer = {"user_id": email, "course_code": course_code, "module_no": module_no, "refs": entry["refs"], "why": new["why"],
                      "result": new.get("result"), "log_key": key, **({"ms": new["ms"]} if new.get("ms") is not None else {})}
            try:
                await run_transaction(
                    await get_db(),
                    f"""BEGIN TRANSACTION;
                    LET $done = (UPDATE $id SET items = $items, rev += 1 WHERE rev = $rev RETURN id);
                    IF array::len($done) = 0 {{ THROW 'round_changed' }};
                    {"CREATE type::record('revision_answer', $key) CONTENT $answer;" if ended else ''}
                    COMMIT TRANSACTION;""",
                    {"id": run["id"], "rev": run["rev"], "items": [new if n == place else i for n, i in enumerate(run["items"])],
                     "key": key, "answer": answer})
            except TransactionError as e:
                if "round_changed" not in str(e):
                    raise
                continue
            run["items"][place] = state = new
        if _done(state):
            # Also for an answer sent again: its first request may have ended before this.
            rewards = await _learn(user, course_code, module_no, entry["item"], state, key)
        break
    else:
        raise RuntimeError("The round kept changing")
    return {**(_shown(await _load(email, course_code, module_no), await module_entries(course_code, module_no, email)) or {}), "rewards": rewards}


async def answer(course_code: str, module_no: int, user: dict[str, Any], round_no: int, place: int, version: str,
                 choice: int | None, text: str, latency_ms: int | None) -> dict[str, Any]:
    """The student's answer. The first one stays: the reply shows the correct one."""
    def change(state: dict[str, Any], item: dict[str, Any]) -> dict[str, Any] | None:
        if state.get("answered"):
            return None
        if version != _version(item):
            raise RoundChangedError(CORRECTED)
        ms = None if latency_ms is None else max(0, min(latency_ms, MAX_LATENCY_MS))
        new = {**state, "answered": True, **({"ms": ms} if ms is not None else {})}
        if item["kind"] != "mcq":
            return {**new, "text": text.replace("\x00", "").strip()}
        if choice is None or not 0 <= choice < len(item["options"]):
            raise LookupError(choice)
        return {**new, "choice": choice, "result": "right" if choice == item["correct_index"] else "wrong"}
    return await _change(course_code, module_no, user, round_no, place, change)


async def rate(course_code: str, module_no: int, user: dict[str, Any], round_no: int, place: int, known: bool | None,
               points: list[bool]) -> dict[str, Any]:
    """How the student's own answer compares with the model answer, by themselves. For a written question
    they say which marking points they made; it is right when they made them all."""
    def change(state: dict[str, Any], item: dict[str, Any]) -> dict[str, Any] | None:
        if _done(state):
            return None
        if not state.get("answered"):
            raise RoundChangedError("Answer the question first, then compare")
        if item["kind"] == "written":
            if len(points) != len(item["points"]):
                raise RoundChangedError(CORRECTED)
            return {**state, "points": points, "result": "right" if all(points) else "partly" if any(points) else "wrong"}
        if item["kind"] != "card" or known is None:
            raise LookupError(place)
        return {**state, "result": "right" if known else "wrong"}
    return await _change(course_code, module_no, user, round_no, place, change)


async def _learn(user: dict[str, Any], course_code: str, module_no: int, item: dict[str, Any], state: dict[str, Any], key: str) -> dict[str, Any] | None:
    """Mastery, the event log and XP for a finished answer. Doing it again changes nothing."""
    email, iid, kind = user["email"], item_key(item["question"]), item["kind"]
    right = state["result"] == "right"
    if kind == "written":
        made = sum(p["marks"] for p, m in zip(item["points"], state["points"]) if m)
        right = is_right(made, item["marks"])
    await KnowledgeStateManager().update_state(
        email, course_code, item["topic"], item["bloom_level"], right, item_id=iid, log_id=key,
        source={"mcq": "quiz_retake", "card": "flashcard", "written": "self_check"}[kind],
        evidence={**evidence.help_before(await evidence.recent_help(email, course_code), item["topic"], datetime.now(timezone.utc)),
                  ("client_latency_ms" if kind == "card" else "latency_ms"): state.get("ms"), "revision": True})
    if kind == "card":
        reward = await award(user, course_code, "flashcard_review", FLASHCARD_XP, "flashcard_card", f"{iid}:{today_utc().isoformat()}")
    elif kind == "mcq" and right:
        reward = await award(user, course_code, "quiz_correct", quiz_points(item["bloom_level"]), "quiz_question", iid)
    else:
        reward = await award(user, course_code, "revision", 0, "revision", key)  # a day of studying, no XP
    # The event comes last: were it first, a crash in between would lose the evidence for good.
    first = await log_event_once(email, course_code, "revision_answered", key, {
            "module_no": module_no, "item_id": iid, "kind": kind, "topic": item["topic"], "bloom": item["bloom_level"],
            "result": state["result"], "self_rated": kind != "mcq", "latency_ms": state.get("ms")})
    return reward if first else None
