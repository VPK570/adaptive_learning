"""Exam portions (#199) and what a student can open in the roadmap (#200).

Progress belongs to a unit, and a unit opens after the one before it in its own module, so a unit looks
the same in every roadmap that contains it. The first unit of each module is always open: an exam may
start at any module.
"""
import hashlib
from typing import Any

from app.courses import run_transaction
from app.db import get_db
from app.practice_items import RESUME_WINDOW_HOURS
from app.rewards import award_step, current_streak, get_rollup, today_utc
from app.units import NO_MODULE, course_modules

EXAMS = ("CAT1", "CAT2", "FAT")
STEPS = ("read", "flashcards", "quiz")
# Right answers, out of 100, that let a student skip a unit (#207).
SKIP_PERCENT = 60


class StepLockedError(Exception):
    """The student hasn't finished what comes before; the message says what."""


# ── Exams ────────────────────────────────────────────────────────────────────

async def _exams(course_code: str, module_nos: set[int]) -> list[dict[str, Any]]:
    rows = await (await get_db()).query("SELECT * FROM exam WHERE course_code = $cc", {"cc": course_code}) or []
    by_name = {r["name"]: r for r in rows}
    out = []
    for name in EXAMS:
        row = by_name.get(name) or {}
        # Modules that a newer syllabus dropped are no portion any more.
        modules = sorted(set(row.get("modules") or []) & module_nos)
        out.append({"name": name, "modules": modules, "confirmed": bool(row.get("confirmed") and modules)})
    return out


async def get_exams(course_code: str) -> dict[str, Any]:
    modules = await course_modules(course_code)
    return {
        "modules": [{"module_no": m["module_no"], "title": m["title"]} for m in modules],
        "exams": await _exams(course_code, {m["module_no"] for m in modules}),
    }


async def set_exam(course_code: str, name: str, modules: list[int], confirmed: bool) -> None:
    """Raises ValueError, with a message for faculty, when the portions can't be right."""
    known = {m["module_no"] for m in await course_modules(course_code)}
    if set(modules) - known:
        raise ValueError("One of these modules isn't in the syllabus. Reload the page and pick them again.")
    if confirmed and not modules:
        raise ValueError(f"Pick at least one module before confirming {name}")
    await run_transaction(
        await get_db(),
        """BEGIN TRANSACTION;
        UPSERT type::record('exam', [$cc, $name])
            SET course_code = $cc, name = $name, modules = $modules, confirmed = $confirmed;
        COMMIT TRANSACTION;""",
        {"cc": course_code, "name": name, "modules": sorted(set(modules)), "confirmed": confirmed})


# ── Progress ─────────────────────────────────────────────────────────────────

async def published_units(course_code: str) -> list[dict[str, Any]]:
    return await (await get_db()).query(
        "SELECT * FROM unit WHERE course_code = $cc AND status = 'published' ORDER BY module_no, position, created_at, id",
        {"cc": course_code}) or []


def progress_key(user_email: str, unit_id: str) -> str:
    return hashlib.sha256(f"{user_email}|{unit_id}".encode()).hexdigest()  # as in units.save_module


async def units_with_states(course_code: str, user_email: str) -> list[dict[str, Any]]:
    """The published units in order, each with `steps`: step -> done, skipped, open or locked. A skipped
    step counts as finished, but the student can still do it, and it is done then.

    `skipped` is for the unit: it was skipped and not studied since. `skip` is the student's one try at
    skipping it: open, started (its quiz can still be finished) or None."""
    units = await published_units(course_code)
    rows = await (await get_db()).query(
        "SELECT * FROM unit_progress WHERE course_code = $cc AND user_id = $uid",
        {"cc": course_code, "uid": user_email}) or []
    progress = {r["unit_id"]: r for r in rows}
    started = set(await (await get_db()).query(
        "SELECT VALUE unit_id FROM quiz_draft WHERE user_id = $uid AND course_code = $cc AND skip = true "
        "AND created_at > time::now() - <duration>$window",
        {"cc": course_code, "uid": user_email, "window": f"{RESUME_WINDOW_HOURS}h"}) or [])
    before: dict[int, bool] = {}  # module -> are the flashcards and quiz of its previous unit finished
    for u in units:
        mine = progress.get(str(u["id"]), {})
        skipped = bool(mine.get("skipped_at"))
        done = {s: bool(mine.get(f"{s}_at")) for s in STEPS}
        over = {s: done[s] or skipped for s in STEPS}
        # A unit the student has begun stays open when faculty put another one in front of it.
        is_open = before.get(u["module_no"], True) or any(over.values())
        u["steps"] = {}
        for step in STEPS:
            u["steps"][step] = "done" if done[step] else "skipped" if skipped else "open" if is_open else "locked"
            is_open = is_open and over[step]
        before[u["module_no"]] = over["flashcards"] and over["quiz"]
        u["skipped"] = "skipped" in u["steps"].values()
        # Once the quiz is open there is nothing left to skip.
        can_try = mine.get("skip_items") is None and u["steps"]["read"] != "locked" and u["steps"]["quiz"] == "locked"
        u["skip"] = ("open" if can_try
                     else "started" if str(u["id"]) in started and u["steps"]["quiz"] != "done" else None)
    return units


