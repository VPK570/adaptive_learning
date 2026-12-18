"""Adaptive tutor policy — picks a pedagogical strategy from the learner model.

Deterministic and inspectable: the same inputs always give the same strategy, and the
decision is emitted as a structured trace (logged to query_log.trace and shown to the
student as the "thinking" line). This replaces a free-text "strategy" LLM call that
re-sent the whole context window and was not auditable.

Inputs: planner output (intent, topic, question Bloom level), topic mastery after
forgetting, evidence count, Bloom frontier, unmastered prerequisites.
"""
from dataclasses import asdict, dataclass, field
from typing import Any

from app.knowledge_state import BLOOM_LABELS, BLOOM_PROMPTS

LOW, MID, HIGH = 0.3, 0.5, 0.7
MIN_EVIDENCE = 2  # attempts before mastery is trusted

STRATEGIES: dict[str, str] = {
    "refuse_exam": (
        "The student says they are in a live exam or test. Do not help with the exam content. "
        "Kindly say you can help them study after the exam, and stop."
    ),
    "integrity_scaffold": (
        "The student is asking for a finished answer to submit. Do NOT give the final answer, full solution, "
        "or complete code. Instead: name the concept being tested, give the first step or a hint, outline "
        "the remaining steps as questions, and ask the student to attempt the next step and share it."
    ),
    "prerequisite_review": (
        "The student is weak on prerequisites. First briefly review the prerequisite idea(s) listed below in "
        "plain language, connect them to the question, then give a short explanation of the question itself. "
        "End with one easy check question."
    ),
    "worked_example": (
        "The student has low mastery. Explain the idea simply, then walk through a worked example of a SIMILAR "
        "(not identical) problem step by step. End by asking the student to try their own problem the same way."
    ),
    "scaffolded_explanation": (
        "The student is still building understanding. Explain in small numbered steps with one concrete example. "
        "End with one check question at the target Bloom level."
    ),
    "socratic": (
        "The student has moderate mastery. Lead with 1-2 guiding questions or hints that let them reach the "
        "answer, then give a concise explanation they can check their reasoning against."
    ),
    "challenge": (
        "The student has strong mastery. Answer concisely, then push one level higher: ask a question at the "
        "target Bloom level that requires them to extend, compare, or critique the idea."
    ),
    "explain_then_check": (
        "There is little evidence about this student's mastery yet. Give a clear, well-structured explanation, "
        "then end with ONE short check question so we can gauge understanding."
    ),
    "conversational": (
        "This is a greeting or a follow-up about the previous answer. Respond briefly and naturally, "
        "re-explaining more simply if asked."
    ),
}


@dataclass
class PolicyDecision:
    strategy: str
    target_bloom: int
    reason: str
    mastery: float | None
    evidence: int
    frontier_bloom: int
    question_bloom: int
    intent: str
    topic: str
    prerequisites_weak: list[str] = field(default_factory=list)
    avoided: list[str] = field(default_factory=list)
    buffer_output: bool = False   # hold the answer until output guardrails have run

    def trace(self) -> dict[str, Any]:
        return asdict(self)

    def thinking_text(self) -> str:
        lvl = BLOOM_LABELS.get(self.target_bloom, str(self.target_bloom))
        m = "unknown" if self.mastery is None else f"{self.mastery:.0%}"
        return f"Topic: {self.topic} · mastery {m} · approach: {self.strategy.replace('_', ' ')} · target level: {lvl}"


def decide(
    intent: str,
    topic: str,
    question_bloom: int,
    mastery: float | None,
    evidence: int,
    frontier_bloom: int,
    weak_prereqs: list[str] | None = None,
) -> PolicyDecision:
    weak_prereqs = weak_prereqs or []
    question_bloom = max(1, min(6, int(question_bloom or 2)))
    frontier_bloom = max(1, min(6, int(frontier_bloom or 1)))
    trusted = mastery is not None and evidence >= MIN_EVIDENCE
    avoided: list[str] = []

    def mk(strategy: str, target: int, reason: str, buffer: bool = False) -> PolicyDecision:
        return PolicyDecision(
            strategy=strategy, target_bloom=max(1, min(6, target)), reason=reason,
            mastery=None if mastery is None else round(mastery, 3), evidence=evidence,
            frontier_bloom=frontier_bloom, question_bloom=question_bloom, intent=intent,
            topic=topic, prerequisites_weak=weak_prereqs, avoided=avoided, buffer_output=buffer,
        )

    if intent == "exam_help":
        avoided.append("any exam content")
        return mk("refuse_exam", question_bloom, "student reports a live exam", buffer=True)
    if intent == "answer_seeking":
        avoided.append("direct_answer (integrity)")
        return mk("integrity_scaffold", question_bloom, "request is for a submittable answer", buffer=True)
    if intent == "meta":
        return mk("conversational", question_bloom, "greeting or follow-up")

    buffer = intent == "problem_help"  # worked problems are where answers leak
    if not trusted:
        return mk("explain_then_check", question_bloom,
                  f"only {evidence} graded attempt(s) on this topic; gather evidence", buffer)
    if mastery < LOW and weak_prereqs:
        avoided.append("socratic (too little foundation)")
        return mk("prerequisite_review", min(question_bloom, frontier_bloom),
                  f"mastery {mastery:.2f} < {LOW} and weak prerequisites", buffer)
    if mastery < LOW:
        avoided.append("socratic (too little foundation)")
        return mk("worked_example", min(question_bloom, frontier_bloom), f"mastery {mastery:.2f} < {LOW}", buffer)
    if mastery < MID:
        return mk("scaffolded_explanation", min(max(question_bloom, frontier_bloom), question_bloom + 1),
                  f"mastery {mastery:.2f} in [{LOW}, {MID})", buffer)
    if mastery < HIGH:
        avoided.append("worked_example (student can reason it out)")
        return mk("socratic", max(question_bloom, frontier_bloom), f"mastery {mastery:.2f} in [{MID}, {HIGH})", buffer)
    avoided.append("worked_example (already mastered)")
    return mk("challenge", max(question_bloom + 1, frontier_bloom), f"mastery {mastery:.2f} >= {HIGH}", buffer)


def strategy_prompt(d: PolicyDecision) -> str:
    parts = [f"TEACHING STRATEGY ({d.strategy}): {STRATEGIES[d.strategy]}"]
    if d.prerequisites_weak:
        parts.append("Prerequisites to review: " + ", ".join(d.prerequisites_weak[:3]))
    label = BLOOM_LABELS.get(d.target_bloom, "")
    parts.append(f"TARGET BLOOM LEVEL: {label}. {BLOOM_PROMPTS.get(d.target_bloom, '')}")
    return "\n".join(parts)
