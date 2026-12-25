"""What the marks of a module test tell the mastery model (#214, #218): each question counts exactly once.

A question's row in `question_log` has an id made from the script and the question. It is written in the same
transaction as the learner's new state, so doing this again after a crash changes nothing. When the marks
change later, by a recheck, a corrected key or a cancelled question, that row is changed instead of adding
another answer, and the state it belongs to is worked out anew from the student's log.
"""
import hashlib
import logging
from typing import Any

from surrealdb import RecordID

from app.courses import TransactionError, run_transaction
from app.db import get_db
from app.knowledge_state import KnowledgeStateManager
from app.marking import is_blank, is_right
from app.recalibrate import replay

logger = logging.getLogger(__name__)
_ATTEMPTS = 6


def log_key(script_id: str, question_id: str) -> str:
    return hashlib.sha256(f"{script_id}|{question_id}|learned".encode()).hexdigest()


def outcomes(test: dict[str, Any], script: dict[str, Any], marks: dict[str, dict[str, Any]]) -> dict[str, bool | None]:
    """Per question whether it was answered right, None when that isn't known or it doesn't count."""
    out: dict[str, bool | None] = {}
    for q in test["questions"]:
        if q.get("cancelled"):
            out[q["id"]] = None
        elif q["type"] == "mcq":
            out[q["id"]] = (script["answers"].get(q["id"]) or {}).get("choice") == q["correct_index"]
        else:
            row = marks.get(q["id"]) or {}
            out[q["id"]] = is_right(row["marks"], q["marks"]) if row.get("status") == "marked" else None
    return out


async def learn_from(script_id: str) -> None:
    """Bring the mastery model in line with the script's marks. Safe to repeat."""
    db = await get_db()
    script = (await db.query("SELECT * FROM type::record($id)", {"id": script_id}))[0]
    test = (await db.query("SELECT * FROM type::record($id)", {"id": script["test_id"]}))[0]
    marks = {m["question_id"]: m for m in await db.query("SELECT * FROM test_mark WHERE script_id = $id", {"id": script_id}) or []}
    keys = {q["id"]: log_key(script_id, q["id"]) for q in test["questions"]}
    logged = {r["key"]: r for r in await db.query(
        "SELECT record::id(id) AS key, is_correct FROM $rows", {"rows": [RecordID("question_log", k) for k in keys.values()]}) or []
        if r.get("is_correct") is not None}
    student, course = script["user_id"], script["course_code"]
    for q in test["questions"]:
        right, row = outcomes(test, script, marks)[q["id"]], logged.get(keys[q["id"]])
        if row is None and right is not None:
            answer = script["answers"].get(q["id"]) or {}
            await KnowledgeStateManager().update_state(
                student, course, q["topic"], q["bloom_level"], right, log_id=keys[q["id"]], item_id=f"{script['test_id']}:{q['id']}",
                source="module_test" if q["type"] == "mcq" else "module_test_written",
                evidence={"type": q["type"], **({} if is_blank(q, answer) else {"latency_ms": sum(answer["spent"].values())})})
        elif row is not None and right != row["is_correct"]:
            await _correct(student, course, q["topic"], q["bloom_level"], keys[q["id"]], right)
    await db.query("UPDATE type::record($id) SET learned = $seen WHERE (learned ?? 0) < $seen",
                   {"id": script_id, "seen": int(script.get("to_learn") or 0)})


async def _correct(student: str, course: str, topic: str, bloom: int, key: str, right: bool | None) -> None:
    """Change what the log says about a question (None: take it out), and the learner's state with it. A state
    with more answers than were logged, from before there was a log, only gets its counts corrected."""
    db = await get_db()
    where = {"sid": student, "cc": course, "tid": topic, "bl": bloom}
    for _ in range(_ATTEMPTS):
        rows = await db.query("SELECT record::id(id) AS key, * FROM question_log WHERE student_id = $sid ORDER BY timestamp", {"sid": student}) or []
        old = next((r for r in rows if r["key"] == key), None)
        if old is None or old["is_correct"] == right:
            return
        rows = [r if r is not old else {**r, "is_correct": right} for r in rows if r is not old or right is not None]
        state = await KnowledgeStateManager().get_state(student, course, topic, bloom)
        seen = int(state.get("total_attempts") or 0)
        fields = replay(rows)[0].get((course, topic, bloom))
        removed = right is None
        if fields is None or seen - removed != fields["total_attempts"]:
            if fields is None and seen <= 1:
                fields = {}
            else:
                correct = int(state.get("correct_attempts") or 0) + bool(right) - bool(old["is_correct"])
                fields = {"total_attempts": seen - removed, "correct_attempts": max(0, correct)}
        try:
            await run_transaction(
                db,
                f"""BEGIN TRANSACTION;
                LET $row = type::record('question_log', $key);
                LET $logged = (SELECT VALUE is_correct FROM ONLY $row);
                LET $state = (SELECT * FROM ONLY knowledge_state WHERE student_id = $sid AND course_code = $cc AND topic_id = $tid AND bloom_level = $bl LIMIT 1);
                IF ($state.total_attempts ?? 0) != $seen OR $logged != $was {{ THROW 'state_changed' }};
                {'DELETE $row;' if removed else 'UPDATE $row SET is_correct = $right;'}
                LET $id = $state.id;
                {'UPDATE $id MERGE $fields;' if fields else 'DELETE $id;'}
                COMMIT TRANSACTION;""",
                {**where, "key": key, "seen": seen, "was": old["is_correct"], "right": right, "fields": fields})
            return
        except TransactionError as e:  # an answer was counted meanwhile
            if "state_changed" not in str(e):
                raise
    raise RuntimeError("The learner's state kept changing")
