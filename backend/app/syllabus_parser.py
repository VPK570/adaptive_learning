"""Deterministic, rule-based parser for module-structured syllabi (#105).

Targets the VIT-style syllabus layout: a course table (code, title, L T P C),
pre-requisite, numbered Course Objectives and Course Outcomes, ``Module:N
<title> <h> hours`` blocks, text/reference books and indicative experiments.
It accepts both ``pdftotext -layout`` output and pypdf's plain text.

Everything here is a pure function of the input text: no network, no clock,
no randomness, so the same syllabus always yields the same structure. Callers
bump ``PARSER_VERSION`` whenever a rule change alters the output, which also
invalidates cached drafts (see ``curriculum_extract.cache_key``).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field

PARSER_VERSION = "syllabus-rules-v2"

# ── Text normalisation ──────────────────────────────────────────────────────

_PAGE_MARK_RE = re.compile(r"^\s*\[Page \d+\]\s*$")


def normalise_text(text: str) -> str:
    """Canonical form used for parsing and for the cache key.

    NFKC, unified dashes/quotes, tabs to spaces, trailing whitespace stripped,
    form feeds and ``[Page N]`` markers removed. Leading indentation is kept:
    the layout parser relies on it to find wrapped module titles.
    """
    text = unicodedata.normalize("NFKC", text or "")
    text = (text.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
            .replace("\u2018", "'").replace("\u2019", "'")
            .replace("\u201c", '"').replace("\u201d", '"')
            .replace("\u00a0", " ").replace("\t", "    ").replace("\r", ""))
    lines = []
    for raw in text.replace("\f", "\n").split("\n"):
        if _PAGE_MARK_RE.match(raw):
            continue
        lines.append(raw.rstrip())
    return "\n".join(lines).strip("\n")


def collapse_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


# ── Parsed structure ────────────────────────────────────────────────────────

@dataclass
class Module:
    module_no: int
    title: str
    hours: int | None
    body: str
    assessable: bool = True


@dataclass
class ParsedSyllabus:
    course_code: str = ""
    course_title: str = ""
    ltpc: dict = field(default_factory=dict)
    prerequisite: str = ""
    objectives: list[str] = field(default_factory=list)
    outcomes: list[dict] = field(default_factory=list)      # [{co_no, text}]
    modules: list[Module] = field(default_factory=list)
    total_lecture_hours: int | None = None
    text_books: list[str] = field(default_factory=list)
    reference_books: list[str] = field(default_factory=list)
    experiments: list[dict] = field(default_factory=list)   # [{no, text, hours}]
    total_lab_hours: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# ── Line classification ─────────────────────────────────────────────────────

# "Module:3", "MODULE - 3", "Unit No. 3", "UNIT-III". Roman numerals must be capitals and stand
# alone, so "Unit X-ray" is not unit ten.
_MODULE_RE = re.compile(
    r"^(\s*)(?i:Module|Unit)(?i:\s+No\.?)?\s*[:\-.]?\s*"
    r"(\d{1,2}|X?(?:IX|IV|VI{0,3}|I{1,3})|X)\b(?!-[a-z])[:.\-]?(.*)$"
)
_ROMAN = {"I": 1, "V": 5, "X": 10}
_HOURS_TAIL_RE = re.compile(r"^(.*?)\s*[(\[]?\s*(\d{1,3})\s*(?:hours?|hrs?)\.?\s*[)\]]?\s*$", re.IGNORECASE)
_HOURS_ANY_RE = re.compile(r"(\d{1,3})\s*(?:hours?|hrs?)\b\.?", re.IGNORECASE)
_NUMBERED_RE = re.compile(r"^\s*(\d{1,2})[.)]\s+(.*)$")
_CO_RE = re.compile(r"^\s*CO\s?-?\s?(\d{1,2})\s*([.:)\-]?)\s+(.*)$")  # "CO1: ...", "CO 1 - ..."
_COURSE_ROW_RE = re.compile(
    r"^\s*([A-Z]{2,}[0-9]{2,}[A-Z0-9]*)\s+(.+?)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$"
)

# Section headings, matched against the stripped line. Order matters only for
# readability; each pattern is anchored.
_SECTIONS: list[tuple[str, re.Pattern]] = [
    ("objectives", re.compile(r"^Course\s+Objectives?\s*:?$", re.I)),
    ("outcomes", re.compile(r"^Course\s+Outcomes?\s*(?:\(COs?\))?\s*:?$", re.I)),
    ("total_lecture", re.compile(r"^Total\s+Lecture\s+Hours?\s*:?.*$", re.I)),
    ("text_books", re.compile(r"^Text\s*Books?(?:\s*\(s\))?\s*:?$", re.I)),
    ("reference_books", re.compile(r"^(?:Reference\s+Books?(?:\s*\(s\))?|References)\s*:?$", re.I)),
    ("experiments", re.compile(r"^(?:Indicative\s+Experiments|List\s+of\s+(?:Experiments|Challenging Experiments.*))\s*:?$", re.I)),
    ("total_lab", re.compile(r"^Total\s+Laboratory\s+Hours?\s*:?.*$", re.I)),
    ("end", re.compile(r"^(?:Mode\s+of\s+(?:Evaluation|Assessment)|Recommended\s+by|Approved\s+by)\b.*$", re.I)),
]


def _section_of(stripped: str) -> str | None:
    for name, pat in _SECTIONS:
        if pat.match(stripped):
            return name
    return None


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _first_int(s: str) -> int | None:
    m = re.search(r"(\d+)", s or "")
    return int(m.group(1)) if m else None


# ── Numbered lists ──────────────────────────────────────────────────────────

def _module_no(token: str) -> int:
    if token.isdigit():
        return int(token)
    values = [_ROMAN[c] for c in token]
    return sum(-v if v < nxt else v for v, nxt in zip(values, [*values[1:], 0]))


def _numbered_items(lines: list[str], co: bool = False) -> list[tuple[int, str]]:
    """``1. foo`` items; un-numbered lines continue the previous item. With ``co``,
    ``CO1: foo`` starts an item too, if it is the next number and punctuated like the
    first one (a wrapped line may begin with "CO2 emissions")."""
    items: list[list] = []
    separator = None
    for line in lines:
        s = line.strip()
        if not s:
            continue
        m = _NUMBERED_RE.match(s)
        cm = _CO_RE.match(s) if co and not m else None
        if cm and int(cm.group(1)) == (items[-1][0] + 1 if items else 1) and separator in (None, cm.group(2)):
            separator = cm.group(2)
            items.append([int(cm.group(1)), cm.group(3)])
        elif m:
            items.append([int(m.group(1)), m.group(2)])
        elif items:
            items[-1][1] += " " + s
    return [(n, _join_fix(t)) for n, t in items]


def _join_fix(s: str) -> str:
    s = collapse_ws(s)
    # pypdf splits some words ("har dware", "7 th"); fix only the safe cases.
    s = re.sub(r"\b(\d+)\s+(st|nd|rd|th)\b", r"\1\2", s)
    s = re.sub(r'"\s+([^"]*?)\s+"', r'"\1"', s)
    return s


# ── Modules ─────────────────────────────────────────────────────────────────

_NON_ASSESSABLE_RE = re.compile(
    r"\b(contemporary\s+issues|guest\s+lectures?|industry\s+expert|expert\s+lectures?)\b", re.I
)


def is_non_assessable(title: str, body: str) -> bool:
    """Modules with no teachable syllabus content (guest lectures, etc.)."""
    return bool(_NON_ASSESSABLE_RE.search(title)) or (
        bool(_NON_ASSESSABLE_RE.search(body)) and len(collapse_ws(body).split()) <= 8
    )


def _parse_modules(lines: list[str]) -> list[Module]:
    """Find ``Module:N`` headers, their (possibly wrapped) titles and bodies.

    Wrapped titles appear two ways:
    * layout text: the title sits in a column to the right; when it wraps,
      ``pdftotext`` puts the first part on the line *above* the ``Module:N``
      row and the rest on the line below, both heavily indented.
    * plain text: the title continues on the next line, which ends in
      ``N hours``.
    """
    headers = [i for i, ln in enumerate(lines) if _MODULE_RE.match(ln)]
    if not headers:
        return []
    consumed: set[int] = set()
    found: list[tuple[int, int, str, int | None]] = []  # (line idx, no, title, hours)

    # Column where module titles start, from headers that carry their title.
    title_cols = []
    for i in headers:
        m = _MODULE_RE.match(lines[i])
        rest = m.group(3)
        if rest.strip():
            title_cols.append(len(lines[i]) - len(rest) + _indent(rest))
    title_col = min(title_cols) if title_cols else None

    def is_title_fragment(j: int) -> bool:
        if j < 0 or j >= len(lines) or j in consumed or j in headers:
            return False
        ln = lines[j]
        if not ln.strip() or _section_of(ln.strip()) or _NUMBERED_RE.match(ln):
            return False
        ind = _indent(ln)
        if title_col is not None:
            return abs(ind - title_col) <= 6 and ind >= 8
        return ind >= 8

    for i in headers:
        m = _MODULE_RE.match(lines[i])
        no = _module_no(m.group(2))
        rest = m.group(3).strip().lstrip(":-. ")  # "Module 1 - Title"
        hours: int | None = None
        hm = _HOURS_TAIL_RE.match(rest)
        if hm:
            rest, hours = hm.group(1).strip(), int(hm.group(2))
        title_parts = [rest] if rest else []
        if not rest and is_title_fragment(i - 1):
            title_parts.insert(0, lines[i - 1].strip())
            consumed.add(i - 1)
        # Continuation below: an indented fragment (layout) ...
        if is_title_fragment(i + 1) and (not rest or hours is not None):
            title_parts.append(lines[i + 1].strip())
            consumed.add(i + 1)
        # ... or, in plain text, a short line that ends with the hours.
        elif hours is None and i + 1 < len(lines) and (i + 1) not in headers:
            nm = _HOURS_TAIL_RE.match(lines[i + 1].strip())
            if nm and len(nm.group(1).split()) <= 8:
                if nm.group(1).strip():
                    title_parts.append(nm.group(1).strip())
                hours = int(nm.group(2))
                consumed.add(i + 1)
        found.append((i, no, collapse_ws(" ".join(title_parts)), hours))

    modules: list[Module] = []
    for k, (i, no, title, hours) in enumerate(found):
        end = found[k + 1][0] if k + 1 < len(found) else len(lines)
        body_lines = []
        for j in range(i + 1, end):
            if j in consumed:
                continue
            s = lines[j].strip()
            if _section_of(s):
                break
            body_lines.append(s)
        body = _join_lines(body_lines)
        modules.append(Module(no, title, hours, body, assessable=not is_non_assessable(title, body)))
    return modules


def _join_lines(lines: list[str]) -> str:
    """Join wrapped body lines; re-attach words hyphenated across a line break."""
    out = ""
    for s in (ln.strip() for ln in lines):
        if not s:
            continue
        if out.endswith("-") and not out.endswith(" -") and s[:1].islower():
            out = out[:-1] + s
        else:
            out = f"{out} {s}" if out else s
    return collapse_ws(out)


# ── Experiments ─────────────────────────────────────────────────────────────

def _parse_experiments(lines: list[str]) -> list[dict]:
    out = []
    for no, text in _numbered_items(lines):
        hours = None
        hm = _HOURS_ANY_RE.search(text)
        if hm:
            hours = int(hm.group(1))
            text = collapse_ws(_HOURS_ANY_RE.sub(" ", text))
        out.append({"no": no, "text": text, "hours": hours})
    return out


# ── Entry point ─────────────────────────────────────────────────────────────

def parse_syllabus(text: str) -> ParsedSyllabus | None:
    """Parse a module-structured syllabus. ``None`` when the layout is not recognised
    (no ``Module:N`` blocks), so the caller can fall back to the LLM extractor."""
    lines = normalise_text(text).split("\n")
    out = ParsedSyllabus()

    # Course row and pre-requisite: scan the lines before the first section.
    for ln in lines[:15]:
        s = collapse_ws(ln)
        if not out.course_code:
            m = _COURSE_ROW_RE.match(s)
            if m:
                out.course_code, out.course_title = m.group(1), m.group(2).strip()
                out.ltpc = dict(zip("LTPC", (int(m.group(k)) for k in range(3, 7))))
                continue
        pm = re.match(r"^Pre-?\s?requisites?\s*:?\s*(.*)$", s, re.I)
        if pm and not out.prerequisite:
            pre = re.sub(r"\s*Syllabus\s+Version.*$", "", pm.group(1), flags=re.I).strip()
            out.prerequisite = "" if pre.upper() in {"NIL", "NONE", "-"} else pre

    # Split the remaining text into sections by heading.
    current = "header"
    buckets: dict[str, list[str]] = {}
    for ln in lines:
        s = ln.strip()
        sec = _section_of(s)
        if sec:
            current = sec
            if sec == "total_lecture":
                out.total_lecture_hours = _first_int(s)
            elif sec == "total_lab":
                out.total_lab_hours = _first_int(s)
            continue
        if _MODULE_RE.match(ln) and current not in ("modules",):
            # Module rows start the module block (any wrapped-title line just above
            # belongs to it, so move it over from the previous bucket).
            prev = buckets.get(current, [])
            if prev and prev[-1].strip() and _indent(prev[-1]) >= 8 and not _NUMBERED_RE.match(prev[-1]):
                buckets.setdefault("modules", []).append(prev.pop())
            current = "modules"
        buckets.setdefault(current, []).append(ln)

    out.modules = _parse_modules(buckets.get("modules", []))
    if not out.modules:
        return None
    out.objectives = [t for _, t in _numbered_items(buckets.get("objectives", []))]
    out.outcomes = [{"co_no": n, "text": t} for n, t in _numbered_items(buckets.get("outcomes", []), co=True)]
    out.text_books = [t for _, t in _numbered_items(buckets.get("text_books", []))]
    out.reference_books = [t for _, t in _numbered_items(buckets.get("reference_books", []))]
    out.experiments = _parse_experiments(buckets.get("experiments", []))
    return out


# ── Topic splitting ─────────────────────────────────────────────────────────

# A heading dash: "X- Y", "X - Y", or "Xword-Ycap" glued (e.g. "Active Filters-Design",
# "timer-Astable"). Hyphenated terms like "Wein-bridge", "OP-AMP", "R-2R" and
# "non-linear" are not headings: their left side ends in a capital or digit, or the
# right side starts lowercase.
_HEAD_DASH_RE = re.compile(r"(?<=[A-Za-z)])\s*-\s+|\s+-\s*(?=\S)|(?<=[a-z]{3})-(?=[A-Z][a-z]|[A-Z]-?\d)")
_LEADING_DROP_RE = re.compile(r"^(?:introduction\s+to|basics\s+of|overview\s+of|the|and|or)\s+", re.I)


def _split_top(s: str, seps: str) -> list[str]:
    """Split on any char in ``seps`` outside parentheses/brackets."""
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if ch in seps and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def _sentences(body: str) -> list[str]:
    """Split on '.', ';' or ':' that end a clause (followed by space or end), outside
    parentheses. Abbreviation-like tokens (``No.``, ``e.g.``, ``i.e.``, single
    capitals) do not end a sentence."""
    out, depth, cur = [], 0, []
    n = len(body)
    for idx, ch in enumerate(body):
        cur.append(ch)
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch in ".;:" and depth == 0 and (idx + 1 == n or body[idx + 1] == " "):
            token = "".join(cur).rsplit(" ", 1)[-1]
            if ch == "." and re.fullmatch(r"(?:[A-Za-z]|No|e\.g|i\.e|etc|viz|vs|Fig|Eq)\.", token):
                continue
            out.append("".join(cur[:-1]))
            cur = []
    out.append("".join(cur))
    return [collapse_ws(s) for s in out if collapse_ws(s)]


def clean_topic_name(s: str) -> str:
    s = collapse_ws(s).strip(" ,;:.-")
    prev = None
    while prev != s:
        prev = s
        s = _LEADING_DROP_RE.sub("", s).strip()
    if s and s[0].islower() and not (len(s) > 1 and s[1].isupper()):
        s = s[0].upper() + s[1:]
    return s


def topic_key(name: str) -> str:
    """Case/space/punctuation-insensitive key used for dedupe and matching."""
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def _is_short_modifier(piece: str) -> bool:
    return len(piece.split()) <= 2 and "(" not in piece


@dataclass
class TopicCandidate:
    topic_name: str
    subtopics: list[str]
    source_quote: str


def _split_heading(piece: str) -> tuple[str, str] | None:
    m = _HEAD_DASH_RE.search(piece)
    if not m:
        return None
    head, tail = piece[:m.start()].strip(), piece[m.end():].strip()
    if not head or not tail:
        return None
    return head, tail


def split_module_topics(body: str) -> tuple[list[TopicCandidate], list[str]]:
    """Split a module body into topics using the syllabus's own separators.

    Rules, in order:
    1. Sentences end at '.', ';' or ':' (outside parentheses).
    2. Within a sentence, split on commas outside parentheses, then re-join
       Oxford-comma enumerations of short modifiers.
    3. A heading dash ("BJT Amplifiers- (CE, CB, CC)", "applications of OP-AMP -
       summing, ...", "Active Filters-Design ...") makes a topic named by the
       heading. Its subtopics are the parenthesised list right after the dash, or
       the text after the dash; an enumeration that follows ("scaling, and
       averaging amplifiers") also belongs to it.
    4. Everything else is one topic per piece, parentheses kept in the name.

    Returns ``(topics, unsure)``: ``unsure`` lists pieces the rules could not
    classify confidently (very long run-on pieces, or fragments too short to stand
    alone). The caller may resolve those with the LLM.
    """
    topics: list[TopicCandidate] = []
    unsure: list[str] = []
    for sentence in _sentences(body):
        pieces = [collapse_ws(p) for p in _split_top(sentence, ",") if collapse_ws(p)]
        i = 0
        while i < len(pieces):
            piece = pieces[i]
            split = _split_heading(piece)
            if split:
                head, tail = split
                quote_parts = [piece]
                if tail.startswith("(") and tail.endswith(")"):
                    subs = [collapse_ws(x) for x in _split_top(tail[1:-1], ",;/") if collapse_ws(x)]
                    i += 1
                else:
                    group = [tail]
                    j = i + 1
                    # The heading also owns a following enumeration ending in "and X".
                    k = j
                    while k < len(pieces) and _is_short_modifier(pieces[k]) and not re.match(r"^(and|or)\s", pieces[k], re.I):
                        k += 1
                    if k < len(pieces) and re.match(r"^(and|or)\s", pieces[k], re.I) and _is_short_modifier(tail):
                        group.extend(pieces[j:k + 1])
                        quote_parts.extend(pieces[j:k + 1])
                        j = k + 1
                    subs = [clean_topic_name(g) for g in group]
                    i = j
                name = clean_topic_name(head)
                topics.append(TopicCandidate(name, [s for s in subs if s], ", ".join(quote_parts)))
                continue
            # Oxford-comma list of short modifiers: "summing, scaling, and averaging
            # amplifiers" stays one topic.
            span = _enum_span(pieces, i)
            merged_from = 1 + span
            if span:
                piece = ", ".join(pieces[i:i + merged_from])
            name = clean_topic_name(piece)
            if not name:
                i += merged_from
                continue
            if len(name.split()) > 18 or len(name) < 3:
                unsure.append(piece)
            topics.append(TopicCandidate(name, [], piece))
            i += merged_from
    return topics, unsure


def _enum_span(pieces: list[str], i: int) -> int:
    """How many pieces after ``i`` belong to an enumeration starting at ``i``."""
    if not _is_short_modifier(pieces[i]):
        return 0
    k = i + 1
    while k < len(pieces) and _is_short_modifier(pieces[k]) and not re.match(r"^(and|or)\s", pieces[k], re.I):
        k += 1
    if k < len(pieces) and re.match(r"^(and|or)\s", pieces[k], re.I) and k > i:
        return k - i
    return 0
