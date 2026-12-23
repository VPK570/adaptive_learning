"""Build a reviewable curriculum draft (modules -> topics, CO mapping) from a syllabus (#105).

Pipeline, designed so the same PDF always yields the same draft:

1. Text: ``pdftotext -layout`` when available (cleaner than pypdf), else the pypdf
   page text. Normalised (``syllabus_parser.normalise_text``).
2. Cache: ``sha256(EXTRACTOR_VERSION + normalised text)``. A hit returns the stored
   draft payload verbatim, so re-uploading a PDF gives an identical draft even if
   an LLM or embedding provider would answer slightly differently today.
3. Structure: the rule-based parser (``syllabus_parser``). Module bodies are split
   into topics on the syllabus's own separators. Pieces the rules flag as unsure
   (run-on text with no separators) go to a temperature-0, fixed-seed LLM call that
   may only return verbatim spans of that piece; anything not grounded is dropped
   and the rule output kept.
4. Fallback: when the layout is not recognised (no ``Module:N`` blocks) a
   temperature-0 LLM extracts the same schema. Every topic must quote the syllabus
   (fuzzy match against the text) or it is dropped. The draft is marked
   ``method: "llm_fallback"`` so faculty review it carefully.
5. CO mapping: see ``map_outcomes``. Deterministic score = mean of embedding cosine
   and lexical containment, fixed thresholds and top-k, ties broken by order.
6. Validation (also run on faculty edits): unique topic names (case-insensitive),
   prerequisites must name another topic (dangling ones dropped and logged), CO
   links must point at existing modules/topics, non-assessable modules hold no topics.
"""
from __future__ import annotations

import asyncio
import copy
import difflib
import hashlib
import logging
import math
import re
import shutil
from typing import Any

from app.config import settings
from app.learning_path import acyclic_prerequisites
from app.llm_json import safe_json_parse
from app.syllabus_parser import (
    PARSER_VERSION,
    clean_topic_name,
    collapse_ws,
    is_non_assessable,
    normalise_text,
    parse_syllabus,
    split_module_topics,
    topic_key,
)

logger = logging.getLogger(__name__)

PROMPT_VERSION = "curriculum-prompt-v1"
COMAP_VERSION = "comap-v1"
EXTRACTOR_VERSION = f"{PARSER_VERSION}|{PROMPT_VERSION}|{COMAP_VERSION}"
DRAFT_SCHEMA_VERSION = 1

LLM_SEED = 105
LLM_TEMPERATURE = 0.0

# CO mapping (documented in docs/ARCHITECTURE.md, "Curriculum extraction").
CO_MODULE_THRESHOLD = 0.40
CO_MODULE_TOP_K = 2
CO_TOPIC_THRESHOLD = 0.40
CO_TOPIC_TOP_K = 6
# Below this best score a CO is left unmapped (with a warning) rather than forced
# onto its nearest module; e.g. lab-only outcomes ("using simulation and hardware").
CO_MIN_SCORE = 0.30
SCORE_DECIMALS = 4
GROUNDING_MIN_RATIO = 0.88


class CurriculumExtractionError(RuntimeError):
    """The syllabus could not be turned into a usable structure."""


def _as_int(value: Any, default: int) -> int:
    """``value`` as a positive int. LLMs and edited drafts also send "3", "CO3" or "Unit 3"."""
    if isinstance(value, (int, float)) and math.isfinite(value) and value >= 1:
        return int(value)
    m = re.search(r"[0-9]{1,4}", value) if isinstance(value, str) else None
    return int(m.group()) if m and int(m.group()) else default


def _as_list(value: Any) -> list:
    """Lists as they are; a bare string is one item (iterating it would give letters)."""
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, str) else []


# ── Text ────────────────────────────────────────────────────────────────────

def _pdftotext_layout(filepath: str) -> str:
    import subprocess
    if not shutil.which("pdftotext"):
        return ""
    try:
        res = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", filepath, "-"],
            capture_output=True, timeout=60, check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("pdftotext failed: %s", e)
        return ""
    return res.stdout.decode("utf-8", "replace") if res.returncode == 0 else ""


