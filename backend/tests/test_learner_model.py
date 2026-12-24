"""Learner model: spacing, Bloom frontier, what to practise next, and the per-student lock."""
import asyncio
import gc
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app import knowledge_state as kt
from app.adaptive import due_topics, recommend_practice
from app.knowledge_state import KnowledgeStateManager

NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)
SID, CC = "lm@test.com", "LM101"


def _practise(outcomes, state=None, gap_days=0.0, start=NOW):
    state = dict(state or {})
    for i, ok in enumerate(outcomes):
        now = start + timedelta(days=gap_days * i, seconds=i)
        fields, _ = kt.apply_observation(state, kt.Observation(ok), now)
        state.update(fields)
    return state


# ── Scheduling ──


def test_one_sitting_does_not_schedule_the_review_months_away():
    five, ten = _practise([True] * 5), _practise([True] * 10)
    assert timedelta(days=1) < five["next_review_at"] - NOW < timedelta(days=5)
    assert five["stability"] < ten["stability"] < 7


def test_spaced_success_beats_massed_success():
    assert _practise([True] * 5, gap_days=2)["stability"] > 2 * _practise([True] * 5)["stability"]


def test_repeating_a_mature_topic_the_same_day_barely_moves_it():
    assert kt.update_stability(60.0, 1.0, True) == pytest.approx(60.0, rel=0.001)
    assert kt.update_stability(60.0, kt.RECALL_TARGET, True) == pytest.approx(60 * 1.84)


@pytest.mark.parametrize("state", [
    {"stability": 1e-9, "total_attempts": 1, "p_known": 0.5, "last_reviewed_at": NOW - timedelta(days=20000)},
    {"stability": 180.0, "total_attempts": 9, "p_known": 0.999, "last_reviewed_at": NOW - timedelta(days=9)},
    {"stability": None, "total_attempts": 2, "p_known": None, "last_reviewed_at": "2026-12-01T10:00:00"},
    {"stability": 5, "total_attempts": 2, "p_known": 0.4, "last_reviewed_at": NOW + timedelta(days=3)},
    {"total_attempts": 2, "last_reviewed_at": "garbage"},
])
@pytest.mark.parametrize("ok", [True, False])
def test_updates_stay_in_bounds(state, ok):
    fields, scale = kt.apply_observation(state, kt.Observation(ok), NOW)
    assert 0 < fields["p_known"] < 1
    assert kt.S_MIN <= fields["stability"] <= kt.S_MAX and kt.F_MIN <= scale <= kt.F_MAX
    assert fields["next_review_at"] > NOW


def test_offsets_are_compared_as_instants():
    ist = datetime(2026, 12, 17, 5, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))  # == NOW
    row = {"total_attempts": 3, "p_known": 0.9, "stability": 2, "last_reviewed_at": ist.isoformat()}
    assert kt.current_mastery(row, NOW) == pytest.approx(0.9)


# ── Bloom frontier ──


@pytest.mark.parametrize("levels,expected", [
    ({}, 1), ({1: 0.9}, 2), ({1: 0.9, 2: 0.3}, 2),
    ({3: 0.9}, 4),            # untested lower levels are implied by a mastered higher one
    ({1: 0.2, 3: 0.9}, 1),    # a lower level that was practised and is weak is not
    ({3: 0.5}, 1), ({6: 0.9}, 6),
])
def test_bloom_frontier(levels, expected):
    assert kt.bloom_frontier(levels) == expected


def test_a_few_lucky_answers_do_not_imply_the_lower_levels():
    """A level that counts as mastered on fewer right answers than SKIP_MIN_CORRECT (possible for
    states saved under the older, more generous settings) says nothing about the levels below."""
    def frontier_after(n):
        state = {}
        for _ in range(n):
            state, _f = kt.apply_observation(state, kt.Observation(True), NOW)
        return kt.topic_mastery([{**state, "p_known": 0.9, "topic_id": "T", "bloom_level": 6}], NOW)["T"]["frontier_bloom"]

    assert [frontier_after(n) for n in (2, 3)] == [1, 1]
    assert frontier_after(kt.SKIP_MIN_CORRECT) == 6


# ── Next practice ──


def _row(topic, level, p=0.95, due=False, stability=100.0):
    return {"topic_id": topic, "bloom_level": level, "p_known": p, "total_attempts": 4, "stability": stability,
            "last_reviewed_at": datetime.now(timezone.utc),
            "next_review_at": datetime.now(timezone.utc) + timedelta(days=-1 if due else 30)}


class _States:
    def __init__(self, rows):
        self.rows = rows

    async def get_student_course_states(self, *_):
        return self.rows

    async def get_forget_scale(self, *_):
        return 1.0


async def _recommend(rows, syllabus):
    async def no_graph(self, course_code):
        return {}
    with patch("app.learning_path.TopicPrerequisiteGraph.get_graph", new=no_graph):
        return await recommend_practice(SID, CC, syllabus, _States(rows))


@pytest.mark.asyncio
async def test_due_review_asks_at_the_due_level():
    """Mastered up to level 4 with level 1 due: a quiz at 4-6 only would leave it due forever."""
    rows = [_row("A", 1, due=True), _row("A", 2), _row("A", 3), _row("A", 4)]
    rec = await _recommend(rows, ["A"])
    assert rec["reason"] == "spaced_review_due" and rec["bloom_levels"] == [1, 5]


def test_due_topics_lists_every_due_level():
    rows = [_row("A", 3, p=0.8, due=True), _row("A", 1, due=True), _row("A", 2)]
    [due] = due_topics(rows, datetime.now(timezone.utc))
    assert due["bloom_level"] == 3 and due["bloom_levels"] == [1, 3]


@pytest.mark.asyncio
async def test_topics_no_longer_taught_are_not_recommended():
    rows = [_row("Removed", 1, p=0.2, due=True)]
    assert (await _recommend(rows, ["A", "B"]))["topic"] == "A"
    assert (await _recommend(rows, []))["topic"] == "Removed"  # no syllabus: all we know


# ── Per-student lock ──


@pytest.mark.asyncio
async def test_concurrent_updates_are_not_lost(surreal_db):
    # One manager per request, as the routers do: the lock must be shared between instances.
    await asyncio.gather(*(
        KnowledgeStateManager().update_state(SID, CC, topic, 1, ok, source="quiz")
        for ok in (True, False) * 6 for topic in ("A", "B")
    ))
    rows = await KnowledgeStateManager().get_student_course_states(SID, CC)
    assert {r["topic_id"]: (r["total_attempts"], r["correct_attempts"]) for r in rows} == {"A": (12, 6), "B": (12, 6)}
    assert len(await surreal_db.query("SELECT * FROM question_log WHERE student_id = $s", {"s": SID})) == 24


@pytest.mark.asyncio
async def test_lock_is_shared_while_in_use_and_evicted_after():
    running, peak = 0, 0

    async def critical():
        nonlocal running, peak
        lock = KnowledgeStateManager._student_lock("evict@test.com")
        async with lock:
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0)
            running -= 1

    async def newcomers():
        # Arrive in the gaps between one holder releasing and the next waiter waking up, when the
        # lock looks free but is not.
        for _ in range(30):
            await critical()

    await asyncio.gather(*(critical() for _ in range(30)), newcomers(), newcomers())
    assert peak == 1
    gc.collect()
    assert "evict@test.com" not in KnowledgeStateManager._locks


@pytest.mark.asyncio
async def test_students_do_not_block_each_other():
    async with KnowledgeStateManager._student_lock("one@test.com"):
        async with asyncio.timeout(1):
            async with KnowledgeStateManager._student_lock("two@test.com"):
                pass
