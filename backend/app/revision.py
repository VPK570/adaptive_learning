"""What a student should go over again in a module (#219): everything they got wrong or were slow on.

**One source.** The list is worked out each time from what the student has saved: flashcard rounds (`unit_cards`),
quizzes, the test script with its marks, and the answers given while revising. There is no list to keep in step,
so a recheck, a corrected key, an edited card or a removed question shows by itself.

**One entry per question.** Answers are put together by their shared item (`item_id`) and by the shared text, so a
card that came back in another unit, or a question met in the skip quiz and again in the quiz, is there once.

An answer is a miss when it was wrong, partly right, or slow; slow is only what `pace.labels` says. An entry is
*corrected* when the last answer to it is no miss. An answer that isn't marked yet is no miss, and an answer to a
question that faculty have cancelled, removed or replaced counts for nothing.

**The lock.** A module opens once its test is handed in, which takes all its units. That is remembered by the
script itself, so units that faculty add later don't lock it again. Every route goes through ``open_module``.
"""
from collections import defaultdict
from datetime import datetime
from typing import Any, NamedTuple

from app.db import get_db
from app.item_updates import current_items
from app.marking import question_result
from app.module_test import module_title
from app.pace import answer_log, answer_times, labels
from app.practice_items import shared_text
from app.report_card import script_marks
from app.rewards import item_key
from app.roadmap import StepLockedError, module_progress
from app.script import load_script, module_tests, student_tests
from app.test_learning import log_key

SAID_CHARS = 300


class Answer(NamedTuple):
    at: datetime
    # flashcards, quiz, test or revision
    where: str
    # right, partly, wrong or unmarked
    result: str
    slow: bool = False
    ms: int | None = None
    # What the student answered, when it was wrong.
    said: str | None = None
    marks: tuple[int, int] | None = None

    @property
    def miss(self) -> bool:
        return self.result in ("wrong", "partly") or self.slow


# Of two items with the same words, the one that can be graded is practised.
_RANK = {"card": 0, "written": 1, "mcq": 2}


# ── The lock ─────────────────────────────────────────────────────────────────

def lock_reason(test: dict[str, Any]) -> str | None:
    """Why the module is still locked, for the student. `test`: its state on the roadmap (`script._shown`)."""
    if test["submitted_at"]:
        return None
    left = [f"“{u['title']}”" for u in test["units_left"]]
    if left:
        names = left[0] if len(left) == 1 else f"{', '.join(left[:-1])} and {left[-1]}"
        return f"Finish {names}, then take the module test." if len(left) < 4 else f"Finish {len(left)} more units, then take the module test."
    if test["state"] == "making":
        return "You’ve finished the units. Revision opens after the module test, which your faculty hasn’t published yet."
    return "Hand in the module test to open this." if test["state"] == "in_progress" else "Take the module test to open this."


