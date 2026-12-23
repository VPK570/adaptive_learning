"""Chunk size, overlap, offsets and page numbers."""
import pytest

from app.chunker import chunk_by_topic_regions, chunk_text, token_count

SENTENCES = " ".join(f"Sentence number {i} explains one more property of diodes." for i in range(80))
TABLE = "\n".join(f"R{i} {i * 10} ohm {i} mA carbon film" for i in range(200))  # no full stop anywhere


@pytest.mark.parametrize("text", [
    SENTENCES, TABLE, "word " * 3000, "x7Zq" * 3000, "\u0905\u092e\u0935 \u0964 " * 500, "\u96fb\u6d41\u3002" * 800,
])
def test_no_chunk_exceeds_the_limit_and_nothing_is_lost(text):
    chunks = chunk_text(text, chunk_size=100, overlap_tokens=20)
    assert len(chunks) > 1
    assert all(token_count(c) <= 105 for c, _, _ in chunks)
    covered = 0
    for chunk, start, end in chunks:
        assert text[start:end] == chunk
        assert not text[covered:start].strip(), "text dropped between chunks"
        covered = max(covered, end)
    assert not text[covered:].strip()


def test_overlap_follows_the_token_budget():
    chunks = chunk_text(SENTENCES, chunk_size=100, overlap_tokens=30)
    for (_, _, prev_end), (_, start, _) in zip(chunks, chunks[1:]):
        shared = SENTENCES[start:prev_end]
        assert shared.startswith("Sentence") and shared.endswith(".")
        assert 0 < token_count(shared) <= 30
    plain = chunk_text(SENTENCES, chunk_size=100, overlap_tokens=0)
    assert all(b[1] >= a[2] for a, b in zip(plain, plain[1:]))


def test_table_rows_stay_whole():
    rows = set(TABLE.split("\n"))
    for chunk, _, _ in chunk_text(TABLE, chunk_size=100, overlap_tokens=20):
        assert set(chunk.split("\n")) <= rows


def test_special_token_text_does_not_crash():
    text = "The model stops at <|endoftext|> tokens."
    assert chunk_text(text) == [(text, 0, len(text))]


def _region(text, page_start):
    return {"text": text, "topic": "t", "heading": "h", "page_start": page_start}


def test_region_starting_mid_page_uses_its_own_page():
    """It has no marker before its first page break, and used to be cited as page 1 or the next page."""
    assert [c.page for c in chunk_by_topic_regions([_region("Short text on page five.", 5)])] == [5]
    [chunk] = chunk_by_topic_regions([_region("Starts on five. [Page 6]\nGoes on.", 5)])
    assert chunk.page == 5


def test_pages_advance_inside_a_long_region():
    text = "\n".join(f"[Page {p}]\n" + f"Fact about page {p} goes here. " * 12 for p in range(3, 8))
    chunks = chunk_by_topic_regions([_region(text, 3)], chunk_size=60, overlap_tokens=0)
    for c in chunks:
        first = next(int(w) for w in c.text.replace("]", " ").split() if w.isdigit())
        assert c.page in (first, first - 1), c
    assert [c.page for c in chunks] == sorted(c.page for c in chunks)
    assert {c.page for c in chunks} == {3, 4, 5, 6, 7}


def test_blank_pages_make_no_chunks():
    assert chunk_by_topic_regions([_region("[Page 1]\n\n[Page 2]\n", 1)]) == []