async def _unit_state(course_code: str, user_email: str, unit_id: str) -> dict[str, Any]:
    unit = next((u for u in await units_with_states(course_code, user_email) if str(u["id"]) == unit_id), None)
    if unit is None:
        raise LookupError(unit_id)
    return unit


async def require_step(course_code: str, user_email: str, unit_id: str, step: str) -> str:
    """The step's state. Raises LookupError for an unknown unit and StepLockedError for a locked step."""
    state = (await _unit_state(course_code, user_email, unit_id))["steps"][step]
    if state == "locked":
        first = STEPS.index(step)
        raise StepLockedError("Finish the unit before this one first" if first == 0
                              else f"Finish the {'reading' if first == 1 else 'flashcards'} of this unit first")
    return state


async def finish_step(course_code: str, user_email: str, unit_id: str, step: str) -> dict[str, Any] | None:
    """Mark a step as done; once done it stays so. Raises like ``require_step``. The flashcards and quiz
    of a unit call this when the student finishes them: there is no way to just say so.
    Returns what it earned (#210), or None when it was done already."""
    if await require_step(course_code, user_email, unit_id, step) == "done":
        return None
    reward = await award_step(user_email, course_code, step, unit_id)
    await run_transaction(
        await get_db(),
        f"""BEGIN TRANSACTION;
        UPSERT type::record('unit_progress', $key) SET user_id = $uid, course_code = $cc, unit_id = $unit,
            {STEPS[STEPS.index(step)]}_at = {STEPS[STEPS.index(step)]}_at ?? time::now();
        COMMIT TRANSACTION;""",
        {"key": progress_key(user_email, unit_id), "uid": user_email, "cc": course_code, "unit": unit_id})
    return reward


async def require_skip(course_code: str, user_email: str, unit_id: str) -> None:
    """Raises LookupError for an unknown unit and StepLockedError when the student can't skip it (any more).
    A skip quiz that is still open is fine."""
    unit = await _unit_state(course_code, user_email, unit_id)
    if unit["skip"] is None:
        raise StepLockedError(
            "Finish the unit before this one first" if unit["steps"]["read"] == "locked"
            else "You have already finished this unit’s flashcards. Take its quiz instead."
            if unit["steps"]["quiz"] != "locked" else "You have used your try at skipping this unit")


def skip_needs(total: int) -> int:
    """The fewest right answers that are SKIP_PERCENT or more of `total`. Whole numbers: 59.5% is not 60%."""
    return -(-SKIP_PERCENT * total // 100)


async def skip_unit(course_code: str, user_email: str, unit_id: str) -> dict[str, Any] | None:
    """The student passed the skip quiz. That is the unit's quiz done; reading and flashcards count as
    skipped unless they were done. So it earns the quiz step's XP and nothing for the other two, which
    can still be done, and earn theirs, later. Returns like ``finish_step``."""
    reward = await award_step(user_email, course_code, "quiz", unit_id)
    await run_transaction(
        await get_db(),
        """BEGIN TRANSACTION;
        UPDATE type::record('unit_progress', $key) SET
            skipped_at = skipped_at ?? time::now(), quiz_at = quiz_at ?? time::now() WHERE skip_items != NONE;
        COMMIT TRANSACTION;""",
        {"key": progress_key(user_email, unit_id)})
    return reward


async def get_roadmap(course_code: str, user_email: str) -> dict[str, Any]:
    """Every module with the student's steps, which modules each exam covers, and the student's XP and streak
    in the course. The modules of an exam that isn't confirmed are left out: they may still change."""
    modules = await course_modules(course_code)
    units = await units_with_states(course_code, user_email)
    exams = await _exams(course_code, {m["module_no"] for m in modules})
    known = {m["module_no"] for m in modules}
    for no in sorted({u["module_no"] for u in units} - known):
        modules.append({"module_no": no, "title": "Topics" if no == NO_MODULE else f"Module {no}"})
    out = []
    for m in modules:
        mine = [u for u in units if u["module_no"] == m["module_no"]]
        done = sum(state in ("done", "skipped") for u in mine for state in u["steps"].values())
        out.append({
            "module_no": m["module_no"], "title": m["title"],
            "percent": round(100 * done / (len(STEPS) * len(mine))) if mine else 0,
            "units": [{"id": str(u["id"]), "title": u["title"], "topics": u["topics"], "steps": u["steps"],
                       "skipped": u["skipped"], "skip": u["skip"]} for u in mine],
        })
    row = await get_rollup(user_email, course_code) or {}
    return {"modules": out, "exams": [e if e["confirmed"] else {**e, "modules": []} for e in exams],
            "rewards": {"xp_total": int(row.get("xp_total") or 0), "streak_days": current_streak(row),
                        "active_today": row.get("last_active_date") == today_utc().isoformat()}}
