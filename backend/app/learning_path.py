"""Learning path generation — prerequisite DAG + ZPD candidate selection."""

import logging

from app.db import get_db

logger = logging.getLogger(__name__)


def acyclic_prerequisites(
    prerequisites: dict[str, list[str]], order: list[str],
) -> tuple[dict[str, list[str]], list[tuple[str, str]]]:
    """Drop the prerequisite edges that would close a cycle.

    Every topic on a cycle waits for another one, so none of them could ever be
    recommended. Edges that follow the syllabus order (prerequisite taught earlier) cannot
    form a cycle and are all kept; the others are added one at a time unless they close one.
    Returns (kept prerequisites, dropped [(prerequisite, topic)]).
    """
    rank = {t: i for i, t in enumerate(order)}
    for t in sorted({*prerequisites, *(p for ps in prerequisites.values() for p in ps)} - set(rank)):
        rank[t] = len(rank)

    kept: dict[str, list[str]] = {t: [] for t in prerequisites}
    against_order: list[tuple[str, str]] = []
    dropped: list[tuple[str, str]] = []
    for topic in sorted(prerequisites, key=rank.__getitem__):
        for p in prerequisites[topic]:
            if p == topic:
                dropped.append((p, topic))
            elif rank[p] < rank[topic]:
                kept[topic].append(p)
            else:
                against_order.append((p, topic))

    def depends_on(topic: str, target: str) -> bool:
        stack, seen = [topic], {topic}
        while stack:
            for p in kept.get(stack.pop(), ()):
                if p == target:
                    return True
                if p not in seen:
                    seen.add(p)
                    stack.append(p)
        return False

    for p, topic in against_order:
        if depends_on(p, topic):
            dropped.append((p, topic))
        else:
            kept[topic].append(p)
    return kept, dropped


class TopicPrerequisiteGraph:
    async def get_graph(self, course_code: str) -> dict[str, set[str]]:
        """topic -> its prerequisites, always acyclic. Once a course has prerequisites, every
        topic of its curriculum is a node (in syllabus order), linked or not; edges naming a
        topic that is no longer in the curriculum are ignored."""
        db = await get_db()
        rows = await db.query(
            "SELECT * FROM topic_prerequisite WHERE course_code = $cc AND prereq_type IN ['hard', 'sequential']",
            {"cc": course_code},
        )
        topic_rows = await db.query(
            "SELECT topic_name, order_index FROM course_topic WHERE course_code = $cc ORDER BY order_index",
            {"cc": course_code},
        ) or []
        order = [t["topic_name"] for t in topic_rows if t.get("topic_name")]
        known = set(order)

        prerequisites: dict[str, list[str]] = {}
        for row in rows or []:
            to_topic, from_topic = row.get("topic_to"), row.get("topic_from")
            if not to_topic or not from_topic or (known and not {to_topic, from_topic} <= known):
                continue
            prerequisites.setdefault(from_topic, [])
            if from_topic not in prerequisites.setdefault(to_topic, []):
                prerequisites[to_topic].append(from_topic)
        if not prerequisites:
            return {}
        kept, dropped = acyclic_prerequisites(prerequisites, order)
        if dropped:
            logger.warning("Ignoring circular prerequisites in %s: %s", course_code, dropped)
        names = [*order, *sorted(set(kept) - known)]
        return {t: set(kept.get(t, ())) for t in names}

    async def get_zpd_candidates(
        self,
        student_id: str,
        course_code: str,
        mastery_threshold: float = 0.7,
        states: list[dict] | None = None,
        forget_scale: float | None = None,
    ) -> list[dict]:
        """Up to five unmastered topics whose prerequisites are all mastered, best first.

        `states` and `forget_scale` (the student's personal forgetting speed) are loaded when the
        caller doesn't already have them."""
        from app.knowledge_state import KnowledgeStateManager
        from app.knowledge_state import topic_mastery as aggregate

        if states is None:
            states = await KnowledgeStateManager().get_student_course_states(student_id, course_code)
        if forget_scale is None:
            forget_scale = await KnowledgeStateManager().get_forget_scale(student_id)

        # forgetting-adjusted, attempt-weighted mastery per topic
        topic_mastery = {tid: v["mastery"] for tid, v in aggregate(states, forget_scale=forget_scale).items()}

        graph = await self.get_graph(course_code)
        candidates = []
        for topic, prereqs in graph.items():
            mastery = topic_mastery.get(topic, 0.0)
            if mastery >= mastery_threshold:
                continue
            if any(topic_mastery.get(p, 0.0) < mastery_threshold for p in prereqs):
                continue
            # Well-connected topics first: they unlock (or build on) the most.
            centrality = len(prereqs) + sum(1 for deps in graph.values() if topic in deps)
            candidates.append((topic, (mastery_threshold - mastery) * max(1, centrality)))

        # Stable sort: equal priorities stay in syllabus order.
        candidates.sort(key=lambda c: -c[1])
        return [{"topic_id": t, "priority": round(p, 3)} for t, p in candidates[:5]]

    async def add_prerequisite(self, course_code: str, topic_from: str, topic_to: str, prereq_type: str = "hard"):
        db = await get_db()
        await db.query(
            "CREATE topic_prerequisite CONTENT { course_code: $cc, topic_from: $f, topic_to: $t, prereq_type: $type }",
            {"cc": course_code, "f": topic_from, "t": topic_to, "type": prereq_type},
        )

    async def get_prerequisites(self, course_code: str, topic_id: str) -> list[str]:
        db = await get_db()
        rows = await db.query(
            "SELECT topic_from FROM topic_prerequisite WHERE course_code = $cc AND topic_to = $tid AND prereq_type IN ['hard', 'sequential']",
            {"cc": course_code, "tid": topic_id},
        )
        return [r["topic_from"] for r in (rows or []) if r.get("topic_from")]
