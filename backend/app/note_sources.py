"""Where in the notes a generated card or question came from (#189).

The model is shown numbered passages and names the one it used, with a short quote from it. Neither
is trusted: the number must be one of the passages, and the quote must be in that passage, or it is
dropped and only the page is kept. What is stored is the passage's own wording, not the model's.

A source is `{document_id, document, page, quote?}`. `document` is the file's title: uploading a new
version of a file replaces its record, so the title is what still finds it afterwards.
"""
import re
from typing import Any

from app.db import get_db

MIN_QUOTE_WORDS = 2
MAX_QUOTE_CHARS = 400

PROMPT_FIELDS = """- 'source': the number of the passage it is based on, e.g. 3 for [Passage 3]
- 'quote': 5 to 20 words copied exactly from that passage that support the answer
The student never sees the passages, so don't mention them in the other fields.
"""

_PAGE_MARK = re.compile(r"\[Page (\d+)\]")
# A marker with something of that page after it: a chunk can end right after a page break.
_PAGE_BEGINS = re.compile(r"\[Page (\d+)\](?=\s*[^\s\[])")
# Between two words of a quote: spaces, or the page marker the chunker leaves in the text.
_GAP = r"(?:\s|\[Page \d+\])+"
_SAME = [("'‘’‛`´", "['‘’‛`´]"), ('"“”„«»', '["“”„«»]'), ("-‐‑‒–—−", "[-‐‑‒–—−]")]
_LOOSE = {ch: pattern for chars, pattern in _SAME for ch in chars}


def numbered(chunks: list[dict], max_chars: int | None = None) -> str:
    """The passages as the prompt shows them. Numbers are positions in `chunks`, from 1."""
    return "\n\n".join(f"[Passage {i}]\n{c['text'][:max_chars]}" for i, c in enumerate(chunks, 1) if c.get("text"))


def find_quote(quote: Any, text: str) -> tuple[str, int] | None:
    """The quote as `text` words it and where it starts, or None if it is not there. Case, spacing and
    the style of quotation marks and dashes may differ; words may not."""
    if not isinstance(quote, str):
        return None
    if len(quote) > MAX_QUOTE_CHARS:
        return None
    # As given first; then without the quotation marks or dots a model may have put around it.
    return _find(quote.split(), text) or _find(quote.strip("\"'“”‘’.… \n\t").split(), text)


def _find(words: list[str], text: str) -> tuple[str, int] | None:
    if len(words) < MIN_QUOTE_WORDS:
        return None
    pattern = _GAP.join("".join(_LOOSE.get(ch) or re.escape(ch) for ch in word) for word in words)
    # Whole words only: "able to" is not a quote of "table top".
    found = re.search(rf"(?<!\w){pattern}(?!\w)", text, re.IGNORECASE)
    if not found:
        return None
    return " ".join(_PAGE_MARK.sub(" ", found.group(0)).split()), found.start()


def pages_of(page: int, text: str) -> set[int]:
    """Every page a chunk has text of. `page` is only where it starts: one chunk can hold several short slides."""
    return {page, *(int(n) for n in _PAGE_BEGINS.findall(text))}


def _page(value: Any) -> int | None:
    try:
        page = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return page if page >= 1 else None


def _passage(raw: Any, chunks: list[dict]) -> dict | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, str):
        digits = re.search(r"\d+", raw)
        raw = digits.group(0) if digits else None
    number = _page(raw)
    return chunks[number - 1] if number and number <= len(chunks) else None


def passage_of(item: dict, chunks: list[dict]) -> dict | None:
    """The passage a generated item says it is based on, or else the one its quote is in."""
    quote = item.get("quote")
    return _passage(item.get("source"), chunks) or next(
        (c for c in chunks if find_quote(quote, c.get("text") or "")), None)


