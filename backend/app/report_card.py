"""The report card of a module test (#216): what a script got, question by question.

Everything is worked out from the paper, the script and its marks each time, so the total is always the sum
of what is shown, and a corrected key or a recheck needs nothing else. An answer that couldn't be marked yet
says so: it is in no total and never shown as 0.
"""
from typing import Any

from app.db import get_db
from app.marking import is_blank, question_result
from app.module_test import module_title
from app.pace import answer_times, labels
from app.roadmap import StepLockedError
from app.script import load_script
from app.test_learning import log_key
from app.unit_content import difficulty

# Shares of a topic's marks.
STRONG_PERCENT, WEAK_PERCENT = 70, 50


def _points(question: dict[str, Any], mark: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    if question["type"] == "mcq":
        return None
    given = (mark or {}).get("points") or []
    marked = bool(mark and mark["status"] == "marked")
    return [{"text": p["text"], "marks": p["marks"],
             "given": (given[i].get("marks", 0) if i < len(given) else 0) if marked else None,
             "evidence": given[i].get("evidence") if marked and i < len(given) else None}
            for i, p in enumerate(question["points"])]


def report_items(test: dict[str, Any], script: dict[str, Any], marks: dict[str, dict[str, Any]],
                 pace: dict[str, str], faculty: bool = False) -> list[dict[str, Any]]:
    """Every question with the student's answer, its marks and the model answer. Only after handing in.
    `faculty`: say who changed marks; a student only sees that faculty did."""
    out = []
    for number, q in enumerate(test["questions"], 1):
        answer, mark = script["answers"].get(q["id"]) or {}, marks.get(q["id"])
        result, got = question_result(q, answer, mark)
        out.append({
            "id": q["id"], "number": number, "type": q["type"], "question": q["question"], "topic": q["topic"],
            "difficulty": difficulty(q["bloom_level"]), "result": result, "marks": got, "of": q["marks"],
            "blank": is_blank(q, answer), "text": answer.get("text") or "", "choice": answer.get("choice"),
            "options": q.get("options"), "correct_index": q.get("correct_index"), "points": _points(q, mark),
            "answer": q["answer"], "source": q["source"], "ms": sum((answer.get("spent") or {}).values()),
            "pace": pace.get(log_key(str(script["id"]), q["id"])),
            "recheck": {"status": mark["recheck"], "reason": mark.get("recheck_reason")} if mark and mark.get("recheck") else None,
            "can_recheck": (result in ("partly", "wrong") and q["type"] != "mcq" and not is_blank(q, answer)
                            and not (mark or {}).get("recheck")),
            "changes": [{"before": (c.get("before") or {}).get("marks"), "after": c["after"]["marks"], "note": c.get("note"), "at": c["at"],
                         **({"by": c["by"]} if faculty else {})} for c in (mark or {}).get("changes") or []],
        })
    return out


def totals(items: list[dict[str, Any]]) -> dict[str, Any]:
    """`unmarked_marks`: what the answers that aren't marked yet are worth. They are part of `total`."""
    counted = [i for i in items if i["result"] != "cancelled"]
    topics: dict[str, list[int]] = {}
    for i in counted:
        if i["result"] != "unmarked":
            got = topics.setdefault(i["topic"], [0, 0])
            got[0] += i["marks"]
            got[1] += i["of"]
    return {
        "marks": sum(i["marks"] or 0 for i in counted), "total": sum(i["of"] for i in counted),
        "unmarked": sum(i["result"] == "unmarked" for i in counted),
        "unmarked_marks": sum(i["of"] for i in counted if i["result"] == "unmarked"),
        "counts": {r: sum(i["result"] == r for i in counted) for r in ("right", "partly", "wrong")},
        "topics": sorted(({"topic": t, "marks": m, "of": of,
                           "level": "strong" if 100 * m >= STRONG_PERCENT * of else "weak" if 100 * m < WEAK_PERCENT * of else "fair"}
                          for t, (m, of) in topics.items()), key=lambda t: (-t["marks"] / t["of"], t["topic"])),
    }


async def script_marks(script: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {m["question_id"]: m for m in await (await get_db()).query(
        "SELECT * FROM test_mark WHERE script_id = $id", {"id": str(script["id"])}) or []}


async def script_report(test: dict[str, Any], script: dict[str, Any], faculty: bool = False) -> dict[str, Any]:
    marks = await script_marks(script)
    pace = labels(await answer_times(script["user_id"], script["course_code"]))
    items = report_items(test, script, marks, pace, faculty)
    return {"script_id": str(script["id"]), "submitted_at": script["submitted_at"], **totals(items), "items": items}


async def report_card(course_code: str, module_no: int, user_email: str) -> dict[str, Any]:
    """The student's own report card, or how far marking is. Raises StepLockedError before handing in."""
    test, script = await load_script(course_code, module_no, user_email)
    if script is None or not script.get("submitted_at"):
        raise StepLockedError("Hand in the test first")
    head = {"module_no": module_no, "title": await module_title(course_code, module_no)}
    counted = {q["id"] for q in test["questions"] if not q.get("cancelled")}
    states = [m["status"] for q, m in (await script_marks(script)).items() if q in counted]
    if "waiting" in states:
        return {**head, "state": "marking", "written": len(states), "marked": states.count("marked")}
    return {**head, "state": "ready", **await script_report(test, script)}
