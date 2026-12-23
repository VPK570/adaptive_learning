"""Adaptive practice selection: what should this student practise next, and at what level?

Priority order (each step only if the previous gives nothing):
  1. Spaced review — topics whose next_review_at has passed (most-forgotten first).
  2. Zone of proximal development — unmastered topics whose prerequisites are mastered.
  3. Weakest attempted topic below the mastery threshold.
  4. First syllabus topic not yet started.
Bloom levels target the student's frontier on that topic (one level of consolidation
below it, the frontier itself, and stretch once the frontier is high).
"""
from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.knowledge_state import KnowledgeStateManager, _as_dt, current_mastery, topic_mastery


def quiz_bloom_levels(frontier: int) -> list[int]:
    levels = {max(1, frontier - 1), frontier}
    if frontier >= 4:
        levels.add(min(6, frontier + 1))
    return sorted(levels)


def due_topics(states: list[dict], now: datetime, forget_scale: float = 1.0) -> list[dict[str, Any]]:
    by_topic: dict[str, dict] = {}
    for s in states:
        due = _as_dt(s.get("next_review_at"))
        tid = s.get("topic_id")
        if not tid or due is None or due > now or not int(s.get("total_attempts") or 0):
            continue
        m = round(current_mastery(s, now, forget_scale), 3)
        overdue_days = (now - due).total_seconds() / 86400
        level = min(6, max(1, int(s.get("bloom_level") or 1)))
        cur = by_topic.get(tid)
        levels = sorted({level, *(cur["bloom_levels"] if cur else ())})
        if cur is None or m < cur["mastery"]:
            cur = {"topic": tid, "mastery": m, "overdue_days": round(overdue_days, 1), "bloom_level": level}
        by_topic[tid] = {**cur, "bloom_levels": levels}
    return sorted(by_topic.values(), key=lambda d: (d["mastery"], -d["overdue_days"]))


async def get_due_reviews(student_id: str, course_code: str, ks: KnowledgeStateManager | None = None) -> list[dict]:
    ks = ks or KnowledgeStateManager()
    states = await ks.get_student_course_states(student_id, course_code)
    scale = await ks.get_forget_scale(student_id)
    return due_topics(states, datetime.now(timezone.utc), scale)


async def recommend_practice(
    student_id: str, course_code: str, syllabus_topics: list[str], ks: KnowledgeStateManager | None = None
) -> dict[str, Any]:
    from app.learning_path import TopicPrerequisiteGraph

    ks = ks or KnowledgeStateManager()
    now = datetime.now(timezone.utc)
    states = await ks.get_student_course_states(student_id, course_code)
    if syllabus_topics:
        # Recommend only what the course teaches now: state can outlive a topic (renamed or removed
        # by a curriculum update) or sit on free text. Those still show in the due-review list.
        current = set(syllabus_topics)
        states = [s for s in states if s.get("topic_id") in current]
    scale = await ks.get_forget_scale(student_id)
    threshold = settings.MASTERY_THRESHOLD
    agg = topic_mastery(states, now, scale)

    def pick(topic: str, reason: str) -> dict[str, Any]:
        frontier = agg.get(topic, {}).get("frontier_bloom", 1)
        return {"topic": topic, "reason": reason, "bloom_levels": quiz_bloom_levels(frontier),
                "mastery": agg.get(topic, {}).get("mastery", 0.0), "frontier_bloom": frontier}

    due = due_topics(states, now, scale)
    if due:
        rec = pick(due[0]["topic"], "spaced_review_due")
        # Ask at the levels that are due, not only near the frontier: a review of an old lower
        # level would otherwise never be answered and the topic would stay due forever.
        rec["bloom_levels"] = sorted({*due[0]["bloom_levels"], rec["frontier_bloom"]})
        return rec

    zpd = await TopicPrerequisiteGraph().get_zpd_candidates(
        student_id, course_code, mastery_threshold=threshold, states=states, forget_scale=scale)
    if zpd:
        return pick(zpd[0]["topic_id"], "ready_next_topic")

    weak = sorted((t for t, v in agg.items() if v["attempts"] and v["mastery"] < threshold), key=lambda t: agg[t]["mastery"])
    if weak:
        return pick(weak[0], "weakest_topic")

    for t in syllabus_topics:
        if t not in agg:
            return pick(t, "not_started")
    if agg:
        return pick(min(agg, key=lambda t: agg[t]["mastery"]), "maintain_lowest")
    return {"topic": None, "reason": "no_topics", "bloom_levels": [1, 2], "mastery": 0.0, "frontier_bloom": 1}
