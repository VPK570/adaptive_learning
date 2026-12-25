"""The test at the end of a module: one paper, the same for every student, so that marks can be compared (#212).

It is made in the background from the notes of the module's published units, one small call per unit and kind
of question. The code, not the prompt, sees to it that every unit is asked about. Faculty then edit and
publish it.

**After the first student has started, the paper is locked.** Everybody answers the same questions for the
same marks. Two corrections are left, and both count for everybody, also for those who have handed in:

- another correct option for a multiple-choice question (`correct_key`);
- cancelling a question (`cancel_question`): it counts for nobody, and the total is that much lower.

**When units change.** A unit is covered when a live question is on one of its topics, so merging, splitting and
renaming units keeps the paper valid. If a published unit is not covered any more and nobody has started, students
don't get the paper until faculty have made it again. A locked paper stays as it is for everyone.

Marks of multiple-choice answers aren't stored but worked out from the paper whenever they are shown, so a
correction needs no second round of marking.
"""
import asyncio
import hashlib
import logging
import uuid
from typing import Any, NamedTuple

from app.config import settings
from app.courses import TransactionError, run_transaction
from app.db import get_db
from app.llm_json import safe_json_parse
from app.note_sources import PROMPT_FIELDS, numbered
from app.paper_generator import PaperMismatchError, check_answer
from app.provider_router import router as client
from app.unit_content import (
    BLOOM_WORDS,
    PASSAGE_CHARS,
    ContentError,
    _spread,
    basis_of,
    difficulty,
    place_items,
    unit_items,
    unit_passages,
)
from app.units import NO_MODULE, course_modules

logger = logging.getLogger(__name__)


class Kind(NamedTuple):
    name: str
    marks: int
    levels: tuple[int, ...]
    points: int


# The question types of `paper_generator`, with what one is worth here and how many marking points it gets.
KINDS = {
    "mcq": Kind("multiple-choice", 1, (1, 2, 3), 0),
    "short_answer": Kind("short-answer", 3, (2, 3), 3),
    "long_answer": Kind("long-answer", 8, (4, 5), 4),
}
MIN_MCQ, MIN_SHORT, MAX_LONG = 6, 2, 3
MAX_TEXT, MAX_POINT = 4000, 500


def paper_key(course_code: str, module_no: int) -> str:
    return hashlib.sha256(f"{course_code}|{module_no}".encode()).hexdigest()


# ── The shape of the paper ───────────────────────────────────────────────────