def _locate(item: dict, chunks: list[dict]) -> dict | None:
    """The source one generated item names, still without its document id."""
    quote = item.get("quote")
    chunk = passage_of(item, chunks)
    if chunk is None:
        return None
    page, title = _page(chunk.get("page")), chunk.get("source_title")
    if not page or not title:
        return None
    text = chunk.get("text") or ""
    # The text of a picture is our description of it, so nothing in it is a quote from the notes.
    found = None if chunk.get("has_image") else find_quote(quote, text)
    if found:
        # A passage can run over a page break; `page` is only where it starts.
        marks = [int(m.group(1)) for m in _PAGE_MARK.finditer(text, 0, found[1])]
        page = marks[-1] if marks else page
    return {"document": title, "page": page, "quote": found[0] if found else None,
            "syllabus": chunk.get("source_type") == "curriculum"}


def _source(document_id: str, document: str, page: int, quote: str | None) -> dict[str, Any]:
    return {"document_id": document_id, "document": document, "page": page, **({"quote": quote} if quote else {})}


async def _document_ids(course_code: str, titles: set[str]) -> dict[tuple[str, bool], str]:
    """(title, is it the syllabus) -> document id."""
    if not titles:
        return {}
    db = await get_db()
    rows = await db.query(
        "SELECT id, filename, doc_type FROM document WHERE course_code = $cc AND filename IN $titles",
        {"cc": course_code, "titles": sorted(titles)},
    ) or []
    return {(r["filename"], r.get("doc_type") == "curriculum"): str(r["id"]) for r in rows}


async def attach_sources(items: list[dict], chunks: list[dict], course_code: str) -> list[dict]:
    """The items with the model's 'source' and 'quote' replaced by a checked `source`, or by none."""
    located = [_locate(item, chunks) for item in items]
    ids = await _document_ids(course_code, {s["document"] for s in located if s})
    out = []
    for item, src in zip(items, located):
        item = {k: v for k, v in item.items() if k not in ("source", "quote")}
        doc_id = ids.get((src["document"], src["syllabus"])) if src else None
        if doc_id:
            item["source"] = _source(doc_id, src["document"], src["page"], src["quote"])
        out.append(item)
    return out


async def recheck_sources(cards: list[dict], course_code: str) -> list[dict]:
    """Cards sent back by the browser to be saved. Their sources went through the client, so each is
    checked against the course's notes again: an unknown document or page drops the source, a quote
    that is not on that page drops the quote."""
    claimed = [c["source"] if isinstance(c.get("source"), dict) else {} for c in cards]
    titles = {s["document"] for s in claimed if isinstance(s.get("document"), str)}
    ids = await _document_ids(course_code, titles)
    pages: dict[tuple[str, bool, int], list[dict]] = {}  # the passages with text on a page
    if ids:
        db = await get_db()
        for table, syllabus in (("text_chunk", False), ("image_chunk", False), ("curriculum_chunk", True)):
            rows = await db.query(
                f"SELECT source_title, page, text FROM {table} WHERE course_code = $cc AND source_title IN $titles",
                {"cc": course_code, "titles": sorted(titles)},
            ) or []
            for r in rows:
                chunk = {**r, "has_image": table == "image_chunk"}
                for page in {_page(r.get("page")), *map(int, _PAGE_MARK.findall(r.get("text") or ""))} - {None}:
                    pages.setdefault((r["source_title"], syllabus, page), []).append(chunk)
    keys = {doc_id: key for key, doc_id in ids.items()}
    out = []
    for card, src in zip(cards, claimed):
        card = {k: v for k, v in card.items() if k != "source"}
        doc_id, page = str(src.get("document_id")), _page(src.get("page"))
        title, syllabus = keys.get(doc_id, (None, False))
        chunks = pages.get((title, syllabus, page)) if title and title == src.get("document") else None
        if chunks:
            found = (_locate({"source": i, "quote": src.get("quote")}, chunks) for i in range(1, len(chunks) + 1))
            quote = next((f["quote"] for f in found if f and f["quote"] and f["page"] == page), None)
            card["source"] = _source(doc_id, title, page, quote)
        out.append(card)
    return out
