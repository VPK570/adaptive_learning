"""Knowledge tracing: Bayesian Knowledge Tracing + per-student forgetting curve.

State is kept per (student, course, topic, bloom_level). Each observation:

1. Forgetting. Since the last review, the probability the skill is still known decays
   toward the prior:  R = 0.9 ** (dt_days / (S * f_student)),  p <- p0 + (p - p0) * R
   S is the topic's memory stability (days until recall drops to 90 %), f_student is the
   student's personal forgetting scale (learned, see below).
2. BKT evidence update with source-specific slip/guess (MCQ quiz vs self-rated flashcard).
3. BKT learning transition: p <- p + (1 - p) * T.
4. Stability update (FSRS-style): successful recall grows S, more so when recall was hard
   (low R) and only in proportion to the spacing since the last review, so answering ten
   questions in one sitting does not push the next review out by months; a lapse shrinks S.
   next_review_at = now + S * f_student.
5. Personal forgetting scale: compare the outcome with the predicted P(correct) after a
   gap; doing worse than predicted means the student forgets faster than modelled, so
   f_student shrinks (and vice versa). Bounded and slow-moving, so it is interpretable.

Everything below `KnowledgeStateManager` is pure and unit-tested.
"""
import asyncio
import math
import weakref
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.courses import TransactionError, run_transaction
from app.db import get_db

BLOOM_PROMPTS = {
    1: "Ask recall questions. Request definitions, lists, and factual statements.",
    2: "Ask for explanations in the student's own words. Use 'Explain why' and 'What does this mean'.",
    3: "Ask the student to apply concepts to new scenarios. Use 'How would you solve'.",
    4: "Ask the student to break down relationships and compare. Use 'How does X relate to Y'.",
    5: "Ask the student to justify or critique. Use 'What is the strongest argument'.",
    6: "Ask the student to design or generate. Use 'How would you create'.",
}

BLOOM_LABELS = {1: "Remember", 2: "Understand", 3: "Apply", 4: "Analyze", 5: "Evaluate", 6: "Create"}

# ── Model parameters ──
P_INIT = 0.10          # prior P(known) for a never-seen skill
P_TRANSIT = 0.03       # P(learn) per practice opportunity
# Set strict on purpose (#111): the 0.7 mastery bar takes 5 right quiz answers in a row, or about
# 80 % of 10 (4 written answers). Someone who gets half of them right passes it 7 % of the time. The guess rates are
# above the 1 in 4 of a blind MCQ guess because wrong options can often be ruled out. After
# changing a value, run `python -m app.recalibrate` (stored states carry the old ones).
EVIDENCE = {           # source -> (slip, guess)
    "quiz": (0.15, 0.45),        # 4-option MCQ
    "assessment": (0.12, 0.45),  # pre/post test, same format, graded server-side
    "flashcard": (0.20, 0.60),   # students rate themselves: 8 known cards in a row to reach 0.7
    "quiz_retake": (0.15, 0.65), # same questions seen before: answers may be memorised
    "module_test": (0.12, 0.45), # its multiple-choice questions, like an assessment
    "module_test_written": (0.15, 0.35),  # harder to guess, but 60 % of the marks counts as right
    "self_check": (0.20, 0.65),  # revision: a written answer the student compares with the model answer, seen before
}
DEFAULT_EVIDENCE = (0.20, 0.60)
S_INIT = 1.0           # days
S_MIN, S_MAX = 0.5, 180.0
MAX_REVIEW_DAYS = 365
F_MIN, F_MAX = 0.3, 3.0
F_LR = 0.15
RECALL_TARGET = 0.9
# Right answers needed at a level before the untried levels below it count as mastered.
SKIP_MIN_CORRECT = 4


_WRITE_ATTEMPTS = 6
_WRITE_ANSWER = """BEGIN TRANSACTION;
IF $log_id != NONE AND $log_id != NULL AND type::record('question_log', $log_id).exists() { THROW 'already_counted' };
LET $rows = (SELECT id, total_attempts FROM knowledge_state WHERE student_id = $sid AND course_code = $cc AND topic_id = $tid AND bloom_level = $bl);
IF ($rows[0].total_attempts ?? 0) != $seen { THROW 'state_changed' };
IF array::len($rows) = 0 { CREATE knowledge_state CONTENT $data } ELSE { UPDATE $rows[0].id MERGE $data };
IF $scale != NONE AND $scale != NULL {
    LET $profile = (UPDATE learner_profile SET forget_scale = $scale, n_obs += 1, updated_at = time::now() WHERE student_id = $sid RETURN id);
    IF array::len($profile) = 0 {
        CREATE learner_profile CONTENT { student_id: $sid, forget_scale: $scale, n_obs: 1, updated_at: time::now() };
    };
};
LET $row = object::extend($log, { timestamp: time::now() });
IF $log_id != NONE AND $log_id != NULL { CREATE type::record('question_log', $log_id) CONTENT $row } ELSE { CREATE question_log CONTENT $row };
COMMIT TRANSACTION;"""


