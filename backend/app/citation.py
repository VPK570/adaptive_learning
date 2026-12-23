"""Citation enforcement — every factual claim must cite a source chunk."""

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# Titles are file names and may hold one level of brackets: "[Source: Unit 1 [final], Slide 3]".
_CITATION_BODY = r"\[(?:Source|Curriculum):(?:[^\[\]]|\[[^\[\]]*\])+\]"
CITATION_RE = re.compile(_CITATION_BODY, re.IGNORECASE)

def parse_citation(citation_text: str) -> tuple[str, str] | tuple[None, None]:
    """Extract title and page/slide number from a citation string."""
    # Matches: [Source: Title, Slide 5], [Source: Title, Page 5], [Curriculum: Title, Page 5], [Source: Title, 5]
    match = re.search(r"\[(?:Source|Curriculum):\s*(.*?),\s*(?:Slide|Page|Unit)?\s*(\d+)\s*\]", citation_text, re.IGNORECASE)
    if match:
        return match.group(1).strip().lower(), match.group(2).strip()

    return None, None


def _norm_title(title: Any) -> str:
    t = re.sub(r"\s+", " ", str(title or "")).strip().lower()
    return t.removesuffix(".pdf")


def match_chunks(title: str | None, page: str | None, chunks: list[dict]) -> list[dict]:
    """The retrieved chunks a citation points at: same page and the same title. A shortened or
    extended title ("Week 3" for "Data Structures Week 3") counts only as whole words and only if
    it fits a single document, so "Unit 1" never matches "Unit 10"."""
    want = _norm_title(title)
    if not want or not page:
        return []
    same_page = [(c, _norm_title(c.get("source_title"))) for c in chunks if str(c.get("page", "")) == page]
    exact = [c for c, t in same_page if t == want]
    if exact:
        return exact

    def loose(t: str) -> bool:
        short, long = sorted((want, t), key=len)
        return len(short) >= 4 and re.search(rf"(?<!\w){re.escape(short)}(?!\w)", long) is not None

    near = [(c, t) for c, t in same_page if loose(t)]
    return [c for c, _ in near] if len({t for _, t in near}) == 1 else []


def cited_chunks(text: str, chunks: list[dict]) -> list[dict]:
    """Chunks the text cites, in citation order, without repeats."""
    found: dict[int, dict] = {}
    for cit in extract_all_citations(text):
        for c in match_chunks(*parse_citation(cit), chunks):
            found.setdefault(id(c), c)
    return list(found.values())


async def resolve_document_urls(titles: list[str], course_code: str) -> dict[str, str]:
    """file_url per cited title, with one query. A title that isn't a file name exactly is linked
    only if a single document fits: no link is better than a link to the wrong PDF."""
    if not titles:
        return {}
    try:
        from app.db import get_db
        db = await get_db()
        rows = await db.query(
            "SELECT filename, file_url FROM document WHERE course_code = $code AND file_url != NONE",
            {"code": course_code},
        ) or []
    except Exception as e:
        logger.warning("resolve_document_urls failed: %s", e)
        return {}
    docs = {str(r["filename"]): r["file_url"] for r in rows if r.get("filename") and r.get("file_url")}
    urls: dict[str, str] = {}
    for title in dict.fromkeys(titles):
        if title in docs:
            urls[title] = docs[title]
            continue
        prefix = _norm_title(title)[:20]
        near = {url for name, url in docs.items() if prefix in _norm_title(name)} if len(prefix) >= 4 else set()
        if len(near) == 1:
            urls[title] = near.pop()
    return urls


def has_citation(text: str) -> bool:
    return bool(CITATION_RE.search(text))


def extract_all_citations(text: str) -> list[str]:
    if not isinstance(text, str):
        return []
    return CITATION_RE.findall(text)


def remove_uncited_claims(text: str) -> str:
    """Remove or flag claims that lack a citation."""

    # ponytail: regex split; swap to a tokenizer if abbreviation handling matters
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text) if s]
    kept = []
    dropped = 0

    for s in sentences:
        if CITATION_RE.search(s) or "?" in s or len(s) < 30 or s.strip().startswith("Can you") or s.strip().startswith("What"):
            kept.append(s)
        else:
            dropped += 1

    if dropped:
        result = ". ".join(kept)
        result += f"\n[Note: {dropped} claim(s) above could not be verified against course materials.]"
        return result
    return ". ".join(kept)


def format_citation(title: str, page: int | str, cite_type: str = "slide") -> str:
    return f"[Source: {title}, {cite_type.title()} {page}]"


def validate_citations(response: str, chunks: list[dict]) -> dict:
    cited = extract_all_citations(response)
    if not cited:
        return {"valid": False, "reason": "No citations found", "coverage": 0.0}

    valid = 0
    detailed_results = []
    for cit in cited:
        title, page = parse_citation(cit)
        is_valid = bool(match_chunks(title, page, chunks))
        if is_valid:
            valid += 1

        detailed_results.append({"citation": cit, "parsed": (title, page), "valid": is_valid})

    return {
        "valid": (valid / len(cited)) >= 0.8 if cited else False,
        "total_citations": len(cited),
        "valid_citations": valid,
        "coverage": round(valid / len(cited), 2) if cited else 0.0,
        "citations": cited,
        "details": detailed_results
    }


_ANY_CITATION_RE = re.compile(r"\s?" + _CITATION_BODY, re.IGNORECASE)
# "[Source: A, Slide 2; Source: B, Slide 3]": several citations in one pair of brackets
_COMBINED_RE = re.compile(r"\s*[;,]\s*(?=(?:Source|Curriculum):)", re.IGNORECASE)


def strip_invalid_citations(text: str, chunks: list[dict]) -> tuple[str, int]:
    """Remove citations that don't point at a retrieved chunk (fabricated sources).
    Returns (text, number removed). With no chunks, every citation is fabricated."""
    removed = 0

    def _sub(m: re.Match) -> str:
        nonlocal removed
        whole = m.group(0)
        lead = whole[:len(whole) - len(whole.lstrip())]
        parts = [f"[{p}]" for p in _COMBINED_RE.split(whole.strip()[1:-1])]
        valid = [p for p in parts if match_chunks(*parse_citation(p), chunks)]
        removed += len(parts) - len(valid)
        if len(valid) == len(parts) == 1:
            return whole
        return lead + " ".join(valid) if valid else ""

    return _ANY_CITATION_RE.sub(_sub, text or ""), removed
