"""Text chunking utilities — 512-token sentence-aware chunking."""

import re
from dataclasses import dataclass

import tiktoken

_encoder = None

def _get_encoder():
    global _encoder
    if _encoder is None:
        _encoder = tiktoken.get_encoding("cl100k_base")
    return _encoder


def token_count(text: str) -> int:
    # disallowed_special=(): by default tiktoken raises on text such as "<|endoftext|>",
    # which a document about language models may well contain.
    return len(_get_encoder().encode(text, disallowed_special=()))


# Whitespace after a sentence end; CJK full stops are not followed by a space.
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?\u0964\u0965])\s+|(?<=[\u3002\uff01\uff1f])\s*")
_LINE_BREAK_RE = re.compile(r"\s*\n\s*")
_WORD_BREAK_RE = re.compile(r"\s+")
_PAGE_MARKER_RE = re.compile(r"\[Page (\d+)\]")


def _split_span(text: str, start: int, end: int, limit: int, breaks: tuple) -> list[tuple[int, int, int]]:
    """(start, end, tokens) pieces of text[start:end], split at the first kind of break and,
    only where a piece is still over ``limit`` tokens, at the next finer kind."""
    if not breaks:
        # One unbroken run (a URL, a hex dump). A character is at most a few tokens.
        step = max(1, limit // 4)
        return [(i, min(i + step, end), token_count(text[i:min(i + step, end)])) for i in range(start, end, step)]
    pieces: list[tuple[int, int, int]] = []
    bounds, pos = [], start
    for m in breaks[0].finditer(text, start, end):
        bounds.append((pos, m.start()))
        pos = m.end()
    bounds.append((pos, end))
    for a, b in bounds:
        if a >= b:
            continue
        tokens = token_count(text[a:b])
        if tokens <= limit:
            pieces.append((a, b, tokens))
        else:
            pieces.extend(_split_span(text, a, b, limit, breaks[1:]))
    return pieces

def chunk_text(
    text: str,
    chunk_size: int = 512,
    overlap_tokens: int = 64,
) -> list[tuple[str, int, int]]:
    """
    Split text into overlapping chunks of at most ~chunk_size tokens.

    Breaks at sentence ends. A sentence longer than a chunk (tables and slides often have
    no full stops at all) is split at line ends, then at words. Consecutive chunks share
    the trailing sentences that fit in ``overlap_tokens``.

    Returns: list of (chunk_text, start_char, end_char), where chunk_text is exactly
    text[start_char:end_char].
    """
    lead = len(text) - len(text.lstrip())
    pieces = _split_span(text, lead, len(text.rstrip()), chunk_size,
                         (_SENTENCE_BREAK_RE, _LINE_BREAK_RE, _WORD_BREAK_RE))
    chunks: list[tuple[str, int, int]] = []
    current: list[tuple[int, int, int]] = []
    total = 0  # tokens in current, counting one per join

    for piece in pieces:
        cost = piece[2] + 1
        if current and total + cost > chunk_size + 1:
            start, end = current[0][0], current[-1][1]
            chunks.append((text[start:end], start, end))
            overlap: list[tuple[int, int, int]] = []
            total = 0
            budget = min(overlap_tokens, chunk_size + 1 - cost)
            for prev in reversed(current[1:]):  # never the whole chunk again
                if total + prev[2] + 1 > budget:
                    break
                overlap.insert(0, prev)
                total += prev[2] + 1
            current = overlap
        current.append(piece)
        total += cost

    if current:
        start, end = current[0][0], current[-1][1]
        chunks.append((text[start:end], start, end))
    return chunks


def clean_text(text: str) -> str:
    # Preserve [Page X] markers by temporarily replacing them
    text = re.sub(r"\[Page (\d+)\]", r"__PAGE_\1__", text)

    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]", "", text)
    text = re.sub(r"\bPage\s+\d+\b", "", text)
    text = re.sub(r"-\n", "", text)

    # Restore [Page X] markers
    text = re.sub(r"__PAGE_(\d+)__", r"[Page \1]", text)
    return text.strip()


@dataclass
class Chunk:
    text: str
    page: int
    topic: str
    section_heading: str
    start_char: int = 0
    end_char: int = 0


def chunk_by_topic_regions(
    regions: list[dict],
    chunk_size: int = 512,
    overlap_tokens: int = 64,
) -> list[Chunk]:
    """Late chunking: run chunk_text on each topic region. All child chunks inherit topic + heading."""
    chunks: list[Chunk] = []
    for region in regions:
        if not region["text"].strip():
            continue
        raw_chunks = chunk_text(region["text"], chunk_size, overlap_tokens)
        for chunk_text_str, start, end in raw_chunks:
            if not _PAGE_MARKER_RE.sub("", chunk_text_str).strip():
                continue  # a blank page: nothing but its marker
            page = extract_page_for_chunk(chunk_text_str, region["text"], start, region.get("page_start"))
            chunks.append(Chunk(
                text=chunk_text_str, page=page,
                topic=region["topic"], section_heading=region["heading"],
                start_char=start, end_char=end,
            ))
    return chunks


def extract_page_for_chunk(chunk_text: str, full_text: str, start_index: int, region_page: int | None = None) -> int:
    """
    Find the actual page number for a chunk by looking for the last [Page X] marker 
    before or within the chunk. ``region_page`` is the page full_text starts on: a region
    that starts mid-page has no marker of its own before its first page break.
    """
    # Look for all [Page X] markers before the end of the chunk
    matches = list(re.finditer(r"\[Page (\d+)\]", full_text[:start_index + len(chunk_text)]))
    if matches:
        # Get the last marker that appears before or at the start of the chunk
        # If the chunk starts with a marker, we use it.
        # If there are markers inside the chunk, the first one is usually the most representative
        # but the standard approach is to use the page where the chunk starts.

        last_marker_before_or_at_start = None
        for m in matches:
            if m.start() <= start_index:
                last_marker_before_or_at_start = m
            else:
                break

        if last_marker_before_or_at_start:
            return int(last_marker_before_or_at_start.group(1))

        if region_page is not None:
            return region_page

        # If no marker before start, but one inside, use the first one inside
        return int(matches[0].group(1))

    return region_page or 1