@dataclass
class Observation:
    is_correct: bool
    source: str = "quiz"


def retrievability(dt_days: float, stability: float, forget_scale: float = 1.0) -> float:
    if dt_days <= 0:
        return 1.0
    s = max(S_MIN, stability) * max(F_MIN, min(F_MAX, forget_scale))
    return RECALL_TARGET ** (dt_days / s)


def decayed_p(p_known: float, dt_days: float, stability: float, forget_scale: float = 1.0) -> float:
    r = retrievability(dt_days, stability, forget_scale)
    return P_INIT + (p_known - P_INIT) * r


def predict_correct(p: float, source: str) -> float:
    slip, guess = EVIDENCE.get(source, DEFAULT_EVIDENCE)
    return p * (1 - slip) + (1 - p) * guess


def bkt_update(p: float, is_correct: bool, source: str) -> float:
    slip, guess = EVIDENCE.get(source, DEFAULT_EVIDENCE)
    if is_correct:
        num = p * (1 - slip)
        den = num + (1 - p) * guess
    else:
        num = p * slip
        den = num + (1 - p) * (1 - guess)
    post = num / den if den > 0 else p
    return post + (1 - post) * P_TRANSIT


def update_stability(stability: float, r: float, is_correct: bool) -> float:
    if is_correct:
        # harder successful recall (low r) strengthens memory more
        # Spacing effect: full growth when the review comes at or after its due time, scaled down
        # before that. The 1/S^2 floor lets massed practice still build a young memory a little
        # (S grows roughly with the square root of the number of same-session successes).
        spacing = math.log(max(r, 1e-12)) / math.log(RECALL_TARGET)  # elapsed / (S * f_student)
        weight = min(1.0, max(spacing, 1 / stability ** 2 if stability > 1 else 1.0))
        s = stability * (1 + (0.6 + 2.4 * (1 - r)) * weight)
    else:
        s = stability * 0.4
    return max(S_MIN, min(S_MAX, s))


def update_forget_scale(scale: float, outcome: bool, predicted: float, r: float) -> float:
    # Only gaps where forgetting mattered (r < 1) carry signal about forgetting speed.
    weight = 1 - r
    if weight <= 0.01:
        return scale
    err = (1.0 if outcome else 0.0) - predicted
    new = scale * math.exp(F_LR * err * weight * 4)
    return max(F_MIN, min(F_MAX, new))


def _before(state: dict[str, Any], now: datetime, forget_scale: float) -> tuple[float, float]:
    """(P(known), retrievability) just before an observation. A new skill starts at P_INIT."""
    p = float(state.get("p_known", state.get("mastery_score", P_INIT)) or P_INIT)
    last = _as_dt(state.get("last_reviewed_at"))
    seen = last and int(state.get("total_attempts") or 0) > 0
    dt_days = max(0.0, (now - last).total_seconds() / 86400) if seen else 0.0
    r = retrievability(dt_days, float(state.get("stability") or S_INIT), forget_scale)
    return P_INIT + (p - P_INIT) * r, r


def apply_observation(
    state: dict[str, Any], obs: Observation, now: datetime, forget_scale: float = 1.0
) -> tuple[dict[str, Any], float]:
    """Return (new_state_fields, new_forget_scale). Pure."""
    stability = float(state.get("stability") or S_INIT)
    total = int(state.get("total_attempts") or 0)
    p_now, r = _before(state, now, forget_scale)
    predicted = predict_correct(p_now, obs.source)

    p_new = max(0.001, min(0.999, bkt_update(p_now, obs.is_correct, obs.source)))
    s_new = update_stability(stability, r, obs.is_correct)
    f_new = update_forget_scale(forget_scale, obs.is_correct, predicted, r) if total > 0 else forget_scale

    correct = int(state.get("correct_attempts") or 0) + (1 if obs.is_correct else 0)
    streak = (int(state.get("streak") or 0) + 1) if obs.is_correct else 0
    total += 1
    # confidence = how much evidence we have, saturating
    confidence = 1 - math.exp(-total / 4)
    fields = {
        "p_known": p_new,
        "mastery_score": p_new,
        "confidence": round(confidence, 4),
        "stability": round(s_new, 4),
        "difficulty": round(1 - correct / total, 4),
        "total_attempts": total,
        "correct_attempts": correct,
        "streak": streak,
        "last_reviewed_at": now,
        "next_review_at": now + timedelta(days=min(MAX_REVIEW_DAYS, s_new * f_new)),
        "updated_at": now,
    }
    return fields, f_new