async def syllabus_text(filepath: str, page_texts: list[str]) -> str:
    text = await asyncio.to_thread(_pdftotext_layout, filepath)
    if not text.strip():
        text = "\n".join(page_texts)
    return normalise_text(text)


def cache_key(text: str) -> str:
    return hashlib.sha256(f"{EXTRACTOR_VERSION}\n{normalise_text(text)}".encode()).hexdigest()


# ── Grounding ───────────────────────────────────────────────────────────────

def is_grounded(quote: str, source: str) -> bool:
    """True when ``quote`` appears in ``source`` verbatim (ignoring case, spacing and
    punctuation) or as a close fuzzy match of a same-length window."""
    q, s = topic_key(quote), topic_key(source)
    if not q:
        return False
    if q in s:
        return True
    words, qn = s.split(), len(q.split())
    best = 0.0
    for i in range(0, max(1, len(words) - qn + 1)):
        window = " ".join(words[i:i + qn])
        best = max(best, difflib.SequenceMatcher(None, q, window, autojunk=False).ratio())
        if best >= GROUNDING_MIN_RATIO:
            return True
    return False


# ── LLM helpers ─────────────────────────────────────────────────────────────

async def _llm_json(system: str, user: str, schema: dict, max_tokens: int = 4096) -> dict | None:
    import json

    from app.provider_router import router as client
    raw = await client.chat(
        [
            {"role": "system", "content": system + "\n\nReturn ONLY JSON matching this schema:\n" + json.dumps(schema)},
            {"role": "user", "content": user},
        ],
        model=settings.TOPIC_EXTRACTION_MODEL,
        temperature=LLM_TEMPERATURE,
        max_tokens=max_tokens,
        purpose="curriculum",
        seed=LLM_SEED,
        response_format={"type": "json_object"},
    )
    data = safe_json_parse(raw)
    return data if isinstance(data, dict) else None


_RESPLIT_SCHEMA = {
    "type": "object",
    "properties": {"topics": {"type": "array", "items": {
        "type": "object",
        "properties": {"topic_name": {"type": "string"}, "source_quote": {"type": "string"}},
        "required": ["topic_name", "source_quote"],
    }}},
    "required": ["topics"],
}

_RESPLIT_PROMPT = (
    "You split one fragment of a university syllabus module into teachable topics. "
    "Each topic is one concept. source_quote must be copied verbatim from the fragment. "
    "Do not add anything that is not in the fragment."
)


async def _llm_resplit(module_title: str, piece: str) -> list[dict]:
    try:
        data = await _llm_json(_RESPLIT_PROMPT, f"Module: {module_title}\nFragment: {piece}", _RESPLIT_SCHEMA, 1024)
    except Exception as e:
        logger.warning("LLM topic split failed for %r: %s", piece[:60], e)
        return []
    out = []
    for t in (data or {}).get("topics") or []:
        if not isinstance(t, dict):
            continue
        quote = collapse_ws(str(t.get("source_quote") or ""))
        name = clean_topic_name(str(t.get("topic_name") or ""))
        if name and quote and is_grounded(quote, piece):
            out.append({"topic_name": name, "subtopics": [], "prerequisites": [], "source_quote": quote,
                        "method": "llm_assist"})
    return out


_FALLBACK_SCHEMA = {
    "type": "object",
    "properties": {
        "course_code": {"type": "string"},
        "course_title": {"type": "string"},
        "outcomes": {"type": "array", "items": {
            "type": "object",
            "properties": {"co_no": {"type": "integer"}, "text": {"type": "string"}},
            "required": ["co_no", "text"],
        }},
        "modules": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "module_no": {"type": "integer"},
                "title": {"type": "string"},
                "hours": {"type": ["integer", "null"]},
                "topics": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "topic_name": {"type": "string"},
                        "subtopics": {"type": "array", "items": {"type": "string"}},
                        "prerequisites": {"type": "array", "items": {"type": "string"}},
                        "source_quote": {"type": "string"},
                    },
                    "required": ["topic_name", "source_quote"],
                }},
            },
            "required": ["module_no", "title", "topics"],
        }},
    },
    "required": ["modules", "outcomes"],
}