async def open_module(course_code: str, module_no: int, user_email: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """(test, script) of a module the student may revise. Raises StepLockedError with what is left to do, and
    LookupError when the student has no such module."""
    test, script = await load_script(course_code, module_no, user_email)
    if script and script.get("submitted_at"):
        return test, script
    state = (await module_tests(course_code, user_email)).get(module_no)
    if state is None:
        raise LookupError(module_no)
    raise StepLockedError(lock_reason(state))


# ── Collecting the answers ───────────────────────────────────────────────────

class _Entries:
    """The answers of one module put together by question."""

    def __init__(self) -> None:
        self.by_ref: dict[str, dict[str, Any]] = {}

    def of(self, refs: list[str], item: dict[str, Any]) -> dict[str, Any]:
        """The entry of a question. `item`: what to practise, with its `kind`."""
        found: list[dict[str, Any]] = []
        for ref in refs:
            entry = self.by_ref.get(ref)
            if entry is not None and all(entry is not f for f in found):
                found.append(entry)
        entry = found[0] if found else {"refs": [], "item": item, "answers": []}
        for other in found[1:]:  # the same question from two sides
            entry["answers"] += other["answers"]
            entry["refs"] += other["refs"]
            if _RANK[other["item"]["kind"]] > _RANK[entry["item"]["kind"]]:
                entry["item"] = other["item"]
        if _RANK[item["kind"]] > _RANK[entry["item"]["kind"]]:
            entry["item"] = item
        entry["refs"] += [r for r in refs if r not in entry["refs"]]
        for ref in entry["refs"]:
            self.by_ref[ref] = entry
        return entry

    def all(self) -> list[dict[str, Any]]:
        return list({id(e): e for e in self.by_ref.values()}.values())


def _refs(item_id: str | None, made: int, text: str) -> list[str]:
    """What an answer's question is recognised by. An item that was replaced by another question is a new one."""
    return [*([f"{item_id}@{made}"] if item_id else []), f"text:{item_key(text)}"]


def _said(options: list[str], choice: int) -> str | None:
    return options[choice][:SAID_CHARS] if 0 <= choice < len(options) else None


def _quiz_result(q: dict[str, Any], item: dict[str, Any] | None) -> str:
    """How the answer counts now. When faculty corrected the key since, the option the student chose is
    compared with the correct one of today."""
    options, choice = q.get("options") or [], q["user_answer_index"]
    if item and item["rev"] != q.get("rev") and 0 <= choice < len(options) and options[choice] in (item.get("options") or []):
        return "right" if item["options"][item["correct_index"]] == options[choice] else "wrong"
    return "right" if q.get("is_correct") else "wrong"


def _content(kind: str, source: dict[str, Any]) -> dict[str, Any]:
    """A card or question of a unit as something to practise, in the words everybody gets."""
    fields = ("answer",) if kind == "card" else ("options", "correct_index", "explanation")
    return {"kind": kind, "question": shared_text(source), "topic": source["topic"], "bloom_level": source["bloom_level"],
            "source": source.get("source"), **{k: source.get(k) for k in fields}}


class _Units:
    """Which module a unit's answers belong to. The unit of an old quiz may have been merged into another
    since: then the topic says it."""

    def __init__(self, units: list[dict[str, Any]]) -> None:
        self.modules = {str(u["id"]): u["module_no"] for u in units}
        self.topics = {t.casefold(): u["module_no"] for u in units for t in u["topics"]}

    def module(self, unit_id: str | None, topic: str) -> int | None:
        return self.modules.get(unit_id or "", self.topics.get(topic.casefold()))


async def _saved(user_email: str, course_code: str) -> dict[str, list[dict[str, Any]]]:
    db, params = await get_db(), {"uid": user_email, "cc": course_code}
    where = "WHERE user_id = $uid AND course_code = $cc ORDER BY created_at, id"
    return {table: await db.query(f"SELECT * FROM {table} {where}", params) or []
            for table in ("unit_cards", "quiz", "revision_answer")}


async def course_entries(user_email: str, course_code: str, units: list[dict[str, Any]],
                         scripts: dict[int, tuple[dict[str, Any], dict[str, Any]]]) -> dict[int, list[dict[str, Any]]]:
    """Per module in `scripts` (its test and the student's script) the questions to revise, most urgent first.
    Each has `key`, `refs`, `item`, `answers` in order, `corrected` and `misses`: how often it went wrong."""
    log = await answer_log(user_email, course_code)
    pace = labels(await answer_times(user_email, course_code, log))
    logged: dict[tuple[str, Any], str] = {}
    for row in log:
        evidence = row.get("evidence") or {}
        if evidence.get("session_id"):
            # By its place in the round, since faculty may have changed the words of the card.
            logged[evidence["session_id"], evidence.get("card_index")] = row["key"]
        elif evidence.get("quiz_id"):
            logged[evidence["quiz_id"], row.get("item_id")] = row["key"]

    def slow(*where: Any) -> bool:
        return pace.get(logged.get(where, "")) == "slow"

    saved, home = await _saved(user_email, course_code), _Units(units)
    copies = [*(c for run in saved["unit_cards"] for c in run["cards"]), *(q for quiz in saved["quiz"] for q in quiz["questions"] or [])]
    shared = await current_items(copies)
    modules: dict[int, _Entries] = {no: _Entries() for no in scripts}

    def add(copy: dict[str, Any], kind: str, unit_id: str | None, answer: Answer) -> None:
        item = shared.get(copy.get("item_id") or "")
        made = copy.get("made") or 0
        if item and (item.get("removed_at") or (item.get("made") or 0) != made):
            return
        unit_id = copy.get("unit_id") or unit_id or (item or {}).get("unit_id")
        no = home.module(unit_id, copy["topic"])
        if no in modules:
            now = item or copy
            modules[no].of(_refs(copy.get("item_id"), made, shared_text(now)), _content(kind, now))["answers"].append(answer)

    for run in saved["unit_cards"]:
        for number, lap in enumerate(run["laps"]):
            for index, rating in zip(lap["cards"], lap["ratings"]):
                card = run["cards"][index]
                if not card.get("gone"):
                    add(card, "card", run["unit_id"], Answer(
                        rating["at"], "flashcards", "right" if rating["known"] else "wrong",
                        slow(f"{run['id']}|{number}", index), rating.get("latency_ms")))
    for quiz in saved["quiz"]:
        for q in quiz["questions"] or []:
            # Free practice belongs to no unit, and a question left open in a quiz was not answered wrong.
            if q.get("item_id") and q.get("user_answer_index", -1) >= 0:
                result = _quiz_result(q, shared.get(q["item_id"]))
                add(q, "mcq", quiz.get("unit_id"), Answer(
                    quiz["created_at"], "quiz", result, slow(str(quiz["id"]), item_key(shared_text(q))), q.get("latency_ms"),
                    _said(q["options"], q["user_answer_index"]) if result == "wrong" else None))
    for no, (test, script) in scripts.items():
        marks = await script_marks(script)
        for q in test["questions"]:
            answer = script["answers"].get(q["id"]) or {}
            result, got = question_result(q, answer, marks.get(q["id"]))
            if result == "cancelled":
                continue
            kind = "mcq" if q["type"] == "mcq" else "written"
            item = {"kind": kind, **{k: q.get(k) for k in ("question", "topic", "bloom_level", "source", "answer", "options", "correct_index", "points", "marks")},
                    "explanation": q["answer"]}
            ms = sum((answer.get("spent") or {}).values())
            said = (_said(q["options"], -1 if answer.get("choice") is None else answer["choice"]) if kind == "mcq"
                    else (answer.get("text") or "").strip()[:SAID_CHARS] or None)
            modules[no].of(_refs(f"{test['id']}:{q['id']}", 0, q["question"]), item)["answers"].append(Answer(
                script["submitted_at"], "test", result, pace.get(log_key(str(script["id"]), q["id"])) == "slow", ms or None,
                said if result in ("partly", "wrong") else None, (got, q["marks"]) if got is not None else None))

    for row in saved["revision_answer"]:
        entries = modules.get(row["module_no"])
        entry = next((entries.by_ref[r] for r in row["refs"] if r in entries.by_ref), None) if entries else None
        if entry:
            entry["answers"].append(Answer(row["created_at"], "revision", row["result"], pace.get(row["log_key"]) == "slow", row.get("ms")))
            # It was slow when it was practised. Averages move, but what was corrected stays on the page.
            entry["was_slow"] = entry.get("was_slow") or row["why"] == "slow"
    return {no: _listed(entries.all()) for no, entries in modules.items()}


def _listed(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The entries with something to go over, still open ones first, wrong before slow, the latest on top."""
    out = []
    for e in entries:
        answers = sorted(e["answers"], key=lambda a: a.at)
        misses = [a for a in answers if a.miss]
        if not misses and not e.get("was_slow"):
            continue
        marked = [a for a in answers if a.result != "unmarked"]
        out.append({**e, "key": item_key(e["item"]["question"]), "answers": answers, "corrected": bool(marked) and not marked[-1].miss,
                    "misses": sum(a.result in ("wrong", "partly") for a in misses)})
    out.sort(key=lambda e: e["answers"][-1].at, reverse=True)
    out.sort(key=lambda e: (e["corrected"], e["misses"] == 0))
    return out


async def module_entries(course_code: str, module_no: int, user_email: str) -> list[dict[str, Any]]:
    """What to revise in a module. Raises like ``open_module``."""
    paper = await open_module(course_code, module_no, user_email)
    units = [u for m in (await module_progress([course_code], user_email))[course_code] for u in m["units"]]
    return (await course_entries(user_email, course_code, units, {module_no: paper}))[module_no]


# ── What the pages show ──────────────────────────────────────────────────────

def why(entry: dict[str, Any]) -> str:
    """wrong, partly or slow: the worst that happened."""
    results = {a.result for a in entry["answers"]}
    return "wrong" if "wrong" in results else "partly" if "partly" in results else "slow"


def _shown(entry: dict[str, Any]) -> dict[str, Any]:
    """An entry for the list. The correct answer is only there once the student has corrected it."""
    item, answers = entry["item"], entry["answers"]
    missed = [a for a in answers if a.result in ("wrong", "partly")]
    slow = [a for a in answers if a.slow]
    marks = next((a.marks for a in reversed(missed) if a.marks and item["kind"] == "written"), None)
    wheres = [a.where for a in missed]
    return {
        "key": entry["key"], "kind": item["kind"], "question": item["question"], "topic": item["topic"], "source": item.get("source"),
        "why": why(entry), "corrected": entry["corrected"],
        "missed": [{"where": w, "times": wheres.count(w)} for w in ("flashcards", "quiz", "test", "revision") if w in wheres],
        "said": next((a.said for a in reversed(missed) if a.said), None),
        "marks": {"got": marks[0], "of": marks[1]} if marks else None,
        "slow_ms": max((a.ms or 0 for a in slow), default=0) or None,
        "answer": _solution(item) if entry["corrected"] else None,
    }


def _solution(item: dict[str, Any]) -> str:
    return item["options"][item["correct_index"]] if item["kind"] == "mcq" else item["answer"]


async def module_revision(course_code: str, module_no: int, user_email: str) -> dict[str, Any]:
    entries = await module_entries(course_code, module_no, user_email)
    test = (await module_tests(course_code, user_email))[module_no]
    return {"module_no": module_no, "title": await module_title(course_code, module_no),
            "unmarked": test["unmarked"], "items": [_shown(e) for e in entries]}


async def revision_overview(courses: list[dict[str, Any]], user_email: str) -> list[dict[str, Any]]:
    """Every subject with its modules: how much there is to correct, or what is left to do before it opens."""
    codes = [c["course_code"] for c in courses]
    progress = await module_progress(codes, user_email)
    units = {code: [u for m in progress[code] for u in m["units"]] for code in codes}
    tests = await student_tests(units, user_email)
    out = []
    for course in courses:
        code = course["course_code"]
        opened = {no: await load_script(code, no, user_email) for no, t in tests[code].items() if t["submitted_at"]}
        entries = await course_entries(user_email, code, units[code], opened) if opened else defaultdict(list)
        names = {m["module_no"]: m["title"] for m in progress[code]}
        out.append({"course_code": code, "course_name": course["course_name"], "icon": course.get("icon"), "modules": [
            {"module_no": no, "title": names.get(no) or f"Module {no}", "locked": lock_reason(t),
             "unit_left": t["units_left"][0]["id"] if t["units_left"] else None, "test": t["state"],
             "to_correct": sum(not e["corrected"] for e in entries[no]) if no in opened else 0,
             "corrected": sum(e["corrected"] for e in entries[no]) if no in opened else 0}
            for no, t in _in_order(tests[code], list(names))]})
    return out


def _in_order(tests: dict[int, dict[str, Any]], order: list[int]) -> list[tuple[int, dict[str, Any]]]:
    return sorted(tests.items(), key=lambda t: order.index(t[0]) if t[0] in order else len(order) + t[0])
