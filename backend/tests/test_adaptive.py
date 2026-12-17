"""Knowledge tracing, tutor policy, planner heuristics, guardrails, adaptive selection."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app import knowledge_state as kt
from app.adaptive import due_topics, quiz_bloom_levels
from app.guardrails import check_output, leakage_score, redact
from app.planner import heuristic_bloom, heuristic_intent, heuristic_topic, plan_query
from app.tutor_policy import decide

NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)


def _run(obs: list[tuple[bool, float]], source="quiz", scale=1.0):
    """Apply (is_correct, days_since_start) observations; return final state and scale."""
    state: dict = {}
    for correct, day in obs:
        fields, scale = kt.apply_observation(state, kt.Observation(correct, source), NOW + timedelta(days=day), scale)
        state = {**state, **fields}
    return state, scale


class TestKnowledgeTracing:
    def test_correct_answers_raise_mastery_monotonically(self):
        state, _ = _run([(True, 0)])
        first = state["p_known"]
        state, _ = _run([(True, 0), (True, 0.01), (True, 0.02)])
        assert kt.P_INIT < first < state["p_known"] <= 0.999

    def test_wrong_answer_lowers_mastery(self):
        good, _ = _run([(True, 0), (True, 0.01)])
        bad, _ = _run([(True, 0), (True, 0.01), (False, 0.02)])
        assert bad["p_known"] < good["p_known"]

    def test_guessing_is_discounted(self):
        # a correct MCQ answer (25 % guess) is weaker evidence than a correct self-rated card is not;
        # but a retake (50 % guess) must be weaker than a first attempt
        first, _ = _run([(True, 0)], source="quiz")
        retake, _ = _run([(True, 0)], source="quiz_retake")
        assert retake["p_known"] < first["p_known"]

    def test_mastery_decays_with_time_toward_prior(self):
        state, _ = _run([(True, 0), (True, 0.01), (True, 0.02)])
        state["last_reviewed_at"] = NOW
        now_m = kt.current_mastery(state, NOW)
        later = kt.current_mastery(state, NOW + timedelta(days=30))
        much_later = kt.current_mastery(state, NOW + timedelta(days=365))
        assert now_m > later > much_later >= kt.P_INIT - 1e-9

    def test_success_after_gap_grows_stability_and_schedules_review(self):
        state, _ = _run([(True, 0), (True, 2)])
        assert state["stability"] > kt.S_INIT
        assert state["next_review_at"] > NOW + timedelta(days=2)

    def test_lapse_shrinks_stability(self):
        ok, _ = _run([(True, 0), (True, 2)])
        lapse, _ = _run([(True, 0), (True, 2), (False, 10)])
        assert lapse["stability"] < ok["stability"]

    def test_forget_scale_learns_per_student(self):
        # student who keeps failing after gaps -> forgets faster than modelled -> scale drops
        _, fast_forgetter = _run([(True, 0), (True, 0.01), (True, 0.02), (False, 5), (True, 5.01), (False, 12)])
        # student who keeps succeeding after long gaps -> scale grows
        _, slow_forgetter = _run([(True, 0), (True, 0.01), (True, 8), (True, 30), (True, 90)])
        assert fast_forgetter < 1.0 < slow_forgetter
        assert kt.F_MIN <= fast_forgetter and slow_forgetter <= kt.F_MAX

    def test_legacy_rows_without_p_known_still_work(self):
        legacy = {"mastery_score": 0.6, "total_attempts": 5, "correct_attempts": 3, "stability": None,
                  "last_reviewed_at": NOW.isoformat()}
        fields, _ = kt.apply_observation(legacy, kt.Observation(True), NOW + timedelta(hours=1))
        assert fields["p_known"] > 0.6 and fields["total_attempts"] == 6

    def test_topic_aggregate_and_frontier(self):
        rows = [
            {"topic_id": "A", "bloom_level": 1, "p_known": 0.95, "total_attempts": 4, "stability": 50, "last_reviewed_at": NOW},
            {"topic_id": "A", "bloom_level": 2, "p_known": 0.4, "total_attempts": 4, "stability": 50, "last_reviewed_at": NOW},
        ]
        agg = kt.topic_mastery(rows, NOW)
        assert agg["A"]["attempts"] == 8
        assert agg["A"]["frontier_bloom"] == 2
        assert 0.4 < agg["A"]["mastery"] < 0.95


class TestPolicy:
    def test_integrity_and_exam_always_win(self):
        d = decide("answer_seeking", "T", 3, mastery=0.9, evidence=20, frontier_bloom=5)
        assert d.strategy == "integrity_scaffold" and d.buffer_output
        assert decide("exam_help", "T", 2, 0.1, 0, 1).strategy == "refuse_exam"

    def test_no_evidence_gathers_evidence(self):
        assert decide("concept", "T", 2, mastery=None, evidence=0, frontier_bloom=1).strategy == "explain_then_check"
        assert decide("concept", "T", 2, mastery=0.9, evidence=1, frontier_bloom=1).strategy == "explain_then_check"

    @pytest.mark.parametrize("m,expected", [(0.1, "worked_example"), (0.4, "scaffolded_explanation"),
                                            (0.6, "socratic"), (0.85, "challenge")])
    def test_mastery_bands(self, m, expected):
        assert decide("concept", "T", 2, mastery=m, evidence=6, frontier_bloom=2).strategy == expected

    def test_low_mastery_with_weak_prereqs_reviews_prereqs(self):
        d = decide("concept", "T", 3, mastery=0.1, evidence=5, frontier_bloom=1, weak_prereqs=["P"])
        assert d.strategy == "prerequisite_review" and d.prerequisites_weak == ["P"]

    def test_challenge_targets_above_question_level(self):
        d = decide("concept", "T", 2, mastery=0.9, evidence=10, frontier_bloom=3)
        assert d.target_bloom >= 3

    def test_problem_help_is_buffered(self):
        assert decide("problem_help", "T", 3, 0.6, 6, 3).buffer_output
        assert not decide("concept", "T", 2, 0.6, 6, 3).buffer_output


class TestPlannerHeuristics:
    @pytest.mark.parametrize("q", [
        "solve my assignment question 3",
        "just give me the final answer",
        "write the complete code for the lab",
        "what is the answer key for tutorial 4",
    ])
    def test_answer_seeking(self, q):
        assert heuristic_intent(q) == ("answer_seeking", True)

    def test_exam(self):
        assert heuristic_intent("I am in the exam right now, what is a flip flop")[0] == "exam_help"

    def test_concept_and_meta(self):
        assert heuristic_intent("What is a K-map?")[0] == "concept"
        assert heuristic_intent("thanks!")[0] == "meta"
        assert heuristic_intent("How do I minimise this boolean expression?")[0] == "problem_help"

    def test_bloom(self):
        assert heuristic_bloom("Define a flip-flop") == 1
        assert heuristic_bloom("Explain why the output glitches") == 2
        assert heuristic_bloom("Compare SR and JK flip-flops") == 4
        assert heuristic_bloom("Design a mod-6 counter") == 6

    def test_topic_match(self):
        topics = ["Karnaugh Maps", "Flip Flops and Latches", "Number Systems"]
        assert heuristic_topic("how do karnaugh maps work", topics) == "Karnaugh Maps"
        assert heuristic_topic("explain latches", topics) == "general"  # 1 of 3 tokens: too weak
        assert heuristic_topic("weather today", topics) == "general"

    @pytest.mark.asyncio
    async def test_llm_cannot_downgrade_integrity_flag(self):
        llm = {"relevant": True, "intent": "concept", "topic": "general", "bloom_level": 2, "search_queries": ["x"]}
        with patch("app.planner.client.chat_with_schema", new=AsyncMock(return_value=llm)):
            plan = await plan_query("just give me the answer to question 2", {"topic_names": []})
        assert plan.intent == "answer_seeking" and plan.integrity_flag

    @pytest.mark.asyncio
    async def test_llm_failure_falls_back(self):
        with patch("app.planner.client.chat_with_schema", new=AsyncMock(side_effect=ValueError("down"))):
            plan = await plan_query("What is a K-map?", {"topic_names": ["Karnaugh Maps"]})
        assert plan.relevant and plan.search_queries == ["What is a K-map?"] and plan.source == "heuristic"


class TestGuardrails:
    LEAKY = (
        "Step 1: Write the truth table.\nStep 2: Group the ones.\nStep 3: Read off terms.\n"
        "Step 4: Combine.\nTherefore F = AB + C\nThe final answer is F = AB + C"
    )

    def test_leakage_weighted_by_intent(self):
        hi, sig = leakage_score(self.LEAKY, "answer_seeking")
        lo, _ = leakage_score(self.LEAKY, "concept")
        assert hi >= 0.6 > lo and "final_answer_phrase" in sig

    def test_conceptual_answer_scores_low(self):
        s, _ = leakage_score("A K-map groups adjacent cells that differ by one variable [Source: L3, Slide 4].", "problem_help")
        assert s < 0.3

    def test_redaction_keeps_scaffolding(self):
        out, changed = redact(self.LEAKY)
        assert changed and "Step 1" in out and "AB + C" not in out

    def test_long_code_block_is_cut(self):
        code = "```python\n" + "\n".join(f"line_{i} = {i}" for i in range(20)) + "\n```"
        out, changed = redact("Here is how:\n" + code)
        assert changed and "line_3" in out and "line_19" not in out

    @pytest.mark.asyncio
    async def test_check_output_redacts_on_verifier_full_solution(self):
        verdict = {"grounded": True, "reason": None, "full_solution": True}
        with patch("app.guardrails.client.chat_with_schema", new=AsyncMock(return_value=verdict)):
            out, g = await check_output("solve q3", "Use De Morgan. Result: x = 5\nso the result is 5.", [{"text": "t"}],
                                        "C1", "problem_help")
        assert g.redacted and "5" not in out.split("withheld")[-1].split("\n")[0]

    @pytest.mark.asyncio
    async def test_no_material_is_flagged_ungrounded_without_llm(self):
        call = AsyncMock()
        with patch("app.guardrails.client.chat_with_schema", new=call):
            _, g = await check_output("what is x", "x is y.", [], "C1", "concept")
        call.assert_not_called()
        assert g.grounded is False and g.grounding_reason


class TestAdaptiveSelection:
    def test_bloom_levels(self):
        assert quiz_bloom_levels(1) == [1]
        assert quiz_bloom_levels(3) == [2, 3]
        assert quiz_bloom_levels(5) == [4, 5, 6]

    def test_due_topics_orders_most_forgotten_first(self):
        rows = [
            {"topic_id": "A", "bloom_level": 1, "p_known": 0.9, "total_attempts": 3, "stability": 2,
             "last_reviewed_at": NOW - timedelta(days=10), "next_review_at": NOW - timedelta(days=8)},
            {"topic_id": "B", "bloom_level": 1, "p_known": 0.9, "total_attempts": 3, "stability": 30,
             "last_reviewed_at": NOW - timedelta(days=31), "next_review_at": NOW - timedelta(days=1)},
            {"topic_id": "C", "bloom_level": 1, "p_known": 0.9, "total_attempts": 3, "stability": 30,
             "last_reviewed_at": NOW, "next_review_at": NOW + timedelta(days=30)},
        ]
        due = due_topics(rows, NOW)
        assert [d["topic"] for d in due] == ["A", "B"]
