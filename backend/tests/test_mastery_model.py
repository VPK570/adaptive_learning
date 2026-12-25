"""The agreed behaviour of the learner model (#111): how strict it is, one number everywhere, recalibration."""
import random
from datetime import datetime, timedelta, timezone

import pytest

from app import knowledge_state as kt
from app.recalibrate import fit_report, recalibrate, replay

NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)
MASTERED = 0.7


def _after(answers: list[bool], source: str = "quiz") -> float:
    state: dict = {}
    for right in answers:
        fields, _ = kt.apply_observation(state, kt.Observation(right, source), NOW)
        state = {**state, **fields}
    return state["p_known"]


def _first_mastered(source: str) -> int:
    return next(n for n in range(1, 30) if _after([True] * n, source) >= MASTERED)


def test_right_answers_in_a_row_until_mastered():
    assert {s: _first_mastered(s) for s in kt.EVIDENCE} == {"quiz": 5, "assessment": 5, "flashcard": 8, "quiz_retake": 9,
                                                             "module_test": 5, "module_test_written": 4, "self_check": 11}


@pytest.mark.parametrize("right,low,high", [(0.25, 0, 0.01), (0.5, 0, 0.12), (0.8, 0.6, 0.8), (0.9, 0.88, 1)])
def test_share_of_students_mastered_after_ten_questions(right, low, high):
    rng = random.Random(1)
    n = 2000
    share = sum(_after([rng.random() < right for _ in range(10)]) >= MASTERED for _ in range(n)) / n
    assert low <= share <= high


def test_a_first_wrong_answer_never_raises_mastery():
    for source in kt.EVIDENCE:
        assert _after([False], source) < kt.P_INIT


def test_reviews_are_never_more_than_a_year_away():
    state: dict = {"stability": kt.S_MAX, "total_attempts": 40, "p_known": 0.99, "last_reviewed_at": NOW}
    fields, _ = kt.apply_observation(state, kt.Observation(True), NOW + timedelta(days=500), kt.F_MAX)
    assert fields["next_review_at"] == NOW + timedelta(days=500 + kt.MAX_REVIEW_DAYS)


def _row(topic, bloom, p, n):
    return {"topic_id": topic, "bloom_level": bloom, "p_known": p, "total_attempts": n, "stability": 50, "last_reviewed_at": NOW}


def test_aggregation():
    topics = kt.topic_mastery([
        _row("A", 1, 0.9, 9), _row("A", 2, 0.4, 1), _row("A", 0, 0.1, 50), _row("B", 1, 0.2, 90), _row("C", 0, 0.9, 5),
    ], NOW)
    assert topics["A"]["mastery"] == 0.85  # weighted by attempts, without level 0
    assert set(topics) == {"A", "B"}
    assert kt.course_mastery(topics) == 0.525  # each topic counts once, however much it was practised
    assert kt.course_mastery({}) == 0.0


@pytest.mark.asyncio
async def test_every_reader_reports_the_same_mastery(surreal_db):
    from app.analytics import get_course_mastery, get_student_course_map, get_student_stats
    from app.query_engine import QueryEngine

    ks = kt.KnowledgeStateManager()
    for topic, answers in (("A", [True] * 6), ("B", [True, False, False])):
        for right in answers:
            await ks.update_state("s@x", "KT101", topic, 1, right)
    await surreal_db.query("CREATE enrollment CONTENT { student_id: 's@x', course_code: 'KT101' }")

    expected = await get_course_mastery("s@x", "KT101")
    assert 0.3 < expected < 0.6
    assert (await get_student_course_map("s@x", "KT101"))["overall_mastery"] == pytest.approx(expected, abs=0.002)
    assert (await get_student_stats("s@x"))["courses"][0]["overall_mastery"] == pytest.approx(expected, abs=0.002)
    snap = await QueryEngine(ks).learner_snapshot("s@x", "KT101", "unknown topic", {})
    assert snap["scope"] == "course" and snap["mastery"] == pytest.approx(expected, abs=0.002)


def test_fit_report():
    assert fit_report([]) == {"answers": 0}
    good = fit_report([(0.9, True)] * 8 + [(0.1, False)] * 2)
    assert good["answers"] == 10 and good["log_loss"] < good["baseline_log_loss"]


def test_replay_matches_the_live_updates():
    rows = [{"course_code": "C", "topic_id": "T", "bloom_level": 1, "is_correct": right, "source": "quiz",
             "timestamp": NOW + timedelta(days=d)} for d, right in enumerate([True, True, False, True])]
    states, scale, predictions = replay(rows)
    state, live_scale = {}, 1.0
    for r in rows:
        fields, live_scale = kt.apply_observation(state, kt.Observation(r["is_correct"]), r["timestamp"], live_scale)
        state = fields
    assert states == {("C", "T", 1): state} and scale == live_scale and len(predictions) == 4


@pytest.mark.asyncio
async def test_recalibrate_rebuilds_states_from_the_log(surreal_db):
    ks = kt.KnowledgeStateManager()
    for _ in range(3):
        await ks.update_state("s@x", "KT101", "A", 1, True)
        await ks.update_state("s@x", "KT101", "Old", 1, True)
    right = (await ks.get_state("s@x", "KT101", "A", 1))["p_known"]
    # A was saved under more generous settings; Old has answers from before they were logged.
    await surreal_db.query("UPDATE knowledge_state SET p_known = 0.95, mastery_score = 0.95")
    await surreal_db.query("UPDATE knowledge_state SET total_attempts = 20 WHERE topic_id = 'Old'")

    report = await recalibrate()
    assert (report["rebuilt"], report["skipped"], report["mastered_before"], report["mastered_after"]) == (1, 1, 1, 0)
    assert (await ks.get_state("s@x", "KT101", "A", 1))["p_known"] == 0.95  # a report changes nothing

    assert (await recalibrate(apply=True))["applied"]
    rebuilt = await ks.get_state("s@x", "KT101", "A", 1)
    assert rebuilt["p_known"] == pytest.approx(right, abs=1e-3)
    assert rebuilt["total_attempts"] == 3 and rebuilt["next_review_at"]
    assert (await ks.get_state("s@x", "KT101", "Old", 1))["p_known"] == 0.95
