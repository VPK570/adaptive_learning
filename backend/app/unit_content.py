"""The flashcards and quiz of a unit, made once in the background and the same for every student (#202).

They are made from the pages the unit tells students to read. Each item keeps its place in the notes; one
the model can't place is dropped. Faculty can change single items. Students work on copies (`unit_cards`,
`quiz_draft`, `quiz`); `item_updates` says which changes reach them.
"""
import asyncio
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.courses import TransactionError, run_transaction
from app.db import get_db
from app.llm_json import safe_json_parse
from app.note_sources import PROMPT_FIELDS, attach_sources, numbered, pages_of, passage_of
from app.practice_items import _clean_cards, _valid_questions
from app.provider_router import router as client
from app.reader import find_document, readable_documents, record_key
from app.rewards import item_key

logger = logging.getLogger(__name__)

# New cards in round 1 and in round 2.
ROUND_CARDS = (8, 6)
QUESTIONS_PER_DIFFICULTY = 3
DIFFICULTIES = (("easy", (1, 2)), ("medium", (3, 4)), ("hard", (5, 6)))
MAX_PASSAGES = 10
PASSAGE_CHARS = 1500
# A passage shorter than this is a heading or a page number.
MIN_PASSAGE_CHARS = 60

BLOOM_WORDS = {1: "Remember", 2: "Understand", 3: "Apply", 4: "Analyze", 5: "Evaluate", 6: "Create"}


class ContentError(ValueError):
    """The cards or questions can't be made or changed like this; the message is for faculty."""


# ── What they are made from ──────────────────────────────────────────────────

def basis_of(unit: dict[str, Any]) -> str:
    """Changes when the unit gets other topics or pages."""
    pages = [[p["document"], p["first"], p["last"]] for p in unit["pages"]]
    return hashlib.sha256(json.dumps([sorted(unit["topics"]), sorted(pages)]).encode()).hexdigest()


async def unit_passages(course_code: str, unit: dict[str, Any]) -> list[dict[str, Any]]:
    """The text of the unit's pages in reading order. Descriptions of pictures only when there is no text."""
    documents = await readable_documents(course_code)
    ranges = []
    for part in unit["pages"]:
        doc = find_document(documents, part["document_id"], part["document"])
        if doc:
            ranges.append((doc["filename"], part["first"], part["last"]))
    if not ranges:
        return []
    db = await get_db()
    for table in ("text_chunk", "image_chunk"):
        rows = await db.query(
            f"SELECT id, text, page, source_title, topic FROM {table} "
            "WHERE course_code = $cc AND source_title IN $titles ORDER BY page, id",
            {"cc": course_code, "titles": sorted({r[0] for r in ranges})}) or []
        found, seen = [], set()
        for title, first, last in ranges:
            for r in rows:
                if (r["source_title"] == title and any(first <= p <= last for p in pages_of(r["page"], r["text"])) and str(r["id"]) not in seen
                        and len(r["text"].strip()) >= MIN_PASSAGE_CHARS):
                    seen.add(str(r["id"]))
                    found.append({**r, "has_image": table == "image_chunk"})
        if found:
            return found
    return []


def _spread(passages: list[dict], offset: float) -> list[dict]:
    """At most MAX_PASSAGES of them, evenly over the unit. Another offset (0 to 1) gives others."""
    if len(passages) <= MAX_PASSAGES:
        return passages
    step = len(passages) / MAX_PASSAGES
    return [passages[int((i + offset) * step)] for i in range(MAX_PASSAGES)]


# ── Asking the model ─────────────────────────────────────────────────────────

_FIELDS = {
    "card": "- 'question' and 'answer': the two sides of the card; keep the answer to one or two sentences\n",
    "question": ("- 'question': the question text\n"
                 "- 'options': an array of 4 string options (one clearly correct, three plausible distractors)\n"
                 "- 'correct_index': the 0-based index of the correct option\n"
                 "- 'explanation': a brief explanation of why that's correct\n"),
}


