"""Faculty read the scripts of a module test (#217) and change marks, asked to (#218) or not.

This is the only place where faculty see what a named student did; analytics stay anonymous. The router lets
in the course's own faculty and admins only, and a script is only found under its own course and module.

A student can ask once per written question. Faculty set the marks of each marking point, so the marks of the
question stay the sum of its points. Nothing is overwritten without a trace: `changes` keeps the marks before
each decision and who made it. The mastery model follows as described in `test_learning.py`, which corrects
the answer it has instead of counting another.
"""
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from app.courses import TransactionError, run_transaction
from app.db import get_db
from app.marking import is_blank, queue_marking, score
from app.module_test import live, load_test, total_marks
from app.report_card import script_report
from app.roadmap import StepLockedError
from app.script import load_script
from app.validation import strip_invisible


class RecheckError(ValueError):
    """A recheck or change of marks that isn't possible, with the reason."""


async def _names(emails: set[str]) -> dict[str, str]:
    rows = await (await get_db()).query("SELECT email, name FROM user WHERE email IN $emails", {"emails": list(emails)}) or []
    return {r["email"]: r["name"] for r in rows if r.get("name")}


async def list_scripts(course_code: str, module_no: int) -> dict[str, Any]:
    """Every student who has started, the ones with an open request first, then the latest."""
    test = await load_test(course_code, module_no)
    if test is None:
        return {"scripts": [], "rechecks": []}
    db = await get_db()
    scripts = await db.query("SELECT * FROM test_script WHERE test_id = $id", {"id": str(test["id"])}) or []
    marks: dict[str, dict[str, dict]] = {}
    for m in await db.query("SELECT * FROM test_mark WHERE test_id = $id", {"id": str(test["id"])}) or []:
        marks.setdefault(m["script_id"], {})[m["question_id"]] = m
    names = await _names({s["user_id"] for s in scripts})
    numbers = {q["id"]: n for n, q in enumerate(test["questions"], 1)}
    counting = {q["id"] for q in live(test["questions"])}
    rows, rechecks = [], []
    for s in scripts:
        mine = {q: m for q, m in marks.get(str(s["id"]), {}).items() if q in counting}
        handed_in = bool(s.get("submitted_at"))
        key, name = str(s["id"]).split(":", 1)[1], names.get(s["user_id"], s["user_id"])
        asked = [m for m in mine.values() if m.get("recheck") == "open"]
        rows.append({"script": key, "name": name, "email": s["user_id"], "started_at": s["started_at"],
                     "submitted_at": s.get("submitted_at"), "marks": score(test, s, mine) if handed_in else None,
                     "total": total_marks(test["questions"]), "unmarked": sum(m["status"] != "marked" for m in mine.values()),
                     "rechecks": len(asked)})
        rechecks += [{"script": key, "name": name, "number": numbers[m["question_id"]], "reason": m.get("recheck_reason"),
                      "asked_at": m["recheck_at"]} for m in asked]
    rows.sort(key=lambda r: str(r["submitted_at"] or r["started_at"]), reverse=True)
    rows.sort(key=lambda r: (r["rechecks"] == 0, r["submitted_at"] is None))
    return {"scripts": rows, "rechecks": sorted(rechecks, key=lambda r: str(r["asked_at"]))}


