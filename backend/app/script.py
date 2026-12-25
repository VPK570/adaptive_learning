"""A student's script: their answers to a module test (#213).

The test opens once every unit of the module is done or skipped, and is taken once. There is no time limit.

**Saving.** Answers are saved one by one while the student writes. A save says which version of the answer it
started from (`base_rev`) and which browser tab it comes from (`writer`, with `seq` counting that tab's saves).
It is taken when it builds on what is stored, or when the same tab simply goes on, whose reply may have got
lost. Anything else is an older text from another tab or an earlier visit: it is not stored but handed back as
a conflict, and the student picks one. So nothing newer is ever overwritten, and nothing is dropped silently.

**Handing in** takes the answers that weren't saved yet along, in the same write. Every write is made on the
version that was read, so of two at once one starts over, sees that the script is in, and says just that.
"""
import hashlib
from collections import Counter, defaultdict
from typing import Any

from app.courses import TransactionError, run_transaction
from app.db import get_db
from app.marking import new_marks, queue_marking, score
from app.module_test import is_open, live, load_test, module_title, tests_in_courses, total_marks
from app.rewards import award_step
from app.roadmap import STEPS, StepLockedError, published_units, units_with_states

# Tabs whose time is kept apart. With more, two of the others are added up.
MAX_WRITERS = 20
_ATTEMPTS = 6

CONTENT = ("text", "choice", "flagged")


class ScriptClosedError(ValueError):
    """The script has been handed in."""


def script_key(user_email: str, test_id: str) -> str:
    return hashlib.sha256(f"{user_email}|{test_id}".encode()).hexdigest()


# ── Merging answers (pure) ───────────────────────────────────────────────────

def _spent(before: dict[str, int], writer: str, ms: int) -> dict[str, int]:
    """Each tab reports its total so far, so a report that arrives twice counts once."""
    out = {**before, writer: max(ms, before.get(writer, 0))}
    while len(out) > MAX_WRITERS:
        first, second = [w for w in out if w != writer][:2]
        out[second] += out.pop(first)
    return out


def merge_answer(stored: dict[str, Any] | None, edit: dict[str, Any], kind: str) -> tuple[dict[str, Any], bool]:
    """What to store after `edit`, and whether the edit is in conflict with a newer answer."""
    stored = stored or {"text": "", "choice": None, "flagged": False, "rev": 0, "writer": "", "seq": 0, "spent": {}}
    out = {**stored, "spent": _spent(stored["spent"], edit["writer"], edit["ms"])}
    new = {"text": "" if kind == "mcq" else edit["text"].replace("\x00", ""),
           "choice": edit["choice"] if kind == "mcq" else None, "flagged": edit["flagged"]}
    if all(new[k] == stored.get(k) for k in CONTENT):  # the database leaves out a choice of None
        return out, False
    same_tab = edit["writer"] == stored["writer"]
    if same_tab and edit["seq"] <= stored["seq"]:
        return out, False  # an old save that took its time: this tab has saved something newer since
    if not same_tab and edit["base_rev"] != stored["rev"]:
        return out, True
    return {**out, **new, "rev": stored["rev"] + 1, "writer": edit["writer"], "seq": edit["seq"]}, False


def merge(answers: dict[str, Any], edits: list[dict[str, Any]], questions: list[dict[str, Any]]) -> tuple[dict[str, Any], set[str]]:
    """All answers after `edits`, and the questions with a conflict. Edits of questions that don't exist
    (any more) are left out."""
    kinds = {q["id"]: q["type"] for q in questions}
    out, conflicts = dict(answers), set()
    for edit in edits:
        qid = edit["question_id"]
        if qid in kinds:
            out[qid], conflict = merge_answer(out.get(qid), edit, kinds[qid])
            if conflict:
                conflicts.add(qid)
    return out, conflicts


# ── Where the student is ─────────────────────────────────────────────────────