async def _ask(course_code: str, unit: dict, kind: str, count: int, levels: tuple[int, ...],
               passages: list[dict], avoid: list[str]) -> list[dict]:
    """Up to `count` new items that have a place in the notes, those with a quote first."""
    what = "flashcards" if kind == "card" else "multiple-choice quiz questions"
    names = ", ".join(f"{level} ({BLOOM_WORDS[level]})" for level in levels)
    skip = "Don't repeat any of these:\n" + "\n".join(f"- {q[:200]}" for q in avoid) + "\n" if avoid else ""
    prompt = f"""Based on the following course materials, write {count} {what} on: {', '.join(unit['topics'])}.
Use only what the materials say. Spread them over the topics, at these Bloom's Taxonomy levels: {names}.
{skip}Return ONLY a JSON array of objects, each with:
{_FIELDS[kind]}- 'bloom_level': an integer, one of {', '.join(map(str, levels))}
{PROMPT_FIELDS}
Ensure the JSON is complete and valid. Do not truncate the output.

MATERIALS:
{numbered(passages, max_chars=PASSAGE_CHARS)}
"""
    result = safe_json_parse(await client.chat(
        [{"role": "user", "content": prompt}], model=settings.QUIZ_MODEL, temperature=0.3, max_tokens=4096,
        purpose="unit_cards" if kind == "card" else "unit_quiz"))
    if kind == "card":
        if isinstance(result, dict):
            result = result.get("flashcards") or result.get("cards")
        items = _clean_cards(result, extra=("source", "quote"))
    else:
        items = _valid_questions(result)
    return (await place_items(items, unit, passages, course_code, levels, avoid))[:count]


async def place_items(items: list[dict], unit: dict, passages: list[dict], course_code: str,
                      levels: tuple[int, ...], avoid: list[str]) -> list[dict]:
    """The generated items that are new and have a place in the notes, those with a quote first. Each gets the
    topic of the passage it is based on, which is always one of the unit's own."""
    topics = {t.strip().casefold(): t for t in unit["topics"]}
    for item in items:
        about = passage_of(item, passages) or {}
        item["topic"] = topics.get(str(about.get("topic") or "").strip().casefold(), unit["topics"][0])
        item["bloom_level"] = min(levels, key=lambda level: abs(level - item["bloom_level"]))
    seen = {item_key(q) for q in avoid}
    placed = []
    for item in await attach_sources(items, passages, course_code):
        key = item_key(item["question"])
        if item.get("source") and key not in seen:
            seen.add(key)
            placed.append(item)
    return sorted(placed, key=lambda item: "quote" not in item["source"])


def _row(item: dict, kind: str) -> dict[str, Any]:
    fields = ("question", "topic", "bloom_level", "source",
              *(("answer",) if kind == "card" else ("options", "correct_index")))
    row = {k: item[k] for k in fields}
    if kind == "question":
        row["explanation"] = str(item.get("explanation") or "").strip()
    return row


async def _write_items(course_code: str, unit: dict) -> list[dict[str, Any]]:
    passages = await unit_passages(course_code, unit)
    if not passages:
        raise ContentError("The pages of this unit have no text to make cards and questions from")
    made: list[dict[str, Any]] = []
    # What faculty took out must not come back.
    removed = await _removed(str(unit["id"]))

    async def batch(kind: str, count: int, levels: tuple[int, ...], offset: float, **extra) -> None:
        got: list[dict] = []
        # Once more, with other passages, when much of it could not be used.
        for shift in (0.0, 0.5):
            avoid = [m["question"] for m in [*removed, *made, *got] if kind == ("card" if m.get("answer") else "question")]
            got += await _ask(course_code, unit, kind, count - len(got), levels,
                              _spread(passages, (offset + shift) % 1), avoid)
            if len(got) * 2 > count:
                break
        made.extend({**_row(item, kind), "kind": kind, **extra} for item in got)

    for number, count in enumerate(ROUND_CARDS, 1):
        await batch("card", count, (1, 2, 3), 0.25 * number, round=number)
    for i, (_, levels) in enumerate(DIFFICULTIES):
        await batch("question", QUESTIONS_PER_DIFFICULTY, levels, 0.3 * i)
    kinds = {m["kind"] for m in made}
    if kinds != {"card", "question"}:
        raise ContentError(f"No usable {'quiz questions' if 'card' in kinds else 'flashcards'} came out of the notes. Try again.")
    return [{**m, "position": i, "course_code": course_code, "unit_id": str(unit["id"])} for i, m in enumerate(made)]


# ── Making them in the background ────────────────────────────────────────────

async def _enqueue(**kwargs) -> None:
    from app.tasks import make_unit_content_task
    await asyncio.to_thread(make_unit_content_task.apply_async, kwargs=kwargs)


async def queue_content(course_code: str, unit_ids: list[str], owner_email: str) -> None:
    """Make the cards and quiz of these units, replacing what they have. Never raises for a broker that is
    down: faculty see the unit as failed and can try again."""
    db = await get_db()
    queue_works = True
    for unit_id in unit_ids:
        run = uuid.uuid4().hex
        await db.query(
            "UPSERT type::record('unit_content', $key) SET course_code = $cc, unit_id = $unit, status = 'making', "
            "run = $run, error = NONE",
            {"key": record_key(unit_id, "unit"), "cc": course_code, "unit": unit_id, "run": run})
        if queue_works:
            try:
                await _enqueue(course_code=course_code, unit_id=unit_id, run=run, owner_email=owner_email)
                continue
            except Exception:
                logger.exception("Could not queue the content of %s", unit_id)
                queue_works = False
        await fail_content(unit_id, run, "It couldn't be queued. Try again in a minute.")