def current_mastery(state: dict[str, Any], now: datetime | None = None, forget_scale: float = 1.0) -> float:
    """P(known) right now, after forgetting since the last review."""
    now = now or datetime.now(timezone.utc)
    if not state or not int(state.get("total_attempts") or 0):
        return 0.0
    p = float(state.get("p_known", state.get("mastery_score", 0.0)) or 0.0)
    last = _as_dt(state.get("last_reviewed_at"))
    dt = max(0.0, (now - last).total_seconds() / 86400) if last else 0.0
    return decayed_p(p, dt, float(state.get("stability") or S_INIT), forget_scale)


def topic_mastery(states: list[dict[str, Any]], now: datetime | None = None, forget_scale: float = 1.0) -> dict[str, dict]:
    """Aggregate per topic: attempt-weighted current mastery + Bloom frontier. Rows without a
    Bloom level (0, from old data) are left out."""
    now = now or datetime.now(timezone.utc)
    by_topic: dict[str, list[dict]] = defaultdict(list)
    for s in states:
        if s.get("topic_id") and int(s.get("bloom_level") or 0):
            by_topic[s["topic_id"]].append(s)
    out = {}
    for tid, rows in by_topic.items():
        attempts = sum(int(r.get("total_attempts") or 0) for r in rows)
        if attempts:
            m = sum(current_mastery(r, now, forget_scale) * int(r.get("total_attempts") or 0) for r in rows) / attempts
        else:
            m = 0.0
        levels = {int(r.get("bloom_level") or 0): current_mastery(r, now, forget_scale) for r in rows}
        correct = {int(r.get("bloom_level") or 0): int(r.get("correct_attempts") or 0) for r in rows}
        out[tid] = {
            "mastery": round(m, 3),
            "attempts": attempts,
            "bloom_mastery": levels,
            "frontier_bloom": bloom_frontier(levels, correct=correct),
            "next_review_at": min((r.get("next_review_at") for r in rows if r.get("next_review_at")), default=None, key=lambda v: _as_dt(v) or now),
        }
    return out


def course_mastery(topics: dict[str, dict]) -> float:
    """Mean mastery over the topics practised so far (`topics` comes from topic_mastery), so a
    topic with many answers counts no more than any other."""
    practised = [t["mastery"] for t in topics.values() if t["attempts"]]
    return round(sum(practised) / len(practised), 3) if practised else 0.0


def bloom_mastery(states: list[dict[str, Any]], forget_scale: float = 1.0, min_attempts: int = 1) -> dict[int, float]:
    """Bloom level -> attempt-weighted current mastery over all of the course's topics."""
    now = datetime.now(timezone.utc)
    weighted: dict[int, float] = defaultdict(float)
    attempts: dict[int, int] = defaultdict(int)
    for s in states:
        n, level = int(s.get("total_attempts") or 0), int(s.get("bloom_level") or 0)
        if n and level:
            weighted[level] += current_mastery(s, now, forget_scale) * n
            attempts[level] += n
    return {level: round(weighted[level] / n, 3) for level, n in sorted(attempts.items()) if n >= min_attempts}


def bloom_frontier(level_mastery: dict[int, float], threshold: float = 0.7,
                   correct: dict[int, int] | None = None) -> int:
    """Lowest Bloom level (1-6) the student has not yet mastered. Bloom levels are cumulative, so
    a level with no evidence below a mastered one counts as mastered; a level practised and still
    weak does not.

    `correct` (right answers per level) guards that inference: a level mastered on fewer than
    SKIP_MIN_CORRECT of them implies nothing about those below, so the student is asked there."""
    top = max((lvl for lvl, m in level_mastery.items()
               if m >= threshold and (correct is None or correct.get(lvl, 0) >= SKIP_MIN_CORRECT)), default=0)
    for lvl in range(1, 7):
        if lvl not in level_mastery and lvl < top:
            continue
        if level_mastery.get(lvl, 0.0) < threshold:
            return lvl
    return 6