_FALLBACK_PROMPT = (
    "You extract the structure of a university course syllabus. Split it into its "
    "modules/units in document order, and each module into teachable topics (one concept "
    "per topic, no module headings as topics). For each topic give source_quote: the exact "
    "words from the syllabus it comes from. Extract the course outcomes (COs) verbatim, "
    "numbered as in the syllabus. prerequisites may only name other topics you extracted. "
    "Modules with no teachable content (guest lectures, contemporary issues) get no topics."
)


# ── Draft building ──────────────────────────────────────────────────────────

def _rules_modules(parsed) -> tuple[list[dict], list[tuple[dict, str]]]:
    modules, unsure_all = [], []
    for m in parsed.modules:
        topics: list[dict] = []
        unsure: list[str] = []
        if m.assessable:
            cands, unsure = split_module_topics(m.body)
            topics = [{"topic_name": c.topic_name, "subtopics": c.subtopics, "prerequisites": [],
                       "source_quote": c.source_quote, "method": "rules"} for c in cands]
        modules.append({"module_no": m.module_no, "title": m.title, "hours": m.hours,
                        "assessable": m.assessable, "source_text": m.body, "topics": topics})
        # Keyed by the module itself: a syllabus may use one module number twice.
        unsure_all.extend((modules[-1], u) for u in unsure)
    return modules, unsure_all


async def _fallback_modules(text: str) -> tuple[dict, list[dict], list[dict]]:
    data = await _llm_json(_FALLBACK_PROMPT, text[:60000], _FALLBACK_SCHEMA, 8192)
    if not data:
        raise CurriculumExtractionError("LLM fallback returned no usable JSON")
    modules = []
    for i, m in enumerate(_as_list(data.get("modules")), 1):
        if not isinstance(m, dict):
            continue
        title = collapse_ws(str(m.get("title") or f"Module {i}"))
        topics = []
        for t in _as_list(m.get("topics")):
            if not isinstance(t, dict):
                continue
            quote = collapse_ws(str(t.get("source_quote") or ""))
            name = clean_topic_name(str(t.get("topic_name") or ""))
            if not name or not quote or not is_grounded(quote, text):
                logger.info("Dropping ungrounded fallback topic %r", name)
                continue
            topics.append({
                "topic_name": name,
                "subtopics": [collapse_ws(str(s)) for s in _as_list(t.get("subtopics")) if collapse_ws(str(s))],
                "prerequisites": [collapse_ws(str(p)) for p in _as_list(t.get("prerequisites")) if collapse_ws(str(p))],
                "source_quote": quote, "method": "llm_fallback",
            })
        body = " ".join(t["source_quote"] for t in topics)
        hours = m.get("hours")
        assessable = not is_non_assessable(title, body)
        modules.append({
            "module_no": _as_int(m.get("module_no"), i), "title": title,
            "hours": int(hours) if isinstance(hours, (int, float)) else None,
            "assessable": assessable, "source_text": body, "topics": topics if assessable else [],
        })
    outcomes = []
    for o in _as_list(data.get("outcomes")):
        if isinstance(o, dict) and collapse_ws(str(o.get("text") or "")):
            outcomes.append({"co_no": _as_int(o.get("co_no"), len(outcomes) + 1), "text": collapse_ws(str(o["text"]))})
    course = {"course_code": collapse_ws(str(data.get("course_code") or "")),
              "course_title": collapse_ws(str(data.get("course_title") or ""))}
    if not any(m["topics"] for m in modules):
        raise CurriculumExtractionError("LLM fallback found no grounded topics in the syllabus")
    return course, modules, outcomes


