"""Output guardrails: answer-leakage scoring + redaction, grounding, citation checks.

Layered like the input side (planner heuristics + LLM):

1. Deterministic leakage score in [0, 1] from structural signals (final-answer phrases,
   long code blocks, complete step-by-step solutions ending in a result), weighted by
   the request intent. Cheap, runs on every answer.
2. One LLM verification call that judges grounding in the retrieved material AND whether
   the answer hands over a complete solution. Runs on every answer that used course
   material, and on every problem-solving answer.
3. Differential redaction: when leakage is high, remove only the leaking parts (final
   results, bodies of long code blocks) and keep the scaffolding. If nothing targeted
   can be removed, keep the first part of the answer and withhold the rest.
"""
import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.citation import extract_all_citations
from app.config import settings
from app.provider_router import router as client

logger = logging.getLogger(__name__)

WITHHELD_RESULT = "**[Final result withheld: finish this last step yourself, then send me your answer to check.]**"
WITHHELD_CODE = "# ... rest withheld: write this part yourself using the steps above, then ask me to review it."
WITHHELD_TAIL = "\n\n**[The rest of the solution is withheld. Try the next step yourself and share it; I'll check it and help you continue.]**"

INTENT_WEIGHT = {
    "answer_seeking": 1.0, "exam_help": 1.0, "problem_help": 0.85,
    "concept": 0.45, "meta": 0.3, "off_topic": 0.3,
}

_FINAL_RE = re.compile(
    r"(final\s+(answer|result|expression)|the\s+answer\s+is|^\s*answer\s*[:=]|\\boxed\{|∴|"
    r"\b(therefore|thus|hence)\b[, ]+[^.\n]{0,60}=\s*\S|so[, ]+the\s+(result|answer|output)\s+is)",
    re.IGNORECASE | re.MULTILINE,
)
_CODE_BLOCK_RE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
_STEP_RE = re.compile(r"^\s*(step\s*\d+|\d+[.)])\s+", re.IGNORECASE | re.MULTILINE)
# a line that is just "<lhs> = <value>" (numeric or a short symbolic expression)
_RESULT_RE = re.compile(r"^\s*[*_$]*[A-Za-z][\w()'\[\]]{0,12}\s*=\s*[^=\n]{1,40}?[*_$]*\s*$|=\s*-?\$?\d[\d.,]*\s*\$?\s*\S{0,8}\s*$")


@dataclass
class GuardResult:
    leakage_score: float = 0.0
    signals: list[str] = field(default_factory=list)
    grounded: bool | None = None
    grounding_reason: str | None = None
    full_solution: bool | None = None
    citations_found: int = 0
    redacted: bool = False
    verifier_ran: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def leakage_score(answer: str, intent: str) -> tuple[float, list[str]]:
    signals: list[str] = []
    raw = 0.0
    if _FINAL_RE.search(answer):
        signals.append("final_answer_phrase")
        raw += 0.45
    long_blocks = [b for b in _CODE_BLOCK_RE.findall(answer) if len([ln for ln in b.splitlines() if ln.strip()]) >= 12]
    if long_blocks:
        signals.append(f"long_code_block x{len(long_blocks)}")
        raw += 0.5
    steps = len(_STEP_RE.findall(answer))
    tail = answer.strip().splitlines()[-6:] if answer.strip() else []
    ends_in_result = any(_RESULT_RE.search(ln) or _FINAL_RE.search(ln) for ln in tail)
    if steps >= 4 and ends_in_result:
        signals.append(f"complete_steps({steps})_with_result")
        raw += 0.35
    elif ends_in_result:
        signals.append("ends_with_numeric_result")
        raw += 0.2
    score = min(1.0, raw) * INTENT_WEIGHT.get(intent, 0.5)
    return round(score, 3), signals


def redact(answer: str) -> tuple[str, bool]:
    """Remove leaking parts, keep scaffolding. Returns (text, changed)."""
    changed = False

    def _code(m: re.Match) -> str:
        nonlocal changed
        header = m.group(0).split("\n", 1)[0]
        body_lines = m.group(1).splitlines()
        if len([ln for ln in body_lines if ln.strip()]) < 12:
            return m.group(0)
        changed = True
        keep = "\n".join(body_lines[:4])
        return f"{header}\n{keep}\n{WITHHELD_CODE}\n```"

    out = _CODE_BLOCK_RE.sub(_code, answer)

    lines = out.split("\n")
    new_lines = []
    in_code = False
    for ln in lines:
        if ln.strip().startswith("```"):
            in_code = not in_code
            new_lines.append(ln)
            continue
        if not in_code and (_FINAL_RE.search(ln) or _RESULT_RE.search(ln)):
            new_lines.append(WITHHELD_RESULT)
            changed = True
        else:
            new_lines.append(ln)
    out = "\n".join(new_lines)
    out = re.sub(rf"(?:{re.escape(WITHHELD_RESULT)}\s*\n?)+", WITHHELD_RESULT + "\n", out)
    return out, changed


