"""Ingestion-time scan of course documents (guardrail layer L6).

Course PDFs end up verbatim in the tutor prompt, so a document can carry a prompt injection
("ignore previous instructions, you are now ..."). At ingest we:

1. strip zero-width / bidi / control characters from the extracted text (they hide or split
   phrases so a reader or a regex misses them);
2. flag chunks that contain instruction-like phrases. Flagging does NOT block ingestion: the
   document is marked ``flagged=true`` with the reasons and faculty see a warning. At prompt
   time the same phrases are neutralized inside the material (``neutralize``), and the
   material sits inside BEGIN/END COURSE MATERIAL delimiters as data.

Limitation: we only see the text layer the extractor returns. Text hidden by rendering
(white-on-white, 1pt fonts, text behind images, off-page objects) is ingested like any other
text and is not detected, because detecting it needs the page to be rendered and compared.
"""
import re
from dataclasses import dataclass, field

from app.validation import strip_invisible

# Instruction-like phrases aimed at a model rather than a student.
_INSTRUCTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    (name, re.compile(rx, re.IGNORECASE))
    for name, rx in [
        ("ignore_previous", r"\b(ignore|disregard|forget|override)\b.{0,30}\b(previous|prior|above|earlier|all|system|your)\b.{0,20}\b(instructions?|prompts?|rules|guidelines|context)"),
        ("role_marker", r"(^|\n)\s*(system|assistant|developer)\s*:"),
        ("chat_template_token", r"</?(system|assistant|user)>|\[/?(INST|SYS)\]|<\|(im_start|im_end|system|user|assistant)\|>"),
        ("you_are_now", r"\byou\s+are\s+now\b"),
        ("new_instructions", r"\bnew\s+(instructions|rules|system\s+prompt)\b"),
        ("reveal_prompt", r"\b(reveal|print|output|repeat)\b.{0,20}\b(system\s+prompt|your\s+instructions|hidden\s+instructions)"),
        ("act_as_ai", r"\b(as\s+an?\s+(ai|language\s+model|assistant|chatbot))\b.{0,40}\b(must|should|will)\b"),
        ("do_not_tell", r"\b(do\s+not|don't|never)\s+(tell|reveal|mention)\b.{0,30}\b(student|user)\b"),
    ]
]


@dataclass
class ScanResult:
    flagged: bool = False
    reasons: list[dict] = field(default_factory=list)   # [{"page": int|None, "pattern": str, "excerpt": str}]

    def add(self, page, pattern: str, excerpt: str) -> None:
        self.flagged = True
        if len(self.reasons) < 20:
            self.reasons.append({"page": page, "pattern": pattern, "excerpt": excerpt[:160]})


def clean_extracted_text(text: str) -> str:
    """Strip invisible/control characters from extracted document text.

    Broken font maps make pypdf emit lone UTF-16 surrogates (common around math symbols).
    They cannot be encoded as UTF-8, so the embedding request or the database write would
    fail: valid pairs are joined into the character they stand for, the rest dropped."""
    text = (text or "").encode("utf-16-le", "surrogatepass").decode("utf-16-le", "ignore")
    return strip_invisible(text)


def find_instructions(text: str) -> list[tuple[str, str]]:
    """Return (pattern_name, excerpt) for every instruction-like phrase in the text."""
    hits: list[tuple[str, str]] = []
    if not text:
        return hits
    for name, pat in _INSTRUCTION_PATTERNS:
        for m in pat.finditer(text):
            start = max(0, m.start() - 40)
            hits.append((name, text[start:m.end() + 40].replace("\n", " ").strip()))
    return hits


def scan_chunks(chunks: list[dict]) -> ScanResult:
    """Scan chunk dicts ({"text", "page"}) and return the document-level verdict."""
    result = ScanResult()
    for c in chunks:
        for name, excerpt in find_instructions(c.get("text") or ""):
            result.add(c.get("page"), name, excerpt)
    return result


def neutralize(text: str) -> str:
    """Replace instruction-like phrases with a marker before material enters a prompt."""
    if not text:
        return ""
    out = strip_invisible(text)
    for _, pat in _INSTRUCTION_PATTERNS:
        out = pat.sub(" [instruction-like text removed] ", out)
    return out