def blueprint(units: int) -> list[dict[str, int]]:
    """How many questions of each kind every unit gets. Every unit gets multiple choice and a short answer;
    the long ones are spread over the module, or the test of a big module would take all day."""
    long = min(MAX_LONG, (units + 1) // 2)
    long_in = {i * units // long for i in range(long)}
    return [{"mcq": max(2, -(-MIN_MCQ // units)), "short_answer": max(1, -(-MIN_SHORT // units)),
             "long_answer": int(i in long_in)} for i in range(units)]


def live(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [q for q in questions if not q.get("cancelled")]


def total_marks(questions: list[dict[str, Any]]) -> int:
    return sum(q["marks"] for q in live(questions))


def uncovered(units: list[dict[str, Any]], questions: list[dict[str, Any]]) -> list[str]:
    """The titles of the units that no question is about."""
    asked = {q["topic"] for q in live(questions)}
    return [u["title"] for u in units if not asked & set(u["topics"])]


def problem(units: list[dict[str, Any]], questions: list[dict[str, Any]]) -> str | None:
    """Why this can't be the module's test, for faculty."""
    if missing := uncovered(units, questions):
        return f"Nothing is asked about {', '.join(f'“{t}”' for t in missing)}. Every unit needs a question."
    if absent := [k.name for t, k in KINDS.items() if t not in {q["type"] for q in live(questions)}]:
        return f"The test needs all three kinds of questions. There is no {' and no '.join(absent)} question."
    return None


def is_open(test: dict[str, Any] | None, units: list[dict[str, Any]]) -> bool:
    """Whether students who have finished the units can take it."""
    return bool(test and test["status"] == "ready" and test.get("published_at")
                and (test.get("locked_at") or not uncovered(units, test["questions"])))


def _points(raw: Any, marks: int) -> list[dict[str, Any]]:
    """Marking points with the question's marks shared out over them. The model only says what they are."""
    texts = []
    for p in raw if isinstance(raw, list) else []:
        text = p.get("text") if isinstance(p, dict) else p
        if isinstance(text, str) and text.strip():
            texts.append(text.strip()[:MAX_POINT])
    texts = list(dict.fromkeys(texts))
    if not 2 <= len(texts) <= marks:
        raise PaperMismatchError(f"needs 2 to {marks} different marking points")
    each, extra = divmod(marks, len(texts))
    return [{"text": t, "marks": each + (i < extra)} for i, t in enumerate(texts)]


def usable(raw: Any, kind: str) -> dict[str, Any]:
    """A generated question reduced to what the paper stores. Raises PaperMismatchError."""
    if not isinstance(raw, dict) or not isinstance(raw.get("question"), str) or not raw["question"].strip():
        raise PaperMismatchError("missing question text")
    q = dict(raw)
    check_answer(q, kind)
    out = {"type": kind, "marks": KINDS[kind].marks, "question": q["question"].strip()[:MAX_TEXT]}
    if kind == "mcq":
        return {**out, "options": q["options"], "correct_index": q["options"].index(q["answer"]),
                "answer": str(q.get("explanation") or "").strip()[:MAX_TEXT]}
    return {**out, "answer": str(q["answer"]).strip()[:MAX_TEXT], "points": _points(q.get("points"), out["marks"])}


# ── Asking the model ─────────────────────────────────────────────────────────

_FIELDS = {
    "mcq": ("- 'options': an array of 4 string options (one clearly correct, three plausible distractors)\n"
            "- 'answer': the text of the correct option\n"
            "- 'explanation': one or two sentences on why it is correct\n"),
    "short_answer": ("- 'answer': a model answer of 2 to 4 sentences\n"
                     "- 'points': an array of exactly {points} short strings, the separate things an answer must say to get full marks. "
                     "Each can be judged without the others\n"),
    "long_answer": ("- 'answer': a model answer of one or two paragraphs\n"
                    "- 'points': an array of exactly {points} short strings, the separate things an answer must say to get full marks. "
                    "Each can be judged without the others\n"),
}


async def _ask(course_code: str, unit: dict, kind: str, count: int, passages: list[dict], avoid: list[str]) -> list[dict]:
    """Up to `count` new questions with a place in the notes. Unusable ones are left out."""
    spec = KINDS[kind]
    levels = ", ".join(f"{level} ({BLOOM_WORDS[level]})" for level in spec.levels)
    skip = "Don't repeat any of these:\n" + "\n".join(f"- {q[:200]}" for q in avoid) + "\n" if avoid else ""
    prompt = f"""Write {count} {spec.name} exam questions, {spec.marks} mark{'s' if spec.marks > 1 else ''} each, on: {', '.join(unit['topics'])}.
Use only what the course materials below say. Spread them over the topics, at these Bloom's Taxonomy levels: {levels}.
{skip}Return ONLY a JSON array of objects, each with:
- 'question': the question text
{_FIELDS[kind].format(points=spec.points)}- 'bloom_level': an integer, one of {', '.join(map(str, spec.levels))}
{PROMPT_FIELDS}
Ensure the JSON is complete and valid. Do not truncate the output.

MATERIALS:
{numbered(passages, max_chars=PASSAGE_CHARS)}
"""
    result = safe_json_parse(await client.chat(
        [{"role": "user", "content": prompt}], model=settings.QUIZ_MODEL, temperature=0.3, max_tokens=4096,
        purpose="module_test"))
    if isinstance(result, dict):
        result = result.get("questions") or [result]
    found = []
    for raw in result if isinstance(result, list) else []:
        try:
            item = usable(raw, kind)
        except PaperMismatchError as e:
            logger.info("module test question left out: %s", e)
            continue
        level = raw.get("bloom_level")
        found.append({**item, "bloom_level": level if isinstance(level, int) else spec.levels[0],
                      "source": raw.get("source"), "quote": raw.get("quote")})
    placed = await place_items(found, unit, passages, course_code, spec.levels, avoid)
    return [{**q, "id": uuid.uuid4().hex[:12], "edited": False} for q in placed[:count]]


async def _write(course_code: str, units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    passages = {}
    for unit in units:
        passages[str(unit["id"])] = await unit_passages(course_code, unit)
        if not passages[str(unit["id"])]:
            raise ContentError(f"The pages of “{unit['title']}” have no text to make questions from")
    made: list[dict[str, Any]] = []

    async def ask(unit: dict, kind: str, count: int) -> None:
        got: list[dict] = []
        quiz = [i["question"] for i in await unit_items(str(unit["id"]), "question")]
        for shift in (0.0, 0.5):  # once more, with other passages, when one is missing
            avoid = [*quiz, *(q["question"] for q in [*made, *got])]
            got += await _ask(course_code, unit, kind, count - len(got), _spread(passages[str(unit["id"])], shift), avoid)
            if len(got) == count:
                break
        made.extend(got)

    plan = blueprint(len(units))
    for kind in KINDS:
        for unit, wanted in zip(units, plan, strict=True):
            if wanted[kind]:
                await ask(unit, kind, wanted[kind])
        if not any(q["type"] == kind for q in made):
            for unit in units:
                await ask(unit, kind, 1)
                if any(q["type"] == kind for q in made):
                    break
    if why := problem(units, made):
        raise ContentError(f"The notes didn’t give enough usable questions. {why}")
    return made


# ── Making it in the background ──────────────────────────────────────────────

async def _enqueue(**kwargs) -> None:
    from app.tasks import make_module_test_task
    await asyncio.to_thread(make_module_test_task.apply_async, kwargs=kwargs)


async def _enqueue_follow_up() -> None:
    from app.tasks import resume_marking_task
    await asyncio.to_thread(resume_marking_task.apply_async)


async def tested_units(course_code: str, module_no: int) -> list[dict[str, Any]]:
    """The published units the test is about."""
    return await (await get_db()).query(
        "SELECT * FROM unit WHERE course_code = $cc AND module_no = $no AND status = 'published' "
        "ORDER BY position, created_at, id", {"cc": course_code, "no": module_no}) or []


async def load_test(course_code: str, module_no: int) -> dict[str, Any] | None:
    rows = await (await get_db()).query(
        "SELECT * FROM type::record('module_test', $key)", {"key": paper_key(course_code, module_no)})
    return rows[0] if rows else None


async def course_tests(course_code: str) -> dict[int, dict[str, Any]]:
    return (await tests_in_courses([course_code]))[course_code]


async def tests_in_courses(course_codes: list[str]) -> dict[str, dict[int, dict[str, Any]]]:
    rows = await (await get_db()).query("SELECT * FROM module_test WHERE course_code IN $ccs", {"ccs": course_codes}) or []
    return {code: {r["module_no"]: r for r in rows if r["course_code"] == code} for code in course_codes}


async def queue_test(course_code: str, module_no: int, owner_email: str) -> None:
    """Make the test, or make it again: the old questions go once the new ones are there. It has to be
    published anew. Raises ContentError when that isn't possible."""
    if not await tested_units(course_code, module_no):
        raise ContentError("Publish the units of this module first. The test is made from them.")
    run = uuid.uuid4().hex
    try:
        await run_transaction(
            await get_db(),
            """BEGIN TRANSACTION;
            LET $id = type::record('module_test', $key);
            IF (SELECT VALUE locked_at FROM ONLY $id) != NONE { THROW 'test_locked'; };
            UPSERT $id SET course_code = $cc, module_no = $no, status = 'making', run = $run, error = NONE,
                published_at = NONE;
            COMMIT TRANSACTION;""",
            {"key": paper_key(course_code, module_no), "cc": course_code, "no": module_no, "run": run})
    except TransactionError as e:
        if "test_locked" not in str(e):
            raise
        raise ContentError(LOCKED) from None
    try:
        await _enqueue(course_code=course_code, module_no=module_no, run=run, owner_email=owner_email)
    except Exception:
        logger.exception("Could not queue the test of module %s of %s", module_no, course_code)
        await fail_test(course_code, module_no, run, "It couldn't be queued. Try again in a minute.")


async def fail_test(course_code: str, module_no: int, run: str, message: str) -> None:
    await (await get_db()).query(
        "UPDATE type::record('module_test', $key) SET status = 'failed', error = $error WHERE run = $run",
        {"key": paper_key(course_code, module_no), "run": run, "error": message})


async def make_test(course_code: str, module_no: int, run: str) -> int:
    """What the background task does. Returns how many questions there are, 0 when it is no longer wanted."""
    test = await load_test(course_code, module_no)
    if not test or test["run"] != run or test["status"] == "ready":
        return 0
    units = await tested_units(course_code, module_no)
    if not units:
        raise ContentError("This module has no published units any more")
    questions = await _write(course_code, units)
    stored = await (await get_db()).query(
        "UPDATE type::record('module_test', $key) SET status = 'ready', error = NONE, basis = $basis, "
        "questions = $questions, rev += 1 WHERE run = $run AND locked_at = NONE RETURN AFTER",
        {"key": paper_key(course_code, module_no), "run": run, "basis": _basis(units), "questions": questions})
    return len(questions) if stored else 0


def _basis(units: list[dict[str, Any]]) -> str:
    return hashlib.sha256("|".join(sorted(basis_of(u) for u in units)).encode()).hexdigest()


# ── What faculty see and change ──────────────────────────────────────────────

LOCKED = ("A student has started this test, so its questions and marks stay as they are. You can still correct the "
          "key of a multiple-choice question or cancel a question. Both count for everyone.")
CHANGED = "Someone else changed this test in the meantime. Reload the page to see it."


def shown_question(q: dict[str, Any], units: list[dict[str, Any]]) -> dict[str, Any]:
    unit = next((u["title"] for u in units if q["topic"] in u["topics"]), None)
    return {**{k: q[k] for k in ("id", "type", "marks", "question", "answer", "topic", "source")},
            "options": q.get("options"), "correct_index": q.get("correct_index"), "points": q.get("points"),
            "unit": unit, "difficulty": difficulty(q["bloom_level"]), "edited": bool(q.get("edited")),
            "cancelled": bool(q.get("cancelled"))}


def summary(test: dict[str, Any] | None, units: list[dict[str, Any]]) -> dict[str, Any]:
    """`missing`: units nothing is asked about. `outdated`: the units changed, but all are still covered."""
    if test is None:
        return {"status": "none", "error": None, "published": False, "locked": False, "missing": [], "outdated": False,
                "questions": 0, "marks": 0}
    ready = test["status"] == "ready"
    missing = uncovered(units, test["questions"]) if ready else []
    return {"status": test["status"], "error": test.get("error"), "published": bool(test.get("published_at")),
            "locked": bool(test.get("locked_at")), "missing": missing,
            "outdated": ready and not missing and test.get("basis") != _basis(units),
            "questions": len(live(test["questions"])), "marks": total_marks(test["questions"])}


async def module_title(course_code: str, module_no: int) -> str:
    """Like the roadmap names it: a module may have left the syllabus since."""
    return next((m["title"] for m in await course_modules(course_code) if m["module_no"] == module_no),
                "Topics" if module_no == NO_MODULE else f"Module {module_no}")


async def faculty_test(course_code: str, module_no: int) -> dict[str, Any]:
    test, units = await load_test(course_code, module_no), await tested_units(course_code, module_no)
    return {**summary(test, units), "module_no": module_no, "title": await module_title(course_code, module_no), "units": len(units),
            "items": [shown_question(q, units) for q in (test or {}).get("questions") or []]}


def _at(test: dict[str, Any] | None, question_id: str) -> int:
    for i, q in enumerate((test or {}).get("questions") or []):
        if q["id"] == question_id:
            return i
    raise LookupError(question_id)


async def _editable(course_code: str, module_no: int) -> dict[str, Any]:
    test = await load_test(course_code, module_no)
    if test is None:
        raise LookupError(module_no)
    if test.get("locked_at"):
        raise ContentError(LOCKED)
    if test["status"] == "making":
        raise ContentError("The test is being made. Wait until it is there.")
    return test


async def _store(test: dict[str, Any], changes: dict[str, Any]) -> None:
    """Only on the version that was looked at, and never once a student has started."""
    if not await (await get_db()).query(
            "UPDATE $id MERGE $changes WHERE rev = $rev AND locked_at = NONE RETURN AFTER",
            {"id": test["id"], "rev": test["rev"], "changes": {**changes, "rev": test["rev"] + 1}}):
        raise ContentError(CHANGED)


async def edit_question(course_code: str, module_no: int, question_id: str, values: dict[str, Any]) -> None:
    """Raises LookupError for an unknown question and ContentError for values that make no question."""
    test = await _editable(course_code, module_no)
    i = _at(test, question_id)
    old = test["questions"][i]
    new = {**old, "question": str(values.get("question") or "").strip(), "answer": str(values.get("answer") or "").strip(),
           "edited": True}
    if not new["question"]:
        raise ContentError("The question is empty")
    if old["type"] == "mcq":
        options = [str(o).strip() for o in values.get("options") or []]
        index = values.get("correct_index")
        if index is None or not 0 <= index < len(options):
            raise ContentError("Mark one option as correct")
        checked = {"options": options, "answer": options[index]}
        try:
            check_answer(checked, "mcq")
        except PaperMismatchError:
            raise ContentError("A multiple-choice question needs four different options") from None
        new |= {"options": options, "correct_index": index}
    else:
        points = [{"text": str(p["text"]).strip(), "marks": p["marks"]} for p in values.get("points") or []]
        if not new["answer"] or not points or not all(p["text"] for p in points):
            raise ContentError("A written question needs a model answer and at least one marking point")
        new |= {"points": points, "marks": sum(p["marks"] for p in points)}
    await _store(test, {"questions": [new if n == i else q for n, q in enumerate(test["questions"])]})


async def delete_question(course_code: str, module_no: int, question_id: str) -> None:
    test = await _editable(course_code, module_no)
    left = [q for q in test["questions"] if q is not test["questions"][_at(test, question_id)]]
    if why := problem(await tested_units(course_code, module_no), left):
        raise ContentError(f"This question can’t go. {why}")
    await _store(test, {"questions": left})


async def remake_question(course_code: str, module_no: int, question_id: str) -> None:
    """Another question in place of this one: the same kind and marks, on the same unit."""
    test = await _editable(course_code, module_no)
    i = _at(test, question_id)
    old = test["questions"][i]
    unit = next((u for u in await tested_units(course_code, module_no) if old["topic"] in u["topics"]), None)
    if unit is None:
        raise ContentError("The unit this question was about is gone. Delete the question instead.")
    passages = await unit_passages(course_code, unit)
    avoid = [q["question"] for q in test["questions"]]
    got = await _ask(course_code, unit, old["type"], 1, _spread(passages, uuid.uuid4().int % 100 / 100), avoid) if passages else []
    if not got:
        raise ContentError("Nothing new came out of the notes. Try again, or edit it yourself.")
    await _store(test, {"questions": [got[0] if n == i else q for n, q in enumerate(test["questions"])]})


async def publish_test(course_code: str, module_no: int, published: bool) -> None:
    test = await _editable(course_code, module_no)
    if published:
        if test["status"] != "ready":
            raise ContentError("There is no finished test to publish")
        if why := problem(await tested_units(course_code, module_no), test["questions"]):
            raise ContentError(why)
    db = await get_db()
    if not await db.query(
            f"UPDATE $id SET published_at = {'time::now()' if published else 'NONE'}, rev += 1 "
            "WHERE rev = $rev AND locked_at = NONE RETURN AFTER", {"id": test["id"], "rev": test["rev"]}):
        raise ContentError(CHANGED)


# ── Corrections, once students have started ──────────────────────────────────

async def _correct(course_code: str, module_no: int, question_id: str, change) -> None:
    test = await load_test(course_code, module_no)
    i = _at(test, question_id)
    if not test.get("locked_at"):
        raise ContentError("Nobody has started this test yet, so you can simply edit the question")
    if test["questions"][i].get("cancelled"):
        raise ContentError("This question is cancelled")
    questions = [change(q) if n == i else q for n, q in enumerate(test["questions"])]
    if not live(questions):
        raise ContentError("This is the last question that counts")
    try:
        # The marks of everyone who has handed in may change with it: `marking` brings the mastery model in line.
        await run_transaction(
            await get_db(),
            """BEGIN TRANSACTION;
            LET $done = (UPDATE $id SET questions = $questions, rev += 1 WHERE rev = $rev RETURN id);
            IF array::len($done) = 0 { THROW 'paper_changed' };
            UPDATE test_script SET to_learn = (to_learn ?? 0) + 1 WHERE test_id = <string> $id AND submitted_at != NONE;
            COMMIT TRANSACTION;""",
            {"id": test["id"], "rev": test["rev"], "questions": questions})
    except TransactionError as e:
        if "paper_changed" not in str(e):
            raise
        raise ContentError(CHANGED) from None
    try:
        await _enqueue_follow_up()
    except Exception:
        logger.exception("Could not queue the marks of %s; the sweep will find them", test["id"])


async def correct_key(course_code: str, module_no: int, question_id: str, correct_index: int) -> None:
    def change(q: dict[str, Any]) -> dict[str, Any]:
        if q["type"] != "mcq" or not 0 <= correct_index < len(q["options"]):
            raise ContentError("Only a multiple-choice question has a key, and it has to be one of its options")
        # The explanation was about the other option.
        return {**q, "correct_index": correct_index, "answer": "", "edited": True}
    await _correct(course_code, module_no, question_id, change)


async def cancel_question(course_code: str, module_no: int, question_id: str) -> None:
    await _correct(course_code, module_no, question_id, lambda q: {**q, "cancelled": True})
