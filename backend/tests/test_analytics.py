"""Analytics: aggregates, streaks, course scoping, anonymity."""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.analytics import _compute_streak, _day, _topic_hits
from app.metrics import _MAX_PATHS, Metrics
from tests.test_learning_data import COURSE, STUDENT, api_client, enroll

TODAY = date(2026, 12, 17)


def _ago(*days):
    return [TODAY - timedelta(days=d) for d in days]


@pytest.mark.parametrize("days,expected", [
    ([], 0), (_ago(0), 1), (_ago(1, 2, 2, 3), 3), (_ago(0, 2), 1),
    (_ago(2, 3, 4), 0),  # broken: the last activity was before yesterday
])
def test_streak_is_current(days, expected):
    assert _compute_streak(days, TODAY) == expected


def test_days_are_utc():
    ist = timezone(timedelta(hours=5, minutes=30))
    assert _day(datetime(2026, 12, 17, 4, 0, tzinfo=ist)) == "2026-12-16"
    assert _day("2026-12-17T23:59:59Z") == "2026-12-17"
    assert _day(None) is None


def test_topic_hits_match_whole_phrases_and_planner_topics():
    logs = [{"question": "What is recursion?", "topic": "general"}, {"question": "Is C fast?"},
            {"question": "how do i start", "topic": "Recursion"}, {"question": "What is recursion?"}]
    assert _topic_hits(["C", "Recursion", "C++ (basics)", ""], logs) == {
        "C": 1, "Recursion": 3, "C++ (basics)": 0, "": 0}


def test_metrics_path_counter_is_bounded_and_percentiles_are_nearest_rank():
    m = Metrics()
    for i in range(_MAX_PATHS + 50):
        m.record("GET", f"/scan{i}", 404, 1.0)
    assert len(m.by_path) == _MAX_PATHS + 1 and m.by_path["other"] == 50
    m = Metrics()
    for ms in range(1, 21):
        m.record("GET", "/x", 200, float(ms))
    assert m.snapshot()["latency_ms"] == {"avg": 10.5, "p50": 10.0, "p95": 19.0}


async def _log(db, question, email=STUDENT, course=COURSE, topic=None, days_ago=0):
    await db.query(
        "CREATE query_log CONTENT { user_id: $u, course_code: $c, question: $q, response_preview: 'r', "
        "cited_sources: [], topic: $t, timestamp: $ts, trace: { big: 'x' } }",
        {"u": email, "c": course, "q": question, "t": topic or "general",
         "ts": datetime.now(timezone.utc) - timedelta(days=days_ago)},
    )


async def _state(db, topic, level, p, attempts, email=STUDENT, course=COURSE):
    await db.query("CREATE knowledge_state CONTENT $d", {"d": {
        "student_id": email, "course_code": course, "topic_id": topic, "bloom_level": level, "p_known": p,
        "mastery_score": p, "confidence": 0.5, "stability": 180.0, "total_attempts": attempts,
        "correct_attempts": attempts, "streak": 0, "last_reviewed_at": datetime.now(timezone.utc),
        "next_review_at": datetime.now(timezone.utc) + timedelta(days=9)}})


@pytest.mark.asyncio
async def test_bloom_mastery_covers_all_topics(surreal_db):
    """It used to keep whichever topic's row came last for each level."""
    await enroll()
    await _state(surreal_db, "A", 1, 0.9, 3)
    await _state(surreal_db, "B", 1, 0.5, 1)
    await _state(surreal_db, "A", 2, 0.4, 2)
    async with api_client() as ac:
        body = (await ac.get("/analytics/me", params={"course_code": COURSE})).json()
    assert body["bloom_mastery"] == {"1": pytest.approx(0.8, abs=0.002), "2": pytest.approx(0.4, abs=0.002)}
    assert body["weak_topics"] == ["B"]