async def _find(course_code: str, module_no: int, key: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """(test, script). A script that isn't handed in is nobody's business yet: LookupError."""
    test = await load_test(course_code, module_no)
    rows = await (await get_db()).query(
        "SELECT * FROM type::record('test_script', $key) WHERE test_id = $test AND submitted_at != NONE",
        {"key": key, "test": str(test["id"])}) if test else None
    if not rows:
        raise LookupError(key)
    return test, rows[0]


async def read_script(course_code: str, module_no: int, key: str) -> dict[str, Any]:
    test, script = await _find(course_code, module_no, key)
    report = await script_report(test, script, faculty=True)
    names = await _names({script["user_id"], *(c["by"] for i in report["items"] for c in i["changes"])})
    for item in report["items"]:
        for change in item["changes"]:
            change["by"] = names.get(change["by"], change["by"])
    return {**report, "script": key, "name": names.get(script["user_id"], script["user_id"]), "email": script["user_id"]}


def _question(test: dict[str, Any], question_id: str) -> dict[str, Any]:
    question = next((q for q in live(test["questions"]) if q["id"] == question_id), None)
    if question is None:
        raise LookupError(question_id)
    if question["type"] == "mcq":
        raise RecheckError("Multiple choice is marked from the key. If the key is wrong, it is corrected for everyone.")
    return question


async def _mark(script: dict[str, Any], question_id: str) -> dict[str, Any]:
    rows = await (await get_db()).query("SELECT * FROM test_mark WHERE script_id = $id AND question_id = $q",
                                        {"id": str(script["id"]), "q": question_id})
    if not rows:
        raise LookupError(question_id)
    return rows[0]


async def ask_recheck(course_code: str, module_no: int, user_email: str, question_id: str, reason: str) -> None:
    """The student's one request for a question. Asking again changes nothing."""
    test, script = await load_script(course_code, module_no, user_email)
    if script is None or not script.get("submitted_at"):
        raise StepLockedError("Hand in the test first")
    question = _question(test, question_id)
    mark = await _mark(script, question_id)
    if is_blank(question, script["answers"].get(question_id)):
        raise RecheckError("There is no answer to look at again")
    if mark["status"] != "marked":
        raise RecheckError("This answer isn’t marked yet")
    if mark["marks"] >= question["marks"]:
        raise RecheckError("This answer already has full marks")
    await (await get_db()).query(
        "UPDATE $id SET recheck = 'open', recheck_reason = $reason, recheck_at = time::now() WHERE recheck = NONE",
        {"id": mark["id"], "reason": strip_invisible(reason).strip() or None})


async def set_marks(course_code: str, module_no: int, key: str, question_id: str, given: list[int], note: str,
                    seen: int | None, by: str) -> None:
    """Faculty's decision on a written answer, `given` per marking point: keep the marks, change them, or give the
    first ones when marking failed. It answers an open request. `seen`: the marks on screen, so that nobody
    decides on marks that somebody else has just changed."""
    test, script = await _find(course_code, module_no, key)
    question = _question(test, question_id)
    if len(given) != len(question["points"]) or any(not 0 <= g <= p["marks"] for g, p in zip(given, question["points"], strict=False)):
        raise RecheckError("Give every marking point between 0 and its marks")
    mark = await _mark(script, question_id)
    old = mark.get("points") or [{} for _ in given]
    points = [{"marks": g, **({"evidence": o["evidence"]} if g and o.get("evidence") else {})} for g, o in zip(given, old, strict=False)]
    marks = sum(given)
    change = {"after": {"marks": marks, "points": points}, "by": by, "at": datetime.now(timezone.utc),
              **({"before": {"marks": mark["marks"], "points": old}} if mark["status"] == "marked" else {}),
              **({"note": text} if (text := strip_invisible(note).strip()) else {})}
    try:
        await run_transaction(
            await get_db(),
            """BEGIN TRANSACTION;
            LET $done = (UPDATE $id SET status = 'marked', marks = $marks, points = $points, marked_by = $by, retry_at = NONE,
                changes = array::append(changes ?? [], $change), recheck = IF recheck = 'open' THEN 'answered' ELSE recheck END
                WHERE (marks ?? -1) = $seen RETURN id);
            IF array::len($done) = 0 { THROW 'marks_changed' };
            UPDATE $script SET to_learn = (to_learn ?? 0) + 1;
            COMMIT TRANSACTION;""",
            {"id": mark["id"], "script": script["id"], "marks": marks, "points": points, "by": by, "change": change,
             "seen": -1 if seen is None else seen})
    except TransactionError as e:
        if "marks_changed" not in str(e):
            raise
        raise RecheckError("The marks were changed meanwhile. Reload the page to see them.") from None
    await queue_marking(str(script["id"]))  # for the mastery model


async def open_rechecks(course_code: str, tests: dict[int, dict[str, Any]]) -> dict[int, int]:
    """Module number -> open requests, for the overview of the course. One for a question that was cancelled
    since has nothing left to decide."""
    questions = [f"{t['id']}|{q['id']}" for t in tests.values() for q in live(t.get("questions") or [])]
    rows = await (await get_db()).query(
        "SELECT test_id, question_id FROM test_mark WHERE course_code = $cc AND recheck = 'open'", {"cc": course_code}) or []
    waiting = Counter(r["test_id"] for r in rows if f"{r['test_id']}|{r['question_id']}" in questions)
    return {no: waiting[str(t["id"])] for no, t in tests.items()}