async def queue_missing(course_code: str, owner_email: str) -> None:
    """For every published unit that has no cards and quiz yet, or where making them failed."""
    db = await get_db()
    units = await db.query("SELECT VALUE <string> id FROM unit WHERE course_code = $cc AND status = 'published' "
                           "ORDER BY id", {"cc": course_code}) or []
    fine = await db.query("SELECT VALUE unit_id FROM unit_content WHERE course_code = $cc AND status != 'failed'",
                          {"cc": course_code}) or []
    await queue_content(course_code, [u for u in units if u not in set(fine)], owner_email)


async def fail_content(unit_id: str, run: str, message: str) -> None:
    await (await get_db()).query(
        "UPDATE type::record('unit_content', $key) SET status = 'failed', error = $error WHERE run = $run",
        {"key": record_key(unit_id, "unit"), "run": run, "error": message})


async def make_content(course_code: str, unit_id: str, run: str) -> int:
    """What the background task does. Returns how many items there are now, 0 when it is no longer wanted."""
    unit = await load_unit(course_code, unit_id)
    state = await _state(unit_id)
    if unit is None or not state or state["run"] != run or state["status"] == "ready":
        return 0
    items = await _write_items(course_code, unit)
    try:
        await run_transaction(
            await get_db(),
            """BEGIN TRANSACTION;
            LET $ours = UPDATE type::record('unit_content', $key) SET status = 'ready', error = NONE, basis = $basis
                WHERE run = $run;
            IF array::len($ours) = 0 { THROW 'replaced'; };
            DELETE unit_item WHERE unit_id = $unit AND removed_at = NONE;
            INSERT INTO unit_item $items;
            COMMIT TRANSACTION;""",
            {"key": record_key(unit_id, "unit"), "run": run, "unit": unit_id, "basis": basis_of(unit), "items": items})
    except TransactionError as e:
        if "replaced" not in str(e):
            raise
        return 0
    return len(items)


# ── Reading and changing them ────────────────────────────────────────────────

async def load_unit(course_code: str, unit_id: str) -> dict[str, Any] | None:
    key = record_key(unit_id, "unit")
    rows = await (await get_db()).query(
        "SELECT * FROM type::record('unit', $key) WHERE course_code = $cc", {"key": key, "cc": course_code}) if key else []
    return rows[0] if rows else None


async def _state(unit_id: str) -> dict[str, Any] | None:
    rows = await (await get_db()).query(
        "SELECT * FROM type::record('unit_content', $key)", {"key": record_key(unit_id, "unit")})
    return rows[0] if rows else None


async def unit_items(unit_id: str, kind: str | None = None) -> list[dict[str, Any]]:
    return await (await get_db()).query(
        "SELECT * FROM unit_item WHERE unit_id = $unit AND removed_at = NONE AND ($kind = NONE OR kind = $kind) "
        "ORDER BY position, id", {"unit": unit_id, "kind": kind}) or []


async def _removed(unit_id: str) -> list[dict[str, Any]]:
    return await (await get_db()).query(
        "SELECT question, answer FROM unit_item WHERE unit_id = $unit AND removed_at != NONE", {"unit": unit_id}) or []


async def content_states(course_code: str) -> dict[str, dict[str, Any]]:
    rows = await (await get_db()).query("SELECT * FROM unit_content WHERE course_code = $cc", {"cc": course_code}) or []
    return {r["unit_id"]: r for r in rows}


def shown_state(unit: dict[str, Any], state: dict[str, Any] | None) -> dict[str, Any]:
    """`outdated`: the unit's topics or pages were changed after its cards and quiz were made."""
    if state is None:
        return {"status": "none", "error": None, "outdated": False}
    return {"status": state["status"], "error": state.get("error"),
            "outdated": state["status"] == "ready" and state.get("basis") != basis_of(unit)}


async def waiting(course_code: str, unit_id: str) -> dict[str, Any]:
    """For a student who opens a unit that has no cards or questions: are they on their way? A unit that was
    published before units had any gets them now."""
    state = await _state(unit_id)
    if state is None:
        await queue_content(course_code, [unit_id], "")
        state = await _state(unit_id)
    return {"status": "failed" if not state or state["status"] == "failed" else "making"}


def difficulty(bloom_level: int) -> str:
    """Easy, medium or hard: what a Bloom level is called in units and module tests."""
    return next(name for name, levels in DIFFICULTIES if bloom_level in levels)


