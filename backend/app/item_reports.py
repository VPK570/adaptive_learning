"""Students report a card or question that is wrong, and faculty decide what happens to it (#209).

Everyone gets the same items, so one bad one affects the whole class. A report is always about the shared
`unit_item`, whatever copy of it the student has. Faculty never learn who reported: not the name, not when,
and a note loses the e-mail addresses and the student's own name.
"""
import re
from collections import Counter
from typing import Any

from app.auth import get_user_by_email
from app.courses import TransactionError, run_transaction
from app.db import get_db
from app.item_updates import current_items
from app.unit_content import shown_item
from app.validation import sanitize_text, strip_invisible

MAX_NOTE = 300
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


async def _anonymous(note: str, email: str) -> str:
    """The note without e-mail addresses and the names of whoever wrote it."""
    note = _EMAIL.sub("[removed]", sanitize_text(strip_invisible(note), MAX_NOTE))
    user = await get_user_by_email(email) or {}
    name = " ".join(str(user.get("name") or "").split())
    # A whole name or account name in any case; a single name only as it is written, for "will" is a word too.
    for words, flags in (([name, email.split("@")[0]], re.IGNORECASE), (name.split(), 0)):
        for word in words:
            if len(word) >= 3:
                note = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", "[removed]", note, flags=flags)
    return note


async def _copies(email: str, course_code: str, item_id: str) -> list[dict[str, Any]]:
    """The copies of the item this student has been given, in rounds and quizzes."""
    db = await get_db()
    params = {"uid": email, "cc": course_code, "item": item_id}
    found = []
    for table, field in (("unit_cards", "cards"), ("quiz_draft", "questions"), ("quiz", "questions")):
        rows = await db.query(f"SELECT VALUE ({field} ?? [])[WHERE item_id = $item] FROM {table} "
                              "WHERE user_id = $uid AND course_code = $cc", params) or []
        found += [copy for row in rows for copy in row]
    return found


async def report_item(course_code: str, email: str, item_id: str, reason: str, note: str) -> str:
    """"sent", or "fixed" when faculty have changed the item since the student got it: there is nothing left
    to tell them. Reporting once more changes nothing. Raises LookupError for an item the student never got."""
    copies = await _copies(email, course_code, item_id)
    if not copies:
        raise LookupError(item_id)
    item = (await current_items([{"item_id": item_id}])).get(item_id)
    # The version read last; content that was made again has no row any more.
    copy = max(copies, key=lambda c: c.get("rev") or 0)
    if item is None or item.get("removed_at") or (copy.get("rev") or 0) < item["rev"]:
        return "fixed"
    try:
        await run_transaction(
            await get_db(),
            """BEGIN TRANSACTION;
            CREATE item_report CONTENT $report;
            COMMIT TRANSACTION;""",
            {"report": {"user_id": email, "course_code": course_code, "item_id": item_id, "reason": reason,
                        **({"note": clean} if (clean := await _anonymous(note, email)) else {}),
                        **({"wording": copy["question"]} if copy.get("original") else {})}})
    except TransactionError as e:
        if "item_report_uniq" not in str(e):
            raise
    return "sent"


async def my_reports(course_code: str, email: str) -> list[str]:
    """The items this student has reported."""
    return await (await get_db()).query(
        "SELECT VALUE item_id FROM item_report WHERE user_id = $uid AND course_code = $cc",
        {"uid": email, "cc": course_code}) or []


async def reported_items(course_code: str) -> list[dict[str, Any]]:
    """What faculty see: items with open reports, those reported most first. The notes are in alphabetical
    order, because the order they came in would say something about who wrote them."""
    db = await get_db()
    rows = await db.query("SELECT item_id, reason, note, wording FROM item_report WHERE course_code = $cc AND status = 'open'",
                          {"cc": course_code}) or []
    items = await current_items([{"item_id": i} for i in {r["item_id"] for r in rows}])
    units = {str(u["id"]): u["title"] for u in await db.query("SELECT id, title FROM unit WHERE course_code = $cc", {"cc": course_code}) or []}
    out = []
    for item_id, item in items.items():
        mine = [r for r in rows if r["item_id"] == item_id]
        out.append({
            "item": shown_item(item), "unit": {"id": item["unit_id"], "title": units.get(item["unit_id"], "")},
            "reports": len(mine),
            "reasons": [{"reason": reason, "count": n} for reason, n in
                        sorted(Counter(r["reason"] for r in mine).items(), key=lambda r: (-r[1], r[0]))],
            "notes": sorted(r["note"] for r in mine if r.get("note")),
            # What some students read instead of the shared question (#211).
            "wordings": sorted({r["wording"] for r in mine if r.get("wording")}),
        })
    return sorted(out, key=lambda r: (-r["reports"], r["unit"]["title"], r["item"]["id"]))


async def dismiss_reports(course_code: str, item_id: str) -> None:
    """The item is fine as it is. Later reports, from other students, show it again."""
    await (await get_db()).query(
        "UPDATE item_report SET status = 'dismissed' WHERE course_code = $cc AND item_id = $item AND status = 'open'",
        {"cc": course_code, "item": item_id})
