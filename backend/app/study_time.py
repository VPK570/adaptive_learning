"""Active study time per student, course, activity and UTC day (#193).

The browser reports "I was active for the last N seconds". That stretch ends now, by the server's
clock, and only the part after the student's `study_clock` is counted. The clock then moves up to now,
so overlapping reports (a second tab, a retry) are counted once, whatever course each one is for.
"""
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from app.courses import run_transaction
from app.db import get_db

ACTIVITIES = ("reading", "chat", "flashcards", "quiz")
# The browser reports every 30 seconds. Anything longer is a late or made-up report.
MAX_REPORT_SECONDS = 60

_ADD = """
BEGIN TRANSACTION;
LET $now = time::now();
LET $clock = (SELECT VALUE counted_until FROM type::record('study_clock', $clock_id))[0];
LET $start = $now - duration::from_secs($seconds);
LET $from = IF $clock != NONE AND $clock > $start { $clock } ELSE { $start };
LET $add = IF $from < $now { duration::secs($now - $from) } ELSE { 0 };
IF $add > 0 {
    UPSERT type::record('study_clock', $clock_id)
        SET user_id = $uid, counted_until = $from + duration::from_secs($add);
    UPSERT type::record('study_time', crypto::sha256(string::concat($key, time::format($now, '%Y-%m-%d'))))
        SET user_id = $uid, course_code = $cc, activity = $activity, day = time::format($now, '%Y-%m-%d'),
            seconds = (seconds ?? 0) + $add;
};
RETURN { added: $add };
COMMIT TRANSACTION;
"""


async def add_study_time(user_email: str, course_code: str, activity: str, seconds: int) -> int:
    """Count up to `seconds` of activity that ended now. Returns how many were new."""
    results = await run_transaction(await get_db(), _ADD, {
        "uid": user_email, "cc": course_code, "activity": activity, "seconds": min(seconds, MAX_REPORT_SECONDS),
        "clock_id": hashlib.sha256(user_email.encode()).hexdigest(), "key": f"{user_email}|{course_code}|{activity}|",
    })
    return next(int(r["result"]["added"]) for r in results
                if isinstance(r.get("result"), dict) and "added" in r["result"])


async def get_study_time(user_email: str, days: int) -> dict[str, Any]:
    """Seconds per course over the last `days` UTC days, today included, most studied first. With 0 days it is all
    the time there is, and `since` the first day with any (None: there is none)."""
    db = await get_db()
    if days:
        since = (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()
    else:
        first = await db.query("SELECT VALUE day FROM study_time WHERE user_id = $uid ORDER BY day LIMIT 1", {"uid": user_email})
        if not first:
            return {"since": None, "courses": []}
        since = first[0]
    rows = await db.query(
        "SELECT course_code, activity, math::sum(seconds) AS seconds FROM study_time "
        "WHERE user_id = $uid AND day >= $since GROUP BY course_code, activity",
        {"uid": user_email, "since": since},
    ) or []
    # Also for a course the student has left: the time was spent.
    names = {c["course_code"]: c["course_name"] for c in await db.query(
        "SELECT course_code, course_name FROM course WHERE course_code IN $ccs", {"ccs": [r["course_code"] for r in rows]}) or []}
    courses: dict[str, dict[str, Any]] = {}
    for r in rows:
        course = courses.setdefault(r["course_code"], {
            "course_code": r["course_code"], "course_name": names.get(r["course_code"], r["course_code"]), "seconds": 0, "activities": dict.fromkeys(ACTIVITIES, 0)})
        course["activities"][r["activity"]] = int(r["seconds"])
        course["seconds"] += int(r["seconds"])
    return {"since": since, "courses": sorted(courses.values(), key=lambda c: (-c["seconds"], c["course_code"]))}