def _left(units: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The units that still have to be done. A skipped step counts."""
    return [{"id": str(u["id"]), "title": u["title"]} for u in units
            if any(u["steps"][step] not in ("done", "skipped") for step in STEPS)]


def _state(script: dict[str, Any] | None, test: dict[str, Any] | None, units: list[dict[str, Any]], unmarked: list[str]) -> str:
    """locked, making (there is nothing to take yet), open, in_progress, marking or ready (the report card).
    `unmarked`: the status of the answers that have no marks yet. When all of them have failed at least once,
    the report card doesn't wait for them any longer; it says which marks are missing."""
    if script:
        if script["status"] == "open":
            return "in_progress"
        return "marking" if "waiting" in unmarked else "ready"
    if _left(units):
        return "locked"
    return "open" if is_open(test, units) else "making"


async def module_tests(course_code: str, user_email: str) -> dict[int, dict[str, Any]]:
    """The student's test per module, for the roadmap. Modules without published units have none."""
    units = await units_with_states(course_code, user_email)
    return (await student_tests({course_code: units}, user_email))[course_code]


async def student_tests(units: dict[str, list[dict[str, Any]]], user_email: str) -> dict[str, dict[int, dict[str, Any]]]:
    """``module_tests`` for several courses at once. `units`: course code -> its ``units_with_states``."""
    db, params = await get_db(), {"ccs": list(units), "uid": user_email}
    tests = await tests_in_courses(list(units))
    scripts = {s["test_id"]: s for s in await db.query(
        "SELECT * FROM test_script WHERE course_code IN $ccs AND user_id = $uid", params) or []}
    marks: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for m in await db.query("SELECT script_id, question_id, status, marks FROM test_mark "
                            "WHERE course_code IN $ccs AND user_id = $uid", params) or []:
        marks[m["script_id"]][m["question_id"]] = m
    out: dict[str, dict[int, dict[str, Any]]] = {code: {} for code in units}
    for code, all_units in units.items():
        for no in sorted({u["module_no"] for u in all_units} | {s["module_no"] for s in scripts.values() if s["course_code"] == code}):
            mine, test = [u for u in all_units if u["module_no"] == no], tests[code].get(no)
            script = scripts.get(str(test["id"])) if test else None
            out[code][no] = _shown(script, test, mine, marks[str(script["id"])] if script else {})
    return out


def _shown(script: dict[str, Any] | None, test: dict[str, Any] | None, units: list[dict[str, Any]],
           marks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    questions = live(test["questions"]) if test and (script or is_open(test, units)) else []
    counting = {q["id"] for q in questions}
    unmarked = [m["status"] for q, m in marks.items() if q in counting and m["status"] != "marked"]
    state = _state(script, test, units, unmarked)
    return {"state": state, "unmarked": len(unmarked), "score": score(test, script, marks) if state == "ready" else None,
            "units_left": [] if script else _left(units),
            "questions": len(questions), "marks": total_marks(questions),
            "submitted_at": (script or {}).get("submitted_at")}


async def load_script(course_code: str, module_no: int, user_email: str) -> tuple[dict | None, dict | None]:
    """(test, script)"""
    test = await load_test(course_code, module_no)
    if test is None:
        return None, None
    rows = await (await get_db()).query("SELECT * FROM type::record('test_script', $key)",
                                        {"key": script_key(user_email, str(test["id"]))})
    return test, rows[0] if rows else None


def _shown_answer(answer: dict[str, Any]) -> dict[str, Any]:
    return {k: answer.get(k) for k in (*CONTENT, "rev")}


async def open_test(course_code: str, module_no: int, user_email: str) -> dict[str, Any]:
    """What the test page shows. The questions are there only while the student is taking it, and without
    anything that gives an answer away: no key, model answer, marking points, topic or source."""
    test, script = await load_script(course_code, module_no, user_email)
    units = [u for u in await units_with_states(course_code, user_email) if u["module_no"] == module_no]
    if not units and script is None:
        raise LookupError(module_no)
    marks = {m["question_id"]: m for m in await (await get_db()).query(
        "SELECT question_id, status, marks FROM test_mark WHERE script_id = $id", {"id": str(script["id"])}) or []} if script else {}
    out = {**_shown(script, test, units, marks), "module_no": module_no, "title": await module_title(course_code, module_no)}
    if out["state"] in ("open", "in_progress"):
        out["kinds"] = Counter(q["type"] for q in live(test["questions"]))
    if out["state"] == "in_progress":
        out["script_id"] = str(script["id"])
        out["items"] = [{"id": q["id"], "type": q["type"], "marks": q["marks"], "question": q["question"],
                         "options": q.get("options")} for q in live(test["questions"])]
        out["answers"] = {q["id"]: _shown_answer(script["answers"][q["id"]]) for q in out["items"] if q["id"] in script["answers"]}
    return out


# ── Taking it ────────────────────────────────────────────────────────────────

async def start_test(course_code: str, module_no: int, user_email: str) -> dict[str, Any]:
    """Begin, or go on with what was begun. The first student to start locks the paper, in the transaction
    that checks that it is still the one that was looked at. Raises StepLockedError."""
    for _ in range(_ATTEMPTS):
        test, script = await load_script(course_code, module_no, user_email)
        if script:
            break
        units = [u for u in await published_units(course_code) if u["module_no"] == module_no]
        states = [u for u in await units_with_states(course_code, user_email) if u["module_no"] == module_no]
        if _left(states) or not states:
            raise StepLockedError("Finish every unit of this module first")
        if not is_open(test, units):
            raise StepLockedError("This test isn’t ready yet")
        try:
            await run_transaction(
                await get_db(),
                """BEGIN TRANSACTION;
                LET $now = (SELECT rev, status, published_at, locked_at FROM ONLY $test);
                IF $now.rev != $rev OR $now.status != 'ready' OR $now.published_at = NONE { THROW 'paper_changed' };
                IF $now.locked_at = NONE { UPDATE $test SET locked_at = time::now() };
                LET $id = type::record('test_script', $key);
                IF (SELECT VALUE id FROM ONLY $id) = NONE {
                    CREATE $id SET user_id = $uid, course_code = $cc, module_no = $no, test_id = <string> $test;
                };
                COMMIT TRANSACTION;""",
                {"test": test["id"], "rev": test["rev"], "key": script_key(user_email, str(test["id"])),
                 "uid": user_email, "cc": course_code, "no": module_no})
            break
        except TransactionError as e:
            # Faculty changed the paper, or this student pressed start in two tabs: look again.
            if "paper_changed" not in str(e) and "already exists" not in str(e):
                raise
    return await open_test(course_code, module_no, user_email)


async def _write(course_code: str, module_no: int, user_email: str, edits: list[dict[str, Any]],
                 hand_in: bool) -> tuple[dict[str, Any], set[str], dict[str, Any] | None]:
    """(script as stored, conflicts, what handing it in earned)"""
    reward = None
    for _ in range(_ATTEMPTS):
        test, script = await load_script(course_code, module_no, user_email)
        if script is None:
            raise StepLockedError("Start the test first")
        if script.get("submitted_at"):
            if hand_in:
                return script, set(), None
            raise ScriptClosedError("You have already handed in this test")
        answers, conflicts = merge(script["answers"], edits, live(test["questions"]))
        closing = hand_in and not conflicts
        if closing:
            # Before it is stored as finished: see `award_step`.
            reward = await award_step(user_email, course_code, "module_test", str(test["id"])) or reward
        marks = new_marks(script, test["questions"], answers) if closing else []
        # Nothing for the model to mark: the report card is ready at once.
        status = ("open" if not closing else "marking" if any(m["status"] == "waiting" for m in marks) else "marked")
        try:
            await run_transaction(
                await get_db(),
                f"""BEGIN TRANSACTION;
                LET $done = (UPDATE $id SET answers = $answers, status = $status, rev += 1
                    {', submitted_at = time::now(), to_learn = 1' if closing else ''} WHERE rev = $rev AND submitted_at = NONE RETURN id);
                IF array::len($done) = 0 {{ THROW 'script_changed' }};
                INSERT INTO test_mark $marks;
                COMMIT TRANSACTION;""",
                {"id": script["id"], "rev": script["rev"], "answers": answers, "status": status, "marks": marks})
        except TransactionError as e:
            if "script_changed" not in str(e):
                raise
            continue
        if closing:
            await queue_marking(str(script["id"]))
        return {**script, "answers": answers, "status": status, "submitted_at": closing}, conflicts, reward
    raise RuntimeError("The answers kept changing while they were being saved")


def _saved(script: dict[str, Any], edits: list[dict[str, Any]], conflicts: set[str]) -> dict[str, Any]:
    """Per question that was sent: the version it has now, and the newer answer if there is a conflict."""
    return {qid: {"rev": script["answers"][qid]["rev"], **({"newer": _shown_answer(script["answers"][qid])} if qid in conflicts else {})}
            for qid in {e["question_id"] for e in edits} if qid in script["answers"]}


async def save_answers(course_code: str, module_no: int, user_email: str, edits: list[dict[str, Any]]) -> dict[str, Any]:
    """Raises StepLockedError before the test is started and ScriptClosedError after it is handed in."""
    script, conflicts, _ = await _write(course_code, module_no, user_email, edits, hand_in=False)
    return {"saved": _saved(script, edits, conflicts)}


async def submit_test(course_code: str, module_no: int, user_email: str, edits: list[dict[str, Any]]) -> dict[str, Any]:
    """Hand in, with answers that weren't saved yet. Handing in again changes nothing. With a conflict it
    isn't handed in: the student has to choose first."""
    script, conflicts, reward = await _write(course_code, module_no, user_email, edits, hand_in=True)
    return {"submitted": bool(script.get("submitted_at")),
            "saved": {} if script.get("submitted_at") else _saved(script, edits, conflicts), "step_reward": reward}

