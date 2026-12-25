"""Which answers took a student unusually long, and which were unusually quick (#215).

One rule for the report card and the revision page. An answer is compared with the student's own average over
their *other* answers of the same type and difficulty, never with other students:

- slow: at least 1.5 times that average;
- quick: at most half of it, slow answers left out;
- no label with fewer than 5 answers to compare with, so that nobody is judged on a first try;
- times that say that the student walked away count for nothing, neither here nor in the average.

`labels` is all there is to it. `answer_times` reads the answers of a student in a course. Both pages pass
the same answers, so they can't disagree.
"""
from collections import defaultdict
from collections.abc import Iterable
from typing import Any, Literal, NamedTuple

from app.db import get_db
from app.practice_items import MAX_LATENCY_MS
from app.unit_content import difficulty

SLOW, QUICK = 1.5, 0.5
MIN_OTHERS = 5
# From here on the student was away. A long answer is written over several visits, which add up.
AWAY_MS = {"long_answer": 3 * MAX_LATENCY_MS}

Pace = Literal["slow", "quick"]


class Timed(NamedTuple):
    key: str
    # flashcard, mcq, mcq_again (seen before), short_answer or long_answer
    kind: str
    # easy, medium or hard
    difficulty: str
    ms: int | None


def labels(answers: Iterable[Timed]) -> dict[str, Pace]:
    """The answers with a label, by key. All of a student's answers go in, of every type."""
    groups: dict[tuple[str, str], list[Timed]] = defaultdict(list)
    for a in answers:
        if a.ms is not None and 0 < a.ms < AWAY_MS.get(a.kind, MAX_LATENCY_MS):
            groups[a.kind, a.difficulty].append(a)
    out: dict[str, Pace] = {}
    for group in groups.values():
        if len(group) <= MIN_OTHERS:
            continue
        # Multiplied out: a time right on the limit has the label.
        total, others = sum(a.ms for a in group), len(group) - 1
        slow = [a for a in group if a.ms * others >= SLOW * (total - a.ms)]
        # Without the slow ones: a single very long answer mustn't make all the usual ones look quick.
        usual = [a for a in group if a not in slow]
        total, others = sum(a.ms for a in usual), len(usual) - 1
        quick = [a for a in usual if others and a.ms * others <= QUICK * (total - a.ms)]
        out |= {a.key: "slow" for a in slow} | {a.key: "quick" for a in quick}
    return out


_KINDS = {"quiz": "mcq", "module_test": "mcq", "quiz_retake": "mcq_again", "flashcard": "flashcard"}


def timed(row: dict[str, Any]) -> Timed | None:
    """An answer of the log (`question_log`); None for one from something else."""
    evidence = row.get("evidence") or {}
    kind = evidence.get("type") if row["source"] == "module_test_written" else _KINDS.get(row["source"])
    ms = evidence.get("latency_ms", evidence.get("client_latency_ms"))
    return Timed(row["key"], kind, difficulty(row["bloom_level"]), ms if isinstance(ms, int) else None) if kind else None


async def answer_log(user_email: str, course_code: str) -> list[dict[str, Any]]:
    """The log rows behind ``answer_times``, for finding the key of a saved answer."""
    return await (await get_db()).query(
        "SELECT record::id(id) AS key, source, bloom_level, item_id, evidence FROM question_log "
        "WHERE student_id = $uid AND course_code = $cc", {"uid": user_email, "cc": course_code}) or []


async def answer_times(user_email: str, course_code: str, log: list[dict[str, Any]] | None = None) -> list[Timed]:
    """Every answer the student gave in the course: flashcards, quizzes and module tests. The key is that of
    the answer's row in `question_log`; for a module test it is `test_learning.log_key`. `log` is the
    ``answer_log``, for a caller who has it."""
    rows = await answer_log(user_email, course_code) if log is None else log
    return [t for r in rows if (t := timed(r))]
