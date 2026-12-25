"""The study plan (#112): order, reasons, cold start, and what the tutor is told."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.auth import create_access_token
from app.knowledge_state import KnowledgeStateManager
from app.learning_path import TopicPrerequisiteGraph
from app.query_engine import QueryEngine, learner_notes
from app.study_plan import build_study_plan, study_order

SID, CC = "plan@test.com", "PLAN101"
TOPICS = ["Diodes", "Transistors", "Amplifiers", "Filters", "Oscillators"]


async def _state(db, topic, bloom, p, due_days=30.0, attempts=6):
    now = datetime.now(timezone.utc)
    await db.query("CREATE knowledge_state CONTENT $d", {"d": {
        "student_id": SID, "course_code": CC, "topic_id": topic, "bloom_level": bloom, "p_known": p, "mastery_score": p,
        "confidence": 0.8, "streak": 0, "difficulty": 0.5, "stability": 100.0, "total_attempts": attempts, "correct_attempts": attempts,
        "last_reviewed_at": now, "next_review_at": now + timedelta(days=due_days),
    }})


def test_study_order_puts_prerequisites_first():
    assert study_order(["A", "B", "C"], {}) == ["A", "B", "C"]
    assert study_order(["A", "B", "C"], {"A": {"C"}, "C": {"B"}}) == ["B", "C", "A"]


@pytest.mark.asyncio
async def test_cold_start_follows_the_syllabus_and_its_prerequisites(surreal_db):
    plan = await build_study_plan(SID, CC, TOPICS)
    assert [p["topic"] for p in plan] == TOPICS[:3]
    assert {(p["type"], p["action"]) for p in plan} == {("learn", "chat")}
    assert plan[0]["reason"] == "A good place to start." and plan[1]["reason"] == "Comes after Diodes."

    for i, t in enumerate(["Amplifiers", "Diodes"]):
        await surreal_db.query("CREATE course_topic CONTENT { course_code: $c, topic_name: $t, order_index: $i, "
                               "subtopics: [], prerequisites: [], learning_objectives: [] }",
                               {"c": CC, "t": t, "i": i})
    await TopicPrerequisiteGraph().add_prerequisite(CC, "Diodes", "Amplifiers")
    plan = await build_study_plan(SID, CC, ["Amplifiers", "Diodes"])
    assert [p["topic"] for p in plan] == ["Diodes", "Amplifiers"]

    assert await build_study_plan(SID, CC, []) == []


@pytest.mark.asyncio
async def test_order_and_reasons(surreal_db):
    await _state(surreal_db, "Diodes", 1, 0.9, due_days=-3.5)
    await _state(surreal_db, "Transistors", 1, 0.95)
    await _state(surreal_db, "Amplifiers", 1, 0.5)
    await _state(surreal_db, "Filters", 1, 0.9)
    await _state(surreal_db, "Filters", 3, 0.3)
    await _state(surreal_db, "Oscillators", 1, 0.95)
    await _state(surreal_db, "Removed topic", 1, 0.2, due_days=-9)
    log = [("q1", False), ("q2", False), ("q2", True)]  # q2 was put right afterwards
    for item, right in log:
        await surreal_db.query("CREATE question_log SET student_id = $sid, course_code = $cc, topic_id = 'Oscillators', bloom_level = 1, "
                               "is_correct = $right, source = 'quiz', item_id = $item", {"sid": SID, "cc": CC, "right": right, "item": item})

    plan = await build_study_plan(SID, CC, TOPICS)
    assert [(p["type"], p["topic"], p["action"]) for p in plan] == [
        ("review", "Diodes", "quiz"), ("learn", "Amplifiers", "quiz"), ("learn", "Filters", "quiz"),
        ("mistakes", "Oscillators", "flashcards"),
    ]
    assert "3 days ago" in plan[0]["reason"] and plan[0]["overdue_days"] == 3.5
    assert plan[1]["reason"].startswith("You know about 50%")
    assert plan[3]["reason"] == "You got 1 question wrong on this recently."


@pytest.mark.asyncio
async def test_weakest_level(surreal_db):
    await _state(surreal_db, "Diodes", 1, 0.95, attempts=20)
    await _state(surreal_db, "Diodes", 3, 0.4, attempts=4)  # the topic as a whole is mastered
    plan = await build_study_plan(SID, CC, ["Diodes"])
    assert [(p["type"], p["topic"], p["bloom_levels"]) for p in plan] == [("level", "Diodes", [3])]
    assert "Apply" in plan[0]["reason"]


@pytest.mark.asyncio
async def test_the_tutor_hears_of_the_plan_and_of_level_gaps(surreal_db):
    ks = KnowledgeStateManager()
    engine = QueryEngine(ks)
    ctx = {"topic_names": TOPICS}
    snap = await engine.learner_snapshot(SID, CC, "Diodes", ctx)  # a new student
    assert snap["mastery"] is None and snap["focus"]["topic"] == "Diodes"

    for _ in range(4):
        await ks.update_state(SID, CC, "Diodes", 1, True)
        await ks.update_state(SID, CC, "Diodes", 2, False)
    snap = await engine.learner_snapshot(SID, CC, "Diodes", ctx)
    notes = "\n".join(learner_notes("Diodes", snap))
    assert "LEVEL GAP: on Diodes" in notes and "NEXT IN THE STUDY PLAN" in notes
    assert learner_notes("Diodes", {"gaps": [], "focus": None}) == []

    # The plan is an extra: without it the tutor still knows the student's mastery.
    with patch("app.query_engine.build_study_plan", new=AsyncMock(side_effect=RuntimeError("down"))):
        broken = await engine.learner_snapshot(SID, CC, "Diodes", ctx)
    assert broken["mastery"] == pytest.approx(snap["mastery"], abs=0.01) and broken["focus"] is None


@pytest.mark.asyncio
async def test_endpoint(surreal_db):
    from app.courses import create_course, set_enrollments
    from server import app
    await create_course(CC, "Electronics", "d", owner_email="fac@test.com")
    await set_enrollments(SID, [CC])
    users = {e: {"email": e, "role": "student", "is_active": True} for e in (SID, "other@test.com")}

    def auth(email):
        return {"Authorization": "Bearer " + create_access_token({"sub": email, "role": "student"})}

    with patch("server.get_user_cached", new=AsyncMock(side_effect=lambda e: users.get(e))), \
         patch("app.routers.analytics.build_course_context", new=AsyncMock(return_value={"topic_names": TOPICS})):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as ac:
            url = "/students/me/study-plan"
            r = await ac.get(url, params={"course_code": CC}, headers=auth(SID))
            assert r.status_code == 200 and [i["topic"] for i in r.json()["items"]] == TOPICS[:3]
            assert (await ac.get(url, params={"course_code": CC}, headers=auth("other@test.com"))).status_code == 403
            assert (await ac.get(url, headers=auth(SID))).status_code == 422
            assert (await ac.get(url, params={"course_code": CC})).status_code == 401
