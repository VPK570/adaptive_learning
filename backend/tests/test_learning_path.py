"""Prerequisite graph: cycles, missing nodes and the order of recommended topics."""
import pytest

from app.learning_path import TopicPrerequisiteGraph, acyclic_prerequisites


def _is_acyclic(graph) -> bool:
    done: set = set()
    while True:
        ready = {t for t, ps in graph.items() if t not in done and set(ps) <= done}
        if not ready:
            return len(done) == len(graph)
        done |= ready


def test_edges_in_syllabus_order_are_kept():
    prereqs = {"A": [], "B": ["A"], "C": ["A", "B"]}
    assert acyclic_prerequisites(prereqs, ["A", "B", "C"]) == (prereqs, [])


def test_cycle_loses_the_edge_against_syllabus_order():
    kept, dropped = acyclic_prerequisites({"A": ["C"], "B": ["A"], "C": ["B"]}, ["A", "B", "C"])
    assert dropped == [("C", "A")]
    assert kept == {"A": [], "B": ["A"], "C": ["B"]}


def test_backward_edge_without_a_cycle_is_kept():
    assert acyclic_prerequisites({"A": ["B"], "B": []}, ["A", "B"]) == ({"A": ["B"], "B": []}, [])


def test_self_edge_and_cycle_among_unordered_topics():
    kept, dropped = acyclic_prerequisites({"X": ["X", "Y"], "Y": ["Z"], "Z": ["X"]}, [])
    assert ("X", "X") in dropped and len(dropped) == 2
    assert _is_acyclic(kept)


def _state(topic, mastery):
    return {"topic_id": topic, "mastery": mastery}


@pytest.fixture
def mastery(monkeypatch):
    """Skip the knowledge-tracing model: a state is just a mastery value."""
    monkeypatch.setattr("app.knowledge_state.topic_mastery",
                        lambda states, *a, **k: {s["topic_id"]: {"mastery": s["mastery"]} for s in states})


async def _seed(db, topics, edges, course="LP101"):
    for i, t in enumerate(topics):
        await db.query(
            "CREATE course_topic CONTENT { course_code: $c, topic_name: $t, order_index: $i, subtopics: [], "
            "prerequisites: [], learning_objectives: [] }", {"c": course, "t": t, "i": i})
    for a, b in edges:
        await TopicPrerequisiteGraph().add_prerequisite(course, a, b)


@pytest.mark.asyncio
async def test_cyclic_topics_can_still_be_recommended(surreal_db, mastery):
    await _seed(surreal_db, ["A", "B"], [("A", "B"), ("B", "A")])
    graph = TopicPrerequisiteGraph()
    assert [c["topic_id"] for c in await graph.get_zpd_candidates("s", "LP101", states=[])] == ["A"]
    after = await graph.get_zpd_candidates("s", "LP101", states=[_state("A", 0.9)])
    assert [c["topic_id"] for c in after] == ["B"]


@pytest.mark.asyncio
async def test_unlinked_topics_are_nodes_and_removed_topics_are_not(surreal_db, mastery):
    await _seed(surreal_db, ["A", "B", "Lonely"], [("A", "B"), ("Removed", "B")])
    graph = TopicPrerequisiteGraph()
    assert await graph.get_graph("LP101") == {"A": set(), "B": {"A"}, "Lonely": set()}
    # "Removed" can never be mastered, so it must not keep B locked.
    out = await graph.get_zpd_candidates("s", "LP101", states=[_state("A", 0.9)])
    assert {c["topic_id"] for c in out} == {"B", "Lonely"}


@pytest.mark.asyncio
async def test_candidates_are_ranked_by_priority_then_syllabus_order(surreal_db, mastery):
    topics = [f"T{i}" for i in range(8)]
    await _seed(surreal_db, topics, [("T6", "T7"), ("T6", "T5")])
    out = await TopicPrerequisiteGraph().get_zpd_candidates("s", "LP101", states=[])
    assert [c["topic_id"] for c in out] == ["T6", "T0", "T1", "T2", "T3"]
    assert [c["priority"] for c in out] == sorted((c["priority"] for c in out), reverse=True)


@pytest.mark.asyncio
async def test_course_without_prerequisites_has_no_graph(surreal_db, mastery):
    """Callers rely on the empty list to use their own fallback."""
    await _seed(surreal_db, ["A", "B"], [])
    assert await TopicPrerequisiteGraph().get_zpd_candidates("s", "LP101", states=[]) == []


@pytest.mark.asyncio
async def test_candidates_use_the_students_forgetting_speed(surreal_db):
    """A prerequisite learned two weeks ago still counts for a slow forgetter, not for a fast one."""
    from datetime import datetime, timedelta, timezone

    from app.topics import store_course_topics

    await store_course_topics("LP101", [{"topic_name": "A"}, {"topic_name": "B", "prerequisites": ["A"]}])
    states = [{"topic_id": "A", "bloom_level": 1, "p_known": 0.95, "total_attempts": 5, "stability": 10.0,
               "last_reviewed_at": datetime.now(timezone.utc) - timedelta(days=14)}]
    graph = TopicPrerequisiteGraph()

    async def names(**kwargs):
        return [c["topic_id"] for c in await graph.get_zpd_candidates("zpd@test.com", "LP101", states=states, **kwargs)]

    assert await names(forget_scale=3.0) == ["B"]
    assert await names(forget_scale=0.3) == ["A"]
    # not passed: the stored value is used
    await surreal_db.query("CREATE learner_profile CONTENT { student_id: 'zpd@test.com', forget_scale: 0.3, n_obs: 1 }")
    assert await names() == ["A"]


@pytest.mark.asyncio
async def test_callers_pass_the_forgetting_speed(surreal_db):
    from unittest.mock import AsyncMock, patch

    from app.adaptive import recommend_practice
    from app.analytics import get_student_course_map

    await surreal_db.query("CREATE learner_profile CONTENT { student_id: 'zpd@test.com', forget_scale: 0.4, n_obs: 1 }")
    with patch.object(TopicPrerequisiteGraph, "get_zpd_candidates", new=AsyncMock(return_value=[])) as zpd:
        await recommend_practice("zpd@test.com", "LP101", [])
        await get_student_course_map("zpd@test.com", "LP101")
    assert [c.kwargs["forget_scale"] for c in zpd.await_args_list] == [0.4, 0.4]
