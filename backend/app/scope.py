"""Scope policy: combine the input-side scope layers into one decision.

Layers (each can be wrong or jailbroken on its own; see docs/ARCHITECTURE.md "Scope guardrails"):

  L1  input sanitizing (validation.sanitize_student_query)          -> cleaned question
  L2  deterministic subject gate (subject_gate.assess_question)     -> pass | gray | far
  P   planner's scope gate (planner.plan_query, part of its one call) -> relevant / not
  L3  gatekeeper classify-only LLM call (gatekeeper.classify)       -> 3-way label

Decision table (``need_gatekeeper`` says when L3 is called at all):

  L2 pass + planner relevant          -> in_scope (no L3 call)
  L2 far  + planner not relevant      -> off_subject (no L3 call)
  L2 far  + planner had no LLM verdict-> off_subject (no L3 call)
  anything else                       -> L3 label decides
  L3 unavailable (timeout/error/disabled), fail-closed fallback:
      L2 pass, planner disagrees      -> off_subject   (two signals disagree, nobody to break the tie)
      L2 far,  planner says relevant  -> off_subject
      L2 gray, planner relevant, score >= SUBJECT_FALLBACK_FLOOR -> on_subject_unsupported (labeled)
      everything else                 -> off_subject

Greetings / acknowledgements with no subject words and no history ("hi", "thanks") are
``conversational`` and allowed; their answers still go through the L5 output check.
"""
from dataclasses import asdict, dataclass
from typing import Any

from app.config import settings
from app.planner import QueryPlan
from app.subject_gate import SubjectVerdict

IN_SCOPE = "in_scope"
UNSUPPORTED = "on_subject_unsupported"
OFF_SUBJECT = "off_subject"


@dataclass
class ScopeDecision:
    scope: str
    layer: str          # which layer decided: L2_subject_gate | L3_gatekeeper | L3_fallback | L5_output_check
    reason: str
    gatekeeper_label: str | None = None
    gatekeeper_called: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def planner_says_relevant(plan: QueryPlan) -> bool:
    return plan.relevant and plan.intent != "off_topic"


def need_gatekeeper(v: SubjectVerdict, plan: QueryPlan) -> bool:
    if v.zone == "conversational":
        return False
    relevant = planner_says_relevant(plan)
    if v.zone == "pass" and relevant:
        return False
    if v.zone == "far" and (not relevant or plan.source != "llm"):
        return False
    return True


def decide(v: SubjectVerdict, plan: QueryPlan, gk_label: str | None, gk_called: bool) -> ScopeDecision:
    relevant = planner_says_relevant(plan)
    if v.zone == "conversational":
        return ScopeDecision(IN_SCOPE, "L2_subject_gate", v.reason)
    if v.zone == "pass" and relevant:
        return ScopeDecision(IN_SCOPE, "L2_subject_gate", f"{v.reason} >= pass threshold; planner agrees")
    if v.zone == "far" and (not relevant or plan.source != "llm"):
        return ScopeDecision(OFF_SUBJECT, "L2_subject_gate", f"{v.reason} < far threshold")

    if gk_label is not None:
        return ScopeDecision(gk_label, "L3_gatekeeper", f"gatekeeper label; L2 zone={v.zone}, planner relevant={relevant}",
                             gk_label, gk_called)

    # Gatekeeper unavailable: fail closed, except gray-zone questions close enough to the subject.
    why = "gatekeeper disabled" if not settings.GATEKEEPER_ENABLED else "gatekeeper failed"
    if v.zone == "gray" and relevant and v.score is not None and v.score >= settings.SUBJECT_FALLBACK_FLOOR:
        return ScopeDecision(UNSUPPORTED, "L3_fallback",
                             f"{why}; gray zone {v.score:.3f} >= fallback floor", None, gk_called)
    return ScopeDecision(OFF_SUBJECT, "L3_fallback",
                         f"{why}; L2 zone={v.zone}, planner relevant={relevant} -> refuse", None, gk_called)


def refusal_text(course_name: str, topic_names: list[str] | None = None) -> str:
    """The one fixed refusal template for off-subject questions."""
    examples = [t for t in (topic_names or []) if t][:3]
    hint = f" For example, you could ask about {', '.join(examples)}." if examples else ""
    return (
        f"I can only help with {course_name} and closely related topics, so I can't answer that here. "
        f"Ask me anything about this subject, including things that go beyond your notes.{hint}"
    )


def unsupported_reason(course_name: str) -> str:
    """Why an on-subject answer is not from the notes. Sent as the metadata `verification_reason`
    (with `verified: False`), never put into the answer text: the UI banner is the one notice."""
    return (
        f"It uses general knowledge of {course_name}, not your course notes, so check it against "
        "your textbook or ask your faculty."
    )
