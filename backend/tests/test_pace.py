"""Slow and quick answers (#215)."""
import pytest

from app.pace import MIN_OTHERS, Timed, answer_times, labels, timed
from app.practice_items import MAX_LATENCY_MS


def answers(*times, kind="mcq", difficulty="easy", name="a"):
    return [Timed(f"{name}{i}", kind, difficulty, ms) for i, ms in enumerate(times)]


USUAL = [10_000] * MIN_OTHERS


@pytest.mark.parametrize(("ms", "label"), [
    (15_000, "slow"), (14_999, None), (10_000, None), (5_001, None), (5_000, "quick"), (1, "quick"),
])
def test_the_limits(ms, label):
    assert labels(answers(ms, *USUAL)).get("a0") == label


def test_too_few_answers_give_no_label():
    assert labels(answers(60_000, *USUAL[1:])) == {}
    assert labels([]) == {} and labels(answers(60_000)) == {}


def test_an_answer_is_not_compared_with_itself():
    # With itself the average would be 18.3 s, and 60 s only just slow; the others are what is usual.
    assert labels(answers(15_000, *USUAL)) == {"a0": "slow"}


def test_one_long_answer_does_not_make_the_others_quick():
    assert labels(answers(500_000, *USUAL)) == {"a0": "slow"}
    assert labels(answers(500_000, 4000, *USUAL)) == {"a0": "slow", "a1": "quick"}


def test_only_the_same_type_and_difficulty_count():
    others = answers(*USUAL, kind="flashcard", name="f") + answers(*USUAL, difficulty="hard", name="h") + answers(*USUAL, kind="mcq_again", name="r")
    assert labels(answers(60_000) + others) == {}
    assert labels(answers(60_000, *USUAL) + others) == {"a0": "slow"}


def test_walking_away_counts_for_nothing():
    away = [MAX_LATENCY_MS, MAX_LATENCY_MS * 50]
    got = labels(answers(*away, 15_000, *USUAL))
    assert got == {"a2": "slow"}                       # they have no label, and don't make 15 s look normal
    assert labels(answers(None, 0, 15_000, *USUAL[1:])) == {}   # and don't fill up the number of answers
    # A long answer may well take a quarter of an hour.
    long = [15 * 60_000] * MIN_OTHERS
    assert labels(answers(25 * 60_000, *long, kind="long_answer")) == {"a0": "slow"}
    assert labels(answers(30 * 60_000, *long, kind="long_answer")) == {}


def test_what_the_log_says():
    row = {"key": "k", "bloom_level": 3}
    assert timed({**row, "source": "quiz", "evidence": {"latency_ms": 5}}) == Timed("k", "mcq", "medium", 5)
    assert timed({**row, "source": "module_test", "evidence": {"type": "mcq", "latency_ms": 5}}).kind == "mcq"
    assert timed({**row, "source": "module_test_written", "evidence": {"type": "long_answer"}}) == Timed("k", "long_answer", "medium", None)
    assert timed({**row, "source": "flashcard", "evidence": {"client_latency_ms": 7}}) == Timed("k", "flashcard", "medium", 7)
    assert timed({**row, "source": "quiz_retake"}).kind == "mcq_again"
    assert timed({**row, "source": "assessment"}) is None


@pytest.mark.asyncio
async def test_all_kinds_of_answers_are_read(surreal_db):
    from app.knowledge_state import KnowledgeStateManager
    ks = KnowledgeStateManager()
    for i in range(6):
        await ks.update_state("s@x", "A101", "T", 1, True, evidence={"latency_ms": 40_000 if i == 0 else 10_000}, log_id=f"q{i}")
    await ks.update_state("s@x", "A101", "T", 1, True, source="flashcard", evidence={"client_latency_ms": 3000}, log_id="card")
    await ks.update_state("s@x", "B202", "T", 1, True, evidence={"latency_ms": 1}, log_id="other")
    got = await answer_times("s@x", "A101")
    assert len(got) == 7 and Timed("card", "flashcard", "easy", 3000) in got
    assert labels(got) == {"q0": "slow"}
