"""Units: a module cut into small parts to read, practise and be quizzed on (#197, #198).

The split is worked out from the approved syllabus and the topic and page of the notes' chunks, so the
same course always gives the same units. Faculty edit a module's units as a whole and publish them;
students only ever see published ones.
"""
import uuid
from typing import Any

from app.courses import TransactionError, run_transaction
from app.db import get_db
from app.note_sources import pages_of
from app.reader import find_document, readable_documents, record_key
from app.topics import get_curriculum_structure
from app.unit_content import content_states, shown_state

# A unit is about this much work, see _effort().
TARGET_EFFORT = 8.0
MAX_TOPICS_PER_UNIT = 4
CHARS_PER_PAGE = 1500
# Pages without text of their own (a figure, a divider slide) don't break a range in two.
MAX_PAGE_GAP = 1
MAX_TITLE_LENGTH = 120
# Topics approved before modules existed have no module number; units and exams store this one.
NO_MODULE = 0

Pages = dict[str, set[int]]  # document title -> page numbers


class UnitError(ValueError):
    """The change can't be made; the message is for faculty."""


class UnitConflictError(UnitError):
    """The units were changed by someone else in the meantime."""


async def course_modules(course_code: str) -> list[dict[str, Any]]:
    """The approved modules that are assessed, with their topics in syllabus order."""
    curriculum = await get_curriculum_structure(course_code)
    return [
        {"module_no": NO_MODULE if m["module_no"] is None else m["module_no"], "title": m["title"], "topics": m["topics"]}
        for m in curriculum["modules"] if m["assessable"]
    ]