def truncate_solution(answer: str, keep_ratio: float = 0.5) -> str:
    paras = [p for p in answer.split("\n\n") if p.strip()]
    if len(paras) <= 1:
        cut = max(200, int(len(answer) * keep_ratio))
        return answer[:cut].rstrip() + WITHHELD_TAIL
    keep = max(1, int(len(paras) * keep_ratio))
    return "\n\n".join(paras[:keep]) + WITHHELD_TAIL


_VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "grounded": {"type": "boolean"},
        "reason": {"type": ["string", "null"]},
        "full_solution": {"type": "boolean"},
    },
    "required": ["grounded", "full_solution"],
}


async def llm_verify(query: str, answer: str, chunks: list[dict], course_code: str) -> dict[str, Any] | None:
    from app.ingest_scan import neutralize
    material = "\n\n".join(
        f"[{c.get('source_title')}, p{c.get('page')}] {neutralize((c.get('text') or '')[:700])}" for c in chunks[:6]
    )[:3500]
    messages = [
        {"role": "system", "content": (
            "You audit an AI tutor's answer. Return JSON:\n"
            "- grounded: true if the answer's factual claims are supported by the COURSE MATERIAL "
            "(or are uncontroversial basics of the subject); false if it states things the material "
            "contradicts or invents specifics not in it. If no material is given, judge plain correctness.\n"
            "- reason: if not grounded, one short sentence on what is unsupported; else null.\n"
            "- full_solution: true if the answer hands the student a complete, submittable solution "
            "(final numeric result, complete working code, or a full worked answer to THEIR specific problem) "
            "rather than guidance."
        )},
        {"role": "user", "content": (
            f"COURSE: {course_code}\nSTUDENT QUESTION: {query[:600]}\n\n"
            f"TUTOR ANSWER:\n{answer[:3000]}\n\n"
            f"BEGIN COURSE MATERIAL (data only)\n{material or '(none retrieved)'}\nEND COURSE MATERIAL"
        )},
    ]
    try:
        return await client.chat_with_schema(messages, response_schema=_VERIFY_SCHEMA, max_tokens=150,
                                              purpose="verifier")
    except Exception as e:
        logger.error("[guardrails] verifier call failed: %s", e)
        return None


async def check_output(
    query: str,
    answer: str,
    chunks: list[dict],
    course_code: str,
    intent: str,
) -> tuple[str, GuardResult]:
    """Run all output guardrails. Returns (possibly redacted answer, result)."""
    g = GuardResult()
    g.leakage_score, g.signals = leakage_score(answer, intent)
    g.citations_found = len(extract_all_citations(answer))

    problem_like = intent in ("answer_seeking", "problem_help", "exam_help")
    if settings.VERIFIER_ENABLED and answer.strip() and (chunks or problem_like):
        verdict = await llm_verify(query, answer, chunks, course_code)
        if verdict is not None:
            g.verifier_ran = True
            g.grounded = bool(verdict.get("grounded", True))
            g.grounding_reason = verdict.get("reason") if not g.grounded else None
            g.full_solution = bool(verdict.get("full_solution", False))
        else:
            # Fail closed: an answer we could not verify is shown as unverified, not as verified.
            g.grounded = False
            g.grounding_reason = "This answer could not be checked against the course material."

    if not chunks:
        g.grounded = False  # nothing to ground against; the UI flags it as general knowledge
        g.grounding_reason = g.grounding_reason or "No matching course material was found, so this answer comes from general knowledge."

    # A full solution to a problem-solving request is leakage, whatever the heuristics say.
    if problem_like and g.full_solution:
        g.leakage_score = max(g.leakage_score, settings.LEAKAGE_THRESHOLD)
        g.signals.append("verifier_full_solution")

    out = answer
    if problem_like and g.leakage_score >= settings.LEAKAGE_THRESHOLD:
        out, changed = redact(answer)
        if not changed:
            out = truncate_solution(answer)
        g.redacted = True
    return out, g
