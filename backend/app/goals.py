"""How far a student is in each subject, for the boxes on the home screen (#221)."""
from typing import Any

from app.courses import add_owner_names, get_visible_courses
from app.roadmap import module_progress
from app.script import student_tests


def _state(module: dict[str, Any], test: dict[str, Any]) -> str:
    """units: units left, also ones faculty added after the test. test: only the test is left. waiting: the test
    isn't published yet. done: handed in."""
    if any(state not in ("done", "skipped") for u in module["units"] for state in u["steps"].values()):
        return "units"
    if test["submitted_at"]:
        return "done"
    return "waiting" if test["state"] == "making" else "test"


def next_goal(modules: list[dict[str, Any]], tests: dict[int, dict[str, Any]]) -> dict[str, Any] | None:
    """The module the student is in: of those with something left to do the one they last worked in, else the first.
    With nothing left it is the last one they finished. None: the course has no roadmap yet.

    `percent` is the module's number on the roadmap, from the same function."""
    modules = [{**m, "state": _state(m, tests[m["module_no"]])} for m in modules if m["units"]]
    if not modules:
        return None
    left = [m for m in modules if m["state"] in ("units", "test")]
    begun = [(max(u["last_at"] for u in m["units"] if u["last_at"]), m) for m in left if any(u["last_at"] for u in m["units"])]
    current = max(begun, key=lambda b: b[0])[1] if begun else (left or modules[::-1])[0]
    if not left:
        current = next((m for m in modules if m["state"] == "waiting"), current)
    step = next((u for u in current["units"] if any(s not in ("done", "skipped") for s in u["steps"].values())), None)
    return {"module_no": current["module_no"], "title": current["title"], "percent": current["percent"], "state": current["state"],
            "next_unit": step["title"] if step else None, "modules": len(modules),
            "modules_done": sum(m["state"] == "done" for m in modules)}


async def subject_goals(user: dict[str, Any]) -> list[dict[str, Any]]:
    """Every subject of the student, in the order of the course list."""
    courses = await add_owner_names(await get_visible_courses(user))
    codes = [c["course_code"] for c in courses]
    progress = await module_progress(codes, user["email"])
    tests = await student_tests({code: [u for m in progress[code] for u in m["units"]] for code in codes}, user["email"])
    return [{"course_code": c["course_code"], "course_name": c["course_name"], "icon": c.get("icon"), "owner_name": c["owner_name"],
             "goal": next_goal(progress[c["course_code"]], tests[c["course_code"]])} for c in courses]