async def module_names(course_codes: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Number and title of the modules in ``course_modules``, in the same order, for several courses at once."""
    db, params = await get_db(), {"ccs": course_codes}
    rows = await db.query("SELECT course_code, module_no, title, assessable FROM course_module WHERE course_code IN $ccs "
                          "ORDER BY module_no", params) or []
    placed = await db.query("SELECT course_code, module_no FROM course_topic WHERE course_code IN $ccs "
                            "GROUP BY course_code, module_no", params) or []
    out: dict[str, list[dict[str, Any]]] = {}
    for code in course_codes:
        mine = [r for r in rows if r["course_code"] == code]
        known = {r["module_no"] for r in mine}
        out[code] = [{"module_no": r["module_no"], "title": r["title"]} for r in mine if r.get("assessable", True)]
        if any(t["course_code"] == code and t.get("module_no") not in known for t in placed):
            out[code].append({"module_no": NO_MODULE, "title": "Topics"})
    return out


# ── Working out the units ────────────────────────────────────────────────────

def _in_study_order(topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Syllabus order, except that a topic comes after its prerequisites in the same module."""
    left = list(topics)
    out: list[dict[str, Any]] = []
    while left:
        waiting = {t["topic_name"] for t in left}
        # A circle of prerequisites has no right order: go on with the syllabus.
        ready = next((t for t in left if not waiting & (set(t["prerequisites"]) - {t["topic_name"]})), left[0])
        left.remove(ready)
        out.append(ready)
    return out


def _effort(topic: dict[str, Any], chars: int) -> float:
    """How much there is to a topic: its notes in full pages, plus how involved it is. The syllabus has no
    difficulty, so the number of subtopics and prerequisites stands in for it."""
    return 1 + chars / CHARS_PER_PAGE + 0.25 * len(topic["subtopics"]) + 0.5 * len(topic["prerequisites"])


def _group(efforts: list[float]) -> list[int]:
    """Sizes of consecutive groups whose efforts come closest to the target, never above the topic limit."""
    best: list[tuple[float, list[int]]] = [(0.0, [])]
    for end in range(1, len(efforts) + 1):
        options = []
        for size in range(1, min(MAX_TOPICS_PER_UNIT, end) + 1):
            cost, sizes = best[end - size]
            options.append((cost + (sum(efforts[end - size:end]) - TARGET_EFFORT) ** 2, [*sizes, size]))
        best.append(min(options))
    return best[-1][1]


def _ranges(pages: Pages, order: list[str]) -> list[dict[str, Any]]:
    """Page ranges per document, documents in the given order."""
    out: list[dict[str, Any]] = []
    for document in sorted(pages, key=order.index):
        last = None
        for page in sorted(pages[document]):
            if last is not None and page - last <= MAX_PAGE_GAP + 1:
                out[-1]["last"] = page
            else:
                out.append({"document": document, "first": page, "last": page})
            last = page
    return out


def _title(names: list[str]) -> str:
    title = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    if len(title) > MAX_TITLE_LENGTH and len(names) > 1:
        rest = len(names) - 1
        title = f"{names[0]} and {rest} more topic{'s' if rest > 1 else ''}"
    return title if len(title) <= MAX_TITLE_LENGTH else title[:MAX_TITLE_LENGTH - 1].rstrip() + "…"


async def _topic_notes(course_code: str, documents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per topic (lower case) the pages about it and how much text they have."""
    titles = {d["filename"] for d in documents}
    rows = await (await get_db()).query(
        # `marks`: the text at each page marker, which is enough to tell the pages without loading the notes.
        "SELECT topic, source_title, page, string::len(text) AS chars, "
        "array::join(string::split(text, '[Page ').map(|$t, $i| IF $i = 0 { '' } ELSE { '[Page ' + string::slice($t, 0, 40) }), '\n') AS marks "
        "FROM text_chunk WHERE course_code = $cc AND topic != ''", {"cc": course_code}) or []
    notes: dict[str, dict[str, Any]] = {}
    for r in rows:
        page = r.get("page")
        if r["source_title"] not in titles or not isinstance(page, int) or page < 1:
            continue
        found = notes.setdefault(r["topic"].strip().casefold(), {"chars": 0, "pages": {}})
        found["chars"] += r["chars"]
        found["pages"].setdefault(r["source_title"], set()).update(pages_of(page, r["marks"]))
    return notes


def _document_order(documents: list[dict[str, Any]]) -> list[str]:
    """Titles in the order they were uploaded, which is usually the order they are taught in."""
    return list(dict.fromkeys(d["filename"] for d in reversed(documents)))


async def split_course(course_code: str) -> None:
    """Make draft units for every topic that has notes and isn't in a published unit. Drafts from
    before are replaced; published units stay exactly as they are."""
    documents = await readable_documents(course_code)
    notes = await _topic_notes(course_code, documents)
    order = _document_order(documents)
    ids = {d["filename"]: str(d["id"]) for d in reversed(documents)}  # the newest wins
    published = await (await get_db()).query(
        "SELECT module_no, position, topics FROM unit WHERE course_code = $cc AND status = 'published'",
        {"cc": course_code}) or []
    taken = {t for u in published for t in u["topics"]}

    units = []
    for module in await course_modules(course_code):
        topics = [t for t in _in_study_order(module["topics"])
                  if t["topic_name"] not in taken and t["topic_name"].strip().casefold() in notes]
        about = [notes[t["topic_name"].strip().casefold()] for t in topics]
        position = max((u["position"] for u in published if u["module_no"] == module["module_no"]), default=0)
        start = 0
        for size in _group([_effort(t, n["chars"]) for t, n in zip(topics, about, strict=True)]):
            pages: Pages = {}
            for note in about[start:start + size]:
                for document, numbers in note["pages"].items():
                    pages.setdefault(document, set()).update(numbers)
            names = [t["topic_name"] for t in topics[start:start + size]]
            position += 1
            units.append({
                "course_code": course_code, "module_no": module["module_no"], "position": position,
                "title": _title(names), "topics": names, "status": "draft",
                "pages": [{**r, "document_id": ids[r["document"]]} for r in _ranges(pages, order)],
            })
            start += size
    await _change_units(
        """BEGIN TRANSACTION;
        IF (SELECT VALUE id FROM unit WHERE course_code = $cc AND status = 'published').len() != $published {
            THROW 'units changed';
        };
        DELETE unit WHERE course_code = $cc AND status = 'draft';
        INSERT INTO unit $units;
        COMMIT TRANSACTION;""",
        {"cc": course_code, "units": units, "published": len(published)})


# ── Looking at and changing them ─────────────────────────────────────────────

async def _change_units(sql: str, params: dict[str, Any]) -> None:
    """Run a transaction that throws 'units changed' when it finds other units than we based it on."""
    try:
        await run_transaction(await get_db(), sql, params)
    except TransactionError as e:
        if "units changed" not in str(e):
            raise
        raise UnitConflictError("Someone else changed these units. Reload the page to see them.") from e


async def _units(course_code: str) -> list[dict[str, Any]]:
    return await (await get_db()).query(
        "SELECT * FROM unit WHERE course_code = $cc ORDER BY module_no, position, created_at, id",
        {"cc": course_code}) or []


async def faculty_units(course_code: str) -> dict[str, Any]:
    """Everything faculty need to check the units: per module its units and the topics in none of them,
    and where each topic is in the notes."""
    documents = await readable_documents(course_code)
    notes = await _topic_notes(course_code, documents)
    order = _document_order(documents)
    units = await _units(course_code)
    started = {r["unit_id"]: r["students"] for r in await (await get_db()).query(
        "SELECT unit_id, count() AS students FROM unit_progress WHERE course_code = $cc "
        "AND (read_at OR flashcards_at OR quiz_at) GROUP BY unit_id",
        {"cc": course_code}) or []}

    content = await content_states(course_code)

    modules = await course_modules(course_code)
    known = {m["module_no"] for m in modules}
    # Units of a module that a newer syllabus no longer has.
    for no in sorted({u["module_no"] for u in units} - known):
        modules.append({"module_no": no, "title": "Not in the syllabus any more", "topics": []})
    placed = {t for u in units for t in u["topics"]}
    topic_pages: dict[str, list[dict[str, Any]]] = {}
    out = []
    for module in modules:
        unplaced = {True: [], False: []}
        for topic in module["topics"]:
            name = topic["topic_name"]
            found = notes.get(name.strip().casefold())
            if found:
                topic_pages[name] = _ranges(found["pages"], order)
            if name not in placed:
                unplaced[bool(found)].append(name)
        out.append({
            "module_no": module["module_no"], "title": module["title"],
            "topics_not_in_a_unit": unplaced[True], "topics_without_notes": unplaced[False],
            "units": [{
                "id": str(u["id"]), "title": u["title"], "topics": u["topics"], "status": u["status"],
                "started": started.get(str(u["id"]), 0),
                "content": shown_state(u, content.get(str(u["id"]))),
                "pages": [_shown(p, documents) for p in u["pages"]],
            } for u in units if u["module_no"] == module["module_no"]],
        })
    return {
        "modules": out, "topic_pages": topic_pages,
        "documents": [{"name": title, "file_url": find_document(documents, "", title)["file_url"]} for title in order],
    }


def _shown(part: dict[str, Any], documents: list[dict[str, Any]]) -> dict[str, Any]:
    doc = find_document(documents, part["document_id"], part["document"])
    return {"document": doc["filename"] if doc else part["document"], "first": part["first"], "last": part["last"],
            "missing": doc is None}


async def save_module(course_code: str, module_no: int, wanted: list[dict[str, Any]]) -> None:
    """Replace a module's units with ``wanted`` (id or None, title, topics, pages), in that order.

    Progress is kept: a unit that is merged away hands its students' progress to the units that now have
    its topics, and a new unit starts with the progress of the units its topics came from.
    """
    documents = await readable_documents(course_code)
    everything = await _units(course_code)
    old = {str(u["id"]): u for u in everything if u["module_no"] == module_no}
    module = next((m for m in await course_modules(course_code) if m["module_no"] == module_no), None)
    if module is None and not old:
        raise UnitError("This module isn't in the syllabus")
    live = {t["topic_name"] for t in module["topics"]} if module else set()
    elsewhere = {t for u in everything if u["module_no"] != module_no for t in u["topics"]}
    had = {t: str(u["id"]) for u in old.values() for t in u["topics"]}

    ids = [w["id"] for w in wanted if w["id"]]
    topics = [t for w in wanted for t in w["topics"]]
    if not set(ids) <= set(old):
        raise UnitConflictError("Someone else changed these units. Reload the page to see them.")
    if len(ids) != len(set(ids)) or len(topics) != len(set(topics)):
        raise UnitError("Each topic can only be in one unit")
    if unknown := set(topics) - live - set(had):
        raise UnitError(f"Not a topic of this module: {', '.join(sorted(unknown))}")
    if twice := (set(topics) - set(had)) & elsewhere:
        raise UnitError(f"Already in a unit of another module: {', '.join(sorted(twice))}")
    # Topics that a newer syllabus dropped may go; the others need a unit.
    if lost := (set(had) & live) - set(topics):
        raise UnitConflictError(f"Not in any unit: {', '.join(sorted(lost))}. Reload the page if you didn't remove them.")

    changed, new, copies = [], [], []
    for position, w in enumerate(wanted, 1):
        pages = []
        for p in w["pages"]:
            doc = find_document(documents, "", p["document"])
            if doc is None:
                raise UnitError(f"“{p['document']}” is no longer in the notes. Take its pages out of “{w['title']}”.")
            if p["first"] > p["last"]:
                raise UnitError(f"The pages of “{w['title']}” end before they start")
            pages.append({"document_id": str(doc["id"]), "document": doc["filename"],
                          "first": p["first"], "last": p["last"]})
        row = {"position": position, "title": w["title"], "topics": w["topics"], "pages": pages}
        # In the order of the topics, each once.
        sources = list(dict.fromkeys(had[t] for t in w["topics"] if t in had))
        if w["id"]:
            changed.append({**row, "key": record_key(w["id"], "unit")})
            sources = [s for s in sources if s not in ids]
        else:
            key = uuid.uuid4().hex
            # Part of a published unit stays visible to students.
            published = any(old[s]["status"] == "published" for s in sources)
            new.append({**row, "id": key, "course_code": course_code, "module_no": module_no,
                        "status": "published" if published else "draft"})
        target = w["id"] or f"unit:{key}"
        copies += [{"source": s, "target": target} for s in sources]
        if w["id"] and any(old[s]["status"] == "published" for s in sources):
            changed[-1]["publish"] = True
    if any(not row["pages"] for row in new if row["status"] == "published") or any(
            not row["pages"] for row in changed
            if row.get("publish") or old[f"unit:{row['key']}"]["status"] == "published"):
        raise UnitError("A published unit needs pages to read")

    await _change_units(
        """BEGIN TRANSACTION;
        LET $now = SELECT VALUE <string> id FROM unit WHERE course_code = $cc AND module_no = $no;
        IF array::sort($now) != $before { THROW 'units changed'; };
        LET $progress = SELECT * FROM unit_progress WHERE unit_id IN $copies.source;
        FOR $c IN $copies {
            FOR $p IN $progress[WHERE unit_id = $c.source] {
                UPSERT type::record('unit_progress', crypto::sha256(string::concat($p.user_id, '|', $c.target)))
                    SET user_id = $p.user_id, course_code = $cc, unit_id = $c.target,
                        skipped_at = IF quiz_at { skipped_at } ELSE { $p.skipped_at },
                        read_at = read_at ?? $p.read_at, flashcards_at = flashcards_at ?? $p.flashcards_at,
                        quiz_at = quiz_at ?? $p.quiz_at;
            };
        };
        FOR $u IN $changed {
            UPDATE type::record('unit', $u.key) SET position = $u.position, title = $u.title, topics = $u.topics,
                pages = $u.pages, status = IF $u.publish { 'published' } ELSE { status };
        };
        INSERT INTO unit $new;
        DELETE unit WHERE course_code = $cc AND module_no = $no AND <string> id IN $gone;
        COMMIT TRANSACTION;""",
        {"cc": course_code, "no": module_no, "before": sorted(old), "copies": copies, "changed": changed, "new": new,
         "gone": sorted(set(old) - set(ids))})


async def publish_module(course_code: str, module_no: int) -> None:
    """Show all units of a module to students."""
    documents = await readable_documents(course_code)
    units = [u for u in await _units(course_code) if u["module_no"] == module_no]
    if not units:
        raise UnitError("This module has no units yet")
    for u in units:
        if not any(find_document(documents, p["document_id"], p["document"]) for p in u["pages"]):
            raise UnitError(f"“{u['title']}” has no pages to read. Add some before publishing.")
    await (await get_db()).query(
        "UPDATE unit SET status = 'published' WHERE course_code = $cc AND module_no = $no AND id IN $ids",
        {"cc": course_code, "no": module_no, "ids": [u["id"] for u in units]})