def _as_dt(v: Any) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class KnowledgeStateManager:
    # Updates are read-modify-write on the topic state *and* on the student's forgetting scale,
    # which every topic shares, so serialize per student within this process (single API
    # process). A student's updates are cheap and rarely concurrent; this costs nothing.
    # Held weakly: a lock lives exactly as long as some caller holds or waits on it, so the map
    # never grows with the number of students and a lock in use can never be replaced.
    _locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    @classmethod
    def _student_lock(cls, student_id: str) -> asyncio.Lock:
        lock = cls._locks.get(student_id)
        if lock is None:
            lock = cls._locks[student_id] = asyncio.Lock()
        return lock

    async def get_state(self, student_id: str, course_code: str, topic_id: str, bloom_level: int) -> dict:
        db = await get_db()
        res = await db.query(
            "SELECT * FROM knowledge_state WHERE student_id = $sid AND course_code = $cc AND topic_id = $tid AND bloom_level = $bl LIMIT 1",
            {"sid": student_id, "cc": course_code, "tid": topic_id, "bl": bloom_level},
        )
        if res and len(res) > 0:
            return res[0]
        return self._default_state(student_id, course_code, topic_id, bloom_level)

    async def get_student_course_states(self, student_id: str, course_code: str) -> list[dict]:
        db = await get_db()
        res = await db.query(
            "SELECT * FROM knowledge_state WHERE student_id = $sid AND course_code = $cc",
            {"sid": student_id, "cc": course_code},
        )
        return res or []

    async def get_forget_scale(self, student_id: str) -> float:
        db = await get_db()
        rows = await db.query("SELECT forget_scale FROM learner_profile WHERE student_id = $sid LIMIT 1", {"sid": student_id})
        if rows and rows[0].get("forget_scale") is not None:
            return float(rows[0]["forget_scale"])
        return 1.0

    async def get_topic_summary(self, student_id: str, course_code: str, topic_id: str) -> dict:
        states = await self.get_student_course_states(student_id, course_code)
        scale = await self.get_forget_scale(student_id)
        agg = topic_mastery([s for s in states if s.get("topic_id") == topic_id], forget_scale=scale)
        t = agg.get(topic_id)
        if not t:
            return {"mastery": 0.0, "confidence": 0.0, "total_attempts": 0, "frontier_bloom": 1}
        return {
            "mastery": t["mastery"],
            "confidence": round(1 - math.exp(-t["attempts"] / 4), 3),
            "total_attempts": t["attempts"],
            "frontier_bloom": t["frontier_bloom"],
            "bloom_breakdown": t["bloom_mastery"],
        }

    async def update_state(
        self, student_id: str, course_code: str, topic_id: str, bloom_level: int, is_correct: bool, source: str = "quiz",
        item_id: str | None = None, evidence: dict[str, Any] | None = None, log_id: str | None = None,
    ):
        """Apply one graded answer. `item_id` and `evidence` (app/evidence.py) are only logged. With a `log_id`,
        the id of its row in the log, the same answer counts once however often this is called.

        The state and the log are written together, and only onto the state that was read: the worker marks
        module tests in another process, where the lock below doesn't reach."""
        lock = self._student_lock(student_id)  # keep a reference: the map holds it weakly
        async with lock:
            db = await get_db()
            for attempt in range(1, _WRITE_ATTEMPTS + 1):
                existing = await self.get_state(student_id, course_code, topic_id, bloom_level)
                scale = await self.get_forget_scale(student_id)
                now = datetime.now(timezone.utc)
                p_before, _ = _before(existing, now, scale)
                fields, new_scale = apply_observation(existing, Observation(is_correct, source), now, scale)
                data = {"student_id": student_id, "course_code": course_code, "topic_id": topic_id,
                        "bloom_level": bloom_level, **fields}
                log = {"student_id": student_id, "course_code": course_code, "topic_id": topic_id, "bloom_level": bloom_level,
                       "is_correct": is_correct, "source": source, "item_id": item_id, "p_before": p_before,
                       "p_predicted": predict_correct(p_before, source), "p_after": fields["p_known"], "evidence": evidence}
                try:
                    await run_transaction(db, _WRITE_ANSWER, {
                        "sid": student_id, "cc": course_code, "tid": topic_id, "bl": bloom_level, "data": data,
                        "seen": int(existing.get("total_attempts") or 0), "log_id": log_id,
                        "log": {k: v for k, v in log.items() if v is not None},
                        "scale": new_scale if abs(new_scale - scale) > 1e-6 else None})
                    return data
                except TransactionError as e:
                    if "already_counted" in str(e):
                        return existing
                    if "state_changed" not in str(e) or attempt == _WRITE_ATTEMPTS:
                        raise

    def _default_state(self, student_id: str, course_code: str, topic_id: str, bloom_level: int) -> dict:
        return {
            "student_id": student_id,
            "course_code": course_code,
            "topic_id": topic_id,
            "bloom_level": bloom_level,
            "p_known": P_INIT,
            "mastery_score": 0.0,
            "confidence": 0.0,
            "stability": S_INIT,
            "difficulty": 0.5,
            "total_attempts": 0,
            "correct_attempts": 0,
            "streak": 0,
            "last_reviewed_at": None,
            "next_review_at": None,
        }