def shown_item(row: dict[str, Any]) -> dict[str, Any]:
    out = {"id": str(row["id"]), "topic": row["topic"], "question": row["question"], "source": row["source"],
           "edited": row["edited"]}
    if row["kind"] == "card":
        return {**out, "answer": row["answer"], "round": row["round"]}
    return {**out, "options": row["options"], "correct_index": row["correct_index"],
            "explanation": row.get("explanation") or "", "difficulty": difficulty(row["bloom_level"])}


async def faculty_content(unit: dict[str, Any]) -> dict[str, Any]:
    items = await unit_items(str(unit["id"]))
    return {**shown_state(unit, await _state(str(unit["id"]))),
            "cards": [shown_item(r) for r in items if r["kind"] == "card"],
            "questions": [shown_item(r) for r in items if r["kind"] == "question"]}


async def _item(unit_id: str, item_id: str) -> dict[str, Any]:
    key = record_key(item_id, "unit_item")
    rows = await (await get_db()).query(
        "SELECT * FROM type::record('unit_item', $key) WHERE unit_id = $unit AND removed_at = NONE",
        {"key": key, "unit": unit_id}) if key else []
    if not rows:
        raise LookupError(item_id)
    return rows[0]


# What a change does to the reports about the item (#209). Another question in its place can be reported anew.
_REPORTS_FIXED = "UPDATE item_report SET status = 'fixed' WHERE item_id = $item AND status = 'open';"
_REPORTS_OVER = "DELETE item_report WHERE item_id = $item;"


async def _change_item(row: dict[str, Any], values: dict[str, Any], reports: str = _REPORTS_FIXED) -> None:
    """Every change counts up `rev`: that is how copies notice it (see `item_updates`)."""
    try:
        await run_transaction(
            await get_db(),
            f"""BEGIN TRANSACTION;
            LET $changed = UPDATE $id MERGE $values WHERE rev = $rev;
            IF array::len($changed) = 0 {{ THROW 'item_changed'; }};
            {reports}
            COMMIT TRANSACTION;""",
            {"id": row["id"], "item": str(row["id"]), "values": {**values, "rev": row["rev"] + 1}, "rev": row["rev"]})
    except TransactionError as e:
        if "item_changed" not in str(e):
            raise
        raise ContentError("Someone else changed this in the meantime. Reload the page to see it.") from None


async def edit_item(unit_id: str, item_id: str, values: dict[str, Any]) -> None:
    """Raises LookupError for an unknown item and ContentError for values that make no card or question."""
    row = await _item(unit_id, item_id)
    if row["kind"] == "card":
        clean = _clean_cards([{**values, "bloom_level": row["bloom_level"]}])
        if not clean:
            raise ContentError("A card needs a question and an answer")
        fields = ("question", "answer")
    else:
        clean = _valid_questions([{**values, "bloom_level": row["bloom_level"]}])
        if not clean:
            raise ContentError("A question needs at least two different options, one of them marked as correct")
        clean[0]["explanation"] = str(values.get("explanation") or "").strip()
        fields = ("question", "options", "correct_index", "explanation")
    await _change_item(row, {**{k: clean[0][k] for k in fields}, "edited": True})


async def delete_item(unit_id: str, item_id: str) -> None:
    """Nobody gets it any more, except in the results of those who answered it."""
    row = await _item(unit_id, item_id)
    others = [r for r in await unit_items(unit_id, row["kind"]) if r["id"] != row["id"]]
    if not others:
        raise ContentError(f"This is the unit's last {row['kind']}. Edit it or write a new one instead.")
    await _change_item(row, {"removed_at": datetime.now(timezone.utc)})


async def remake_item(course_code: str, unit: dict[str, Any], item_id: str) -> None:
    """Another card or question in place of this one, at the same level."""
    unit_id = str(unit["id"])
    row = await _item(unit_id, item_id)
    passages = await unit_passages(course_code, unit)
    if not passages:
        raise ContentError("The pages of this unit have no text to make it from")
    levels = (1, 2, 3) if row["kind"] == "card" else next(ls for _, ls in DIFFICULTIES if row["bloom_level"] in ls)
    avoid = [r["question"] for r in [*await unit_items(unit_id, row["kind"]), *await _removed(unit_id)]]
    got = await _ask(course_code, unit, row["kind"], 2, levels, _spread(passages, uuid.uuid4().int % 100 / 100), avoid)
    if not got:
        raise ContentError("Nothing new came out of the notes. Try again, or edit it yourself.")
    await _change_item(row, {**_row(got[0], row["kind"]), "edited": False, "made": (row.get("made") or 0) + 1}, _REPORTS_OVER)
