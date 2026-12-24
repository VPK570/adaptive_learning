"""What a student should do next in one course, in order, each with a reason and an action (#112).

  1. review    topics whose review date has passed, most forgotten first
  2. learn     topics whose prerequisites are mastered (before any practice: the first topics
               of the syllabus, prerequisites first)
  3. level     the Bloom level the student is weakest at
  4. mistakes  topics with quiz answers they recently got wrong and haven't put right

Computed when asked for, from the learner model; nothing is stored. A topic appears once.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from app.adaptive import due_topics, quiz_bloom_levels
from app.config import settings
from app.db import get_db
from app.knowledge_state import BLOOM_LABELS, KnowledgeStateManager, bloom_mastery, topic_mastery
from app.learning_path import TopicPrerequisiteGraph

MAX_PER_TYPE = {"review": 3, "learn": 2, "level": 1, "mistakes": 2}
FIRST_TOPICS = 3            # shown before the student has practised anything
MIN_LEVEL_ATTEMPTS = 3      # answers at a Bloom level before it can be called weak
MISTAKE_DAYS = 14


def study_order(topics: list[str], prerequisites: dict[str, set[str]]) -> list[str]:
    """Syllabus order, with every topic after its prerequisites. `prerequisites` must be acyclic."""
    ordered: list[str] = []
    waiting = list(topics)
    while waiting:
        ready = next((t for t in waiting if not (prerequisites.get(t, set()) & set(waiting))), waiting[0])
        waiting.remove(ready)
        ordered.append(ready)
    return ordered


async def _recent_mistakes(student_id: str, course_code: str, now: datetime) -> Counter:
    """Topic -> questions whose latest quiz answer in the last MISTAKE_DAYS is wrong."""
    rows = await (await get_db()).query(
        "SELECT topic_id, item_id, is_correct, timestamp FROM question_log WHERE student_id = $sid AND course_code = $cc "
        "AND source IN ['quiz', 'quiz_retake'] AND timestamp > <datetime>$since ORDER BY timestamp",
        {"sid": student_id, "cc": course_code, "since": (now - timedelta(days=MISTAKE_DAYS)).isoformat()},
    ) or []
    latest = {(r["topic_id"], r.get("item_id") or i): r["is_correct"] for i, r in enumerate(rows)}
    return Counter(topic for (topic, _), right in latest.items() if not right)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


async def build_study_plan(
    student_id: str, course_code: str, syllabus_topics: list[str], ks: KnowledgeStateManager | None = None,
    states: list[dict] | None = None, forget_scale: float | None = None,
) -> list[dict[str, Any]]:
    """`states` and `forget_scale` are loaded when the caller doesn't already have them."""
    ks = ks or KnowledgeStateManager()
    if states is None:
        states = await ks.get_student_course_states(student_id, course_code)
    if forget_scale is None:
        forget_scale = await ks.get_forget_scale(student_id)
    if syllabus_topics:  # state can outlive a topic that a syllabus update removed or renamed
        current = set(syllabus_topics)
        states = [s for s in states if s.get("topic_id") in current]
    now = datetime.now(timezone.utc)
    threshold = settings.MASTERY_THRESHOLD
    topics = topic_mastery(states, now, forget_scale)
    practised = {t for t, v in topics.items() if v["attempts"]}
    graph = TopicPrerequisiteGraph()

    plan: list[dict[str, Any]] = []
    counts: Counter = Counter()

    def add(kind: str, topic: str, reason: str, action: str, levels: list[int], **extra: Any) -> None:
        if counts[kind] >= MAX_PER_TYPE[kind] or any(p["topic"] == topic for p in plan):
            return
        counts[kind] += 1
        plan.append({"type": kind, "topic": topic, "reason": reason, "action": action, "bloom_levels": levels,
                     "mastery": topics.get(topic, {}).get("mastery", 0.0), **extra})

    if not practised:
        prerequisites = await graph.get_graph(course_code)
        for i, topic in enumerate(study_order(syllabus_topics, prerequisites)[:FIRST_TOPICS]):
            plan.append({"type": "learn", "topic": topic, "action": "chat", "bloom_levels": [1], "mastery": 0.0,
                         "reason": "A good place to start." if i == 0 else f"Comes after {plan[-1]['topic']}."})
        return plan

    for d in due_topics(states, now, forget_scale):
        days = int(d["overdue_days"])
        add("review", d["topic"], f"You’re starting to forget this. Review was due {_plural(days, 'day')} ago."
            if days else "Review is due today.", "quiz", d["bloom_levels"], overdue_days=d["overdue_days"])

    ready = [c["topic_id"] for c in await graph.get_zpd_candidates(
        student_id, course_code, mastery_threshold=threshold, states=states, forget_scale=forget_scale)]
    if not ready:  # no prerequisites set up: strengthen what was started, then go on with the syllabus
        ready = sorted((t for t in practised if topics[t]["mastery"] < threshold), key=lambda t: topics[t]["mastery"])
        ready += [t for t in syllabus_topics if t not in practised]
    for topic in ready:
        if topic in practised:
            add("learn", topic, f"You know about {topics[topic]['mastery']:.0%} of this. Keep going.", "quiz",
                quiz_bloom_levels(topics[topic]["frontier_bloom"]))
        else:
            add("learn", topic, "New topic you’re ready for.", "chat", [1])

    levels = bloom_mastery(states, forget_scale, min_attempts=MIN_LEVEL_ATTEMPTS)
    weakest = min(levels, key=lambda lvl: (levels[lvl], lvl), default=None)
    if weakest is not None and levels[weakest] < threshold and len(levels) > 1:
        planned = {p["topic"] for p in plan}
        at_level = [t for t in practised - planned if weakest in topics[t]["bloom_mastery"]]
        if at_level:
            add("level", min(at_level, key=lambda t: (topics[t]["bloom_mastery"][weakest], t)),
                f"“{BLOOM_LABELS[weakest]}” questions are your weakest kind.", "quiz", [weakest])

    for topic, wrong in (await _recent_mistakes(student_id, course_code, now)).most_common():
        if not syllabus_topics or topic in current:
            add("mistakes", topic, f"You got {_plural(wrong, 'question')} wrong on this recently.", "flashcards",
                quiz_bloom_levels(topics.get(topic, {}).get("frontier_bloom", 1)))
    return plan