@pytest.mark.asyncio
async def test_student_stats_per_course_without_a_query_per_course(surreal_db):
    from app.analytics import get_student_stats
    from app.db import SurrealPool

    codes = [f"ST10{i}" for i in range(4)]
    from app.courses import create_course, set_enrollments
    for cc in codes:
        await create_course(cc, cc, "", owner_email="faculty@test.com")
    await set_enrollments(STUDENT, codes, assigned_by="admin@test.com")
    await _state(surreal_db, "A", 1, 0.9, 3, course=codes[0])
    await _state(surreal_db, "A", 1, 0.2, 3, course="LEFT101")  # no longer enrolled
    for cc in (codes[0], codes[0], codes[1]):
        await surreal_db.query("CREATE quiz CONTENT { user_id: $u, course_code: $c, topic: 'A', bloom_levels: [], "
                               "questions: [], score: 0, total: 0 }", {"u": STUDENT, "c": cc})
    for d in (1, 2, 5):
        await _log(surreal_db, "q", course=codes[0], days_ago=d)
    calls = []
    real = SurrealPool.call

    async def counted(self, method, *args, **kwargs):
        calls.append(args)
        return await real(self, method, *args, **kwargs)

    with patch.object(SurrealPool, "call", new=counted):
        stats = await get_student_stats(STUDENT)
    by_code = {c["course_code"]: c for c in stats["courses"]}
    assert set(by_code) == set(codes)
    assert by_code[codes[0]] == {"course_code": codes[0], "overall_mastery": pytest.approx(0.9, abs=0.002),
                                 "quizzes_taken": 2}
    assert by_code[codes[3]]["overall_mastery"] == 0.0
    assert (stats["total_quizzes"], stats["current_streak"], stats["active_days"]) == (3, 2, 3)
    assert len(calls) <= 6


@pytest.mark.asyncio
async def test_student_with_no_data(surreal_db):
    await enroll()
    async with api_client() as ac:
        stats = (await ac.get("/students/me/stats")).json()
        mine = await ac.get("/analytics/me", params={"course_code": COURSE})
        course_map = await ac.get(f"/courses/{COURSE}/student-map")
    assert (stats["total_quizzes"], stats["current_streak"], stats["active_days"]) == (0, 0, 0)
    assert mine.status_code == 200 and mine.json()["bloom_mastery"] == {}
    assert course_map.status_code == 200 and course_map.json()["overall_mastery"] == 0.0


@pytest.mark.asyncio
async def test_faculty_analytics_are_scoped_and_anonymous(surreal_db):
    from app.topics import store_course_topics

    await enroll()
    await store_course_topics(COURSE, [{"topic_name": "Stacks"}, {"topic_name": "Queues"}])
    for i in range(3):
        await _log(surreal_db, f"explain stacks {i}")
    await _log(surreal_db, "other course", course="OTHER1")
    async with api_client("faculty@test.com", "faculty") as ac:
        replies = {path: await ac.get(path, params={"course_code": COURSE})
                   for path in ("/analytics", "/questions", "/analytics/unanswered", f"/analytics/report/{COURSE}")}
        foreign = await ac.get("/analytics", params={"course_code": "OTHER1"})
    for path, resp in replies.items():
        assert resp.status_code == 200, path
        for leak in (STUDENT, "user_id", "trace", "other course"):
            assert leak not in resp.text, (path, leak)
    body = replies["/analytics"].json()
    # asked about more than once and still without materials: the most pressing gap, once dropped
    assert body["weak_topics"] == ["Stacks"] and body["suggested_revision"] == ["Queues"]
    assert sum(body["questions_per_day"].values()) == 3
    assert foreign.status_code in (403, 404)


@pytest.mark.asyncio
async def test_students_cannot_read_course_analytics(surreal_db):
    await enroll()
    async with api_client() as ac:
        for path in ("/analytics", "/questions", "/analytics/unanswered", "/analytics/coverage",
                     f"/analytics/report/{COURSE}"):
            assert (await ac.get(path, params={"course_code": COURSE})).status_code == 403


@pytest.mark.asyncio
async def test_question_lists_are_limited_to_the_newest(surreal_db):
    from app import analytics

    assert analytics.get_all_questions.__defaults__ == analytics.get_unanswered_questions.__defaults__ == (500,)
    for i in range(4):
        await _log(surreal_db, f"q{i}", days_ago=i)
    await surreal_db.query("UPDATE query_log SET out_of_scope = true")
    for fetch in (analytics.get_all_questions, analytics.get_unanswered_questions):
        assert [r["question"] for r in await fetch(COURSE, limit=2)] == ["q0", "q1"]
        assert len(await fetch(COURSE, limit=None)) == 4