async def build_draft(text: str, *, use_cache: bool = True) -> dict[str, Any]:
    """Return the draft payload for a normalised syllabus text."""
    text = normalise_text(text)
    if not text.strip():
        raise CurriculumExtractionError("Syllabus has no extractable text")
    key = cache_key(text)
    if use_cache:
        cached = await _cache_get(key)
        if cached is not None:
            return cached

    warnings: list[str] = []
    parsed = parse_syllabus(text)
    if parsed is not None:
        method = "rules"
        warnings.extend(parsed.warnings)
        modules, unsure = _rules_modules(parsed)
        for mod, piece in unsure:
            replacement = await _llm_resplit(mod["title"], piece)
            if replacement:
                idx = next(i for i, t in enumerate(mod["topics"]) if t["source_quote"] == piece)
                mod["topics"][idx:idx + 1] = replacement
                warnings.append(f"Module {mod['module_no']}: split a run-on fragment with the LLM")
        course = {"course_code": parsed.course_code, "course_title": parsed.course_title,
                  "prerequisite": parsed.prerequisite, "ltpc": parsed.ltpc}
        extras = {
            "objectives": parsed.objectives, "text_books": parsed.text_books,
            "reference_books": parsed.reference_books, "experiments": parsed.experiments,
            "total_lecture_hours": parsed.total_lecture_hours, "total_lab_hours": parsed.total_lab_hours,
        }
        outcomes = parsed.outcomes
    else:
        method = "llm_fallback"
        warnings.append("Syllabus layout not recognised: structure extracted by the LLM. Review carefully.")
        course, modules, outcomes = await _fallback_modules(text)
        extras = {"objectives": [], "text_books": [], "reference_books": [], "experiments": [],
                  "total_lecture_hours": None, "total_lab_hours": None}

    payload: dict[str, Any] = {
        "schema_version": DRAFT_SCHEMA_VERSION, "extractor_version": EXTRACTOR_VERSION,
        "cache_key": key, "method": method, "course": course, **extras,
        "modules": modules, "outcomes": [{**o, "module_nos": [], "topic_names": []} for o in outcomes],
        "warnings": warnings,
    }
    payload, issues = validate_payload(payload)
    payload["warnings"].extend(issues)
    if not any(m["topics"] for m in payload["modules"]):
        payload["warnings"].append("No topics were found under any module: add them by hand before approving.")

    degraded = await map_outcomes(payload)
    if degraded:
        payload["warnings"].append("Embeddings unavailable: CO mapping used keyword overlap only.")
    if use_cache and not degraded:
        await _cache_put(key, payload)
    return payload


# ── Validation ──────────────────────────────────────────────────────────────

