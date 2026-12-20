"""Citation enforcement — every factual claim must cite a source chunk."""

import logging
import re

logger = logging.getLogger(__name__)

CITATION_RE = re.compile(r"\[Source:\s*[^\]]+\]", re.IGNORECASE)

def parse_citation(citation_text: str) -> tuple[str, str] | tuple[None, None]:
    """Extract title and page/slide number from a citation string."""
    # Matches: [Source: Title, Slide 5] or [Source: Title, Page 5]
    match = re.search(r"\[Source:\s*(.*?),\s*(?:Slide|Page|Unit)?\s*(\d+)\]", citation_text, re.IGNORECASE)
    if match:
        return match.group(1).strip().lower(), match.group(2).strip()

    # Fallback: [Source: Title, 5]
    match = re.search(r"\[Source:\s*(.*?),\s*(\d+)\]", citation_text, re.IGNORECASE)
    if match:
        return match.group(1).strip().lower(), match.group(2).strip()

    return None, None


async def resolve_document_url(title: str, course_code: str) -> str | None:
    """Look up document file_url by title match for citation linking."""
    try:
        from app.db import get_db
        db = await get_db()
        result = await db.query(
            "SELECT file_url FROM document WHERE course_code = $code AND filename = $title AND file_url != NONE LIMIT 1",
            {"code": course_code, "title": title}
        )
        if result and len(result) > 0 and result[0].get("file_url"):
            return result[0]["file_url"]
        result = await db.query(
            "SELECT file_url FROM document WHERE course_code = $code AND filename CONTAINS $partial AND file_url != NONE LIMIT 1",
            {"code": course_code, "partial": title[:20]}
        )
        if result and len(result) > 0 and result[0].get("file_url"):
            return result[0]["file_url"]
    except Exception as e:
        logger.warning("resolve_document_url failed: %s", e)
    return None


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

    # Create a lookup set of (title, page) for fast matching
    valid_sources = set()
    for c in chunks:
        title = c.get("source_title", "").lower()
        page = str(c.get("page", ""))
        valid_sources.add((title, page))

    valid = 0
    detailed_results = []
    for cit in cited:
        title, page = parse_citation(cit)
        is_valid = False
        if title and page:
            # Direct match
            if (title, page) in valid_sources:
                is_valid = True
            else:
                # Loose title match if direct match fails
                for v_title, v_page in valid_sources:
                    if (v_title in title or title in v_title) and v_page == page:
                        is_valid = True
                        break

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


_ANY_CITATION_RE = re.compile(r"\s?\[(?:Source|Curriculum):\s*[^\]]+\]", re.IGNORECASE)


def _citation_matches(cit: str, chunks: list[dict]) -> bool:
    inner = re.sub(r"^\s?\[(?:Source|Curriculum):", "[Source:", cit.strip(), flags=re.IGNORECASE)
    title, page = parse_citation(inner)
    if not title or not page:
        return False
    for c in chunks:
        v_title = str(c.get("source_title", "")).lower()
        v_page = str(c.get("page", ""))
        if v_title and v_page == page and (v_title in title or title in v_title):
            return True
    return False


def strip_invalid_citations(text: str, chunks: list[dict]) -> tuple[str, int]:
    """Remove citations that don't point at a retrieved chunk (fabricated sources).
    Returns (text, number removed). With no chunks, every citation is fabricated."""
    removed = 0

    def _sub(m: re.Match) -> str:
        nonlocal removed
        if _citation_matches(m.group(0), chunks):
            return m.group(0)
        removed += 1
        return ""

    return _ANY_CITATION_RE.sub(_sub, text or ""), removed