def validate_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Normalise a draft (extracted or faculty-edited). Returns (payload, issues)."""
    p = copy.deepcopy(payload)
    issues: list[str] = []
    seen: dict[str, str] = {}
    modules = []
    used_nos: set[int] = set()
    for i, m in enumerate(_as_list(p.get("modules")), 1):
        if not isinstance(m, dict):
            continue
        no = _as_int(m.get("module_no"), i)
        while no in used_nos:
            no += 1
        used_nos.add(no)
        hours = m.get("hours")
        try:
            hours = int(hours) if hours not in (None, "") else None
        except (TypeError, ValueError, OverflowError):
            hours = None
        assessable = bool(m.get("assessable", True))
        topics = []
        for t in _as_list(m.get("topics")) if assessable else []:
            if not isinstance(t, dict):
                continue
            name = clean_topic_name(str(t.get("topic_name") or ""))
            if not name:
                continue
            k = topic_key(name)
            if k in seen:
                issues.append(f"Duplicate topic {name!r} in module {no} dropped (kept {seen[k]!r})")
                continue
            seen[k] = name
            topics.append({
                "topic_name": name,
                "subtopics": [collapse_ws(str(s)) for s in _as_list(t.get("subtopics")) if collapse_ws(str(s))],
                "prerequisites": [collapse_ws(str(x)) for x in _as_list(t.get("prerequisites")) if collapse_ws(str(x))],
                "source_quote": collapse_ws(str(t.get("source_quote") or "")) or name,
                "method": t.get("method") or "faculty",
            })
        modules.append({
            "module_no": no, "title": collapse_ws(str(m.get("title") or f"Module {no}")), "hours": hours,
            "assessable": assessable, "source_text": collapse_ws(str(m.get("source_text") or "")), "topics": topics,
        })
    modules.sort(key=lambda m: m["module_no"])
    p["modules"] = modules

    # Prerequisites must resolve to another extracted topic.
    for m in modules:
        for t in m["topics"]:
            kept = []
            for pre in t["prerequisites"]:
                target = seen.get(topic_key(pre))
                if target and target != t["topic_name"] and target not in kept:
                    kept.append(target)
                else:
                    logger.info("Dropping dangling prerequisite %r -> %r", pre, t["topic_name"])
                    issues.append(f"Dropped prerequisite {pre!r} of {t['topic_name']!r}: not an extracted topic")
            t["prerequisites"] = kept

    # Topics that wait for each other could never be recommended to a student.
    ordered = [t for m in modules for t in m["topics"]]
    acyclic, circular = acyclic_prerequisites(
        {t["topic_name"]: t["prerequisites"] for t in ordered}, [t["topic_name"] for t in ordered])
    for t in ordered:
        t["prerequisites"] = acyclic[t["topic_name"]]
    issues.extend(f"Dropped prerequisite {pre!r} of {name!r}: it would create a circular dependency"
                  for pre, name in circular)

    module_nos = {m["module_no"] for m in modules}
    topic_module = {t["topic_name"]: m["module_no"] for m in modules for t in m["topics"]}
    outcomes = []
    used_cos: set[int] = set()
    for i, o in enumerate(_as_list(p.get("outcomes")), 1):
        if not isinstance(o, dict) or not collapse_ws(str(o.get("text") or "")):
            continue
        co_no = _as_int(o.get("co_no"), i)
        if co_no in used_cos:
            continue
        used_cos.add(co_no)
        mods = sorted({n for n in (_as_int(x, 0) for x in _as_list(o.get("module_nos"))) if n in module_nos})
        tops = []
        for name in _as_list(o.get("topic_names")):
            target = seen.get(topic_key(str(name)))
            if target and target not in tops:
                tops.append(target)
        tops.sort(key=lambda n: _topic_order(modules, n))
        # A CO linked to a topic is linked to that topic's module too.
        mods = sorted(set(mods) | {topic_module[n] for n in tops})
        out = {"co_no": co_no, "text": collapse_ws(str(o["text"])), "module_nos": mods, "topic_names": tops}
        if "evidence" in o:
            out["evidence"] = o["evidence"]
        outcomes.append(out)
    outcomes.sort(key=lambda o: o["co_no"])
    p["outcomes"] = outcomes
    p["warnings"] = _as_list(p.get("warnings"))
    return p, issues


def _topic_order(modules: list[dict], name: str) -> tuple[int, int]:
    for m in modules:
        for j, t in enumerate(m["topics"]):
            if t["topic_name"] == name:
                return (m["module_no"], j)
    return (10**6, 0)


def flat_topics(payload: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for m in payload.get("modules") or []:
        for t in m.get("topics") or []:
            out.append({**t, "module_no": m["module_no"]})
    return out


# ── CO mapping ──────────────────────────────────────────────────────────────

_STOP = set("""a an the of and or in on for to with by using use from into as at its their various
based different such this that these those is are be will can able student students
illustrate apply employ implement analyze analyse design develop understand explain describe
identify demonstrate evaluate create compute solve make build construct summarize
platform platforms""".split())


def _tokens(s: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (s or "").lower()):
        if w in _STOP or len(w) < 2:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


def _lexical(co: str, target: str) -> float:
    a = _tokens(co)
    return len(a & _tokens(target)) / len(a) if a else 0.0


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _rank(scores: list[tuple[float, int, Any]], threshold: float, k: int) -> list[tuple[float, Any]]:
    """Top-k at or above threshold; failing that the single best if it clears
    ``CO_MIN_SCORE``. Ties keep document order."""
    ordered = sorted(scores, key=lambda x: (-x[0], x[1]))
    chosen = [(s, v) for s, _, v in ordered if s >= threshold][:k]
    return chosen or [(s, v) for s, _, v in ordered[:1] if s >= CO_MIN_SCORE]


def module_text(m: dict) -> str:
    return f"{m['title']}. {m.get('source_text') or ' '.join(t['topic_name'] for t in m['topics'])}"


def topic_text(t: dict, module_title: str = "") -> str:
    """Topic as scored for CO mapping. Short topic names ("Integrator") carry little
    signal alone, so the module title is prepended as context."""
    subs = ", ".join(t.get("subtopics") or [])
    body = f"{t['topic_name']}" + (f" ({subs})" if subs else "")
    return f"{module_title}: {body}" if module_title else body


async def map_outcomes(payload: dict[str, Any]) -> bool:
    """Fill ``module_nos`` / ``topic_names`` / ``evidence`` on each outcome in place.

    score = round(0.5 * cosine(embedding(CO), embedding(target)) + 0.5 * lexical, 4),
    where lexical = share of the CO's content words (stop words and outcome verbs
    removed, crude singularisation) found in the target. A topic is scored as
    "<module title>: <topic> (<subtopics>)". Modules: top
    ``CO_MODULE_TOP_K`` assessable modules with score >= ``CO_MODULE_THRESHOLD``
    (else the best if >= ``CO_MIN_SCORE``, else none). Topics: top ``CO_TOPIC_TOP_K`` topics *within the chosen
    modules* with score >= ``CO_TOPIC_THRESHOLD``. Ties go to the earlier module/topic.

    Returns True when embeddings failed and only the lexical score was used.
    """
    from app.provider_router import router as client

    outcomes = payload.get("outcomes") or []
    modules = [m for m in payload.get("modules") or [] if m.get("assessable") and m.get("topics")]
    if not outcomes or not modules:
        return False
    topics = [(m["module_no"], topic_text(t, m["title"]), t) for m in modules for t in m["topics"]]
    texts = [o["text"] for o in outcomes] + [module_text(m) for m in modules] + [tt for _, tt, _ in topics]
    degraded = False
    try:
        vecs = await client.embed_text_batch(texts)
        if len(vecs) != len(texts):
            raise ValueError("embedding count mismatch")
    except Exception as e:
        logger.warning("CO mapping embeddings failed, using lexical overlap only: %s", e)
        vecs, degraded = None, True
    n_co, n_mod = len(outcomes), len(modules)

    def score(ci: int, ti: int, target: str) -> float:
        lex = _lexical(outcomes[ci]["text"], target)
        if vecs is None:
            return round(lex, SCORE_DECIMALS)
        return round(0.5 * _cos(vecs[ci], vecs[ti]) + 0.5 * lex, SCORE_DECIMALS)

    for ci, o in enumerate(outcomes):
        mod_scores = [(score(ci, n_co + mi, module_text(m)), mi, m["module_no"]) for mi, m in enumerate(modules)]
        chosen_mods = _rank(mod_scores, CO_MODULE_THRESHOLD, CO_MODULE_TOP_K)
        mod_set = {no for _, no in chosen_mods}
        if not mod_set:
            payload.setdefault("warnings", []).append(
                f"CO{o['co_no']} matched no module confidently; map it by hand if it applies."
            )
        top_scores = [
            (score(ci, n_co + n_mod + ti, tt), ti, t["topic_name"])
            for ti, (mno, tt, t) in enumerate(topics) if mno in mod_set
        ]
        chosen_tops = [(s, n) for s, n in _rank(top_scores, CO_TOPIC_THRESHOLD, CO_TOPIC_TOP_K)] if top_scores else []
        o["module_nos"] = sorted(mod_set)
        o["topic_names"] = sorted({n for _, n in chosen_tops}, key=lambda n: _topic_order(payload["modules"], n))
        o["evidence"] = {
            "modules": [{"module_no": no, "score": s} for s, no in chosen_mods],
            "topics": [{"topic_name": n, "score": s} for s, n in chosen_tops],
        }
    payload["co_mapping_method"] = "lexical" if degraded else "embedding+lexical"
    return degraded


# ── Cache ───────────────────────────────────────────────────────────────────

async def _cache_get(key: str) -> dict | None:
    from app.db import get_db
    try:
        db = await get_db()
        rows = await db.query("SELECT payload FROM curriculum_extract_cache WHERE key = $k LIMIT 1", {"k": key}) or []
    except Exception as e:
        logger.warning("Curriculum cache read failed: %s", e)
        return None
    return copy.deepcopy(rows[0]["payload"]) if rows else None


async def _cache_put(key: str, payload: dict) -> None:
    from app.db import get_db
    try:
        db = await get_db()
        await db.query(
            "DELETE curriculum_extract_cache WHERE key = $k; "
            "CREATE curriculum_extract_cache CONTENT { key: $k, payload: $p, created_at: time::now() };",
            {"k": key, "p": payload},
        )
    except Exception as e:
        logger.warning("Curriculum cache write failed: %s", e)
