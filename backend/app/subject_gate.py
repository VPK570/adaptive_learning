"""Deterministic subject gate (guardrail layers L2 and L5). No LLM calls.

Each course gets a *subject profile*: a small set of embedded texts that describe what the
course is about (title + description, prerequisite subject, course outcomes and objectives,
syllabus modules, syllabus topics). A question is scored by

    score = max( max cosine(question, profile texts),  max cosine(question, course chunks) )

and put in one of three zones with fixed thresholds:

    score >= SUBJECT_PASS_THRESHOLD     -> "pass"  (clearly about this subject)
    score <  SUBJECT_FAR_THRESHOLD      -> "far"   (clearly unrelated)
    otherwise                           -> "gray"  (the gatekeeper LLM decides)

Short follow-ups that carry no subject words of their own ("explain more", "why?") are
scored together with the previous user turn, so they inherit that turn's subject.

L5 re-uses the same profile on the generated answer: an answer that drifted off-subject
(e.g. because an injection got through every earlier layer) is replaced with the refusal.
"""
import asyncio
import hashlib
import json
import logging
import math
import re
from dataclasses import asdict, dataclass, field
from operator import mul
from pathlib import Path
from typing import Any

from app.cache import TTLCache
from app.config import settings
from app.db import get_db
from app.guardrails import history_text
from app.provider_router import router as client

logger = logging.getLogger(__name__)

# course_code -> (profile hash, SubjectProfile). Re-embedded only when the profile text changes: every
# use compares the hash, so entries needn't expire. Students arriving together on a cold cache share
# one embedding call (TTLCache.get_or_load).
_profile_cache = TTLCache(ttl_seconds=30 * 24 * 3600, max_entries=256)
# A profile is ~100 texts. In one request a CPU embedding server would need longer than the timeout.
PROFILE_BATCH = 16


# ── Syllabus facets (deterministic parse of a VIT-style syllabus) ──

_PREREQ_RE = re.compile(r"Pre-?\s*requisites?\s*[:\-]?\s*(.+?)(?:\s{2,}|\s+Syllabus\s+Version|\n|$)", re.IGNORECASE)
_SECTION_RE = re.compile(
    r"Course\s+(Objectives|Outcomes)\s*:?\s*\n(.*?)(?=\n\s*(Course\s+(Objectives|Outcomes)|Module\s*:?\s*\d|Text\s*Book|Student\s+Learning)|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_NUMBERED_RE = re.compile(r"(?:^|\n)\s*\d+\s*[.)]\s+(.+?)(?=\n\s*\d+\s*[.)]\s+|\Z)", re.DOTALL)
_MODULE_RE = re.compile(
    r"Module\s*:?\s*(\d+)\s+(.+?)\s+\d+\s*hours?\s*\n(.*?)(?=\n\s*Module\s*:?\s*\d|\n\s*Total\s+Lecture|\n\s*Text\s*Book|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_NO_PREREQ = {"nil", "none", "na", "n/a", "-", ""}


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def extract_syllabus_facets(text: str) -> dict[str, Any]:
    """Prerequisite, course objectives/outcomes and module titles+contents from syllabus text.
    Pure regex so the same PDF always gives the same profile."""
    text = re.sub(r"\[Page \d+\]", "", text or "")
    facets: dict[str, Any] = {"prerequisite": "", "objectives": [], "outcomes": [], "modules": []}
    m = _PREREQ_RE.search(text)
    if m:
        prereq = _squash(m.group(1))
        if prereq.lower() not in _NO_PREREQ:
            facets["prerequisite"] = prereq[:120]
    for sec in _SECTION_RE.finditer(text):
        items = [_squash(i) for i in _NUMBERED_RE.findall("\n" + sec.group(2))]
        key = "objectives" if sec.group(1).lower().startswith("obj") else "outcomes"
        facets[key] = [i[:240] for i in items if len(i) > 8][:12]
    seen = set()
    for mod in _MODULE_RE.finditer(text):
        num = int(mod.group(1))
        if num in seen:
            continue
        seen.add(num)
        title = _squash(mod.group(2))
        body = _squash(mod.group(3))
        facets["modules"].append({"number": num, "title": title[:120], "content": body[:600]})
    return facets


# ── Profile ──

@dataclass
class SubjectProfile:
    course_code: str
    texts: list[str]
    vectors: list[list[float]]
    subject: str
    norms: list[float] = field(init=False, repr=False)

    def __post_init__(self):
        self.norms = [_norm(v) for v in self.vectors]


def profile_texts(course_ctx: dict) -> list[str]:
    name = course_ctx.get("course_name") or ""
    desc = course_ctx.get("course_description") or ""
    facets = course_ctx.get("syllabus_facets") or {}
    texts = [f"{name}. {desc}".strip(" .")]
    if facets.get("prerequisite"):
        texts.append(f"{facets['prerequisite']} (prerequisite of {name})")
    texts += list(facets.get("outcomes") or [])
    texts += list(facets.get("objectives") or [])
    for mod in facets.get("modules") or []:
        texts.append(f"{mod['title']}: {mod['content']}"[:600])
    topics = course_ctx.get("topic_names") or []
    for t in topics[:60]:
        texts.append(f"{t} ({name})")
    return [t for t in dict.fromkeys(texts) if t.strip()]


def _embedding_model() -> str:
    if settings.EMBEDDING_PROVIDER == "self_hosted":
        return settings.SELF_HOSTED_EMBED_MODEL or settings.EMBEDDING_MODEL
    return settings.EMBEDDING_MODEL


def _profile_file(course_code: str) -> Path:
    return Path(settings.STORAGE_DIR) / "subject_profiles" / f"{hashlib.sha1(course_code.encode()).hexdigest()}.json"


def _read_vectors(path: Path, key: str, expected: int) -> list[list[float]] | None:
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict) or saved.get("key") != key:
        return None  # another model, or the syllabus changed
    vectors = saved.get("vectors")
    return vectors if isinstance(vectors, list) and len(vectors) == expected else None


def _write_vectors(path: Path, key: str, vectors: list[list[float]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"key": key, "vectors": vectors}))
        tmp.replace(path)
    except OSError as e:
        logger.warning("[subject_gate] could not keep the profile vectors: %s", e)


async def _profile_vectors(course_code: str, texts: list[str], digest: str) -> list[list[float]]:
    """Embeddings of the profile texts, kept on disk: re-embedding them after a restart takes a CPU
    embedding server about a minute, and the first students would wait for it."""
    path = _profile_file(course_code)
    key = f"{settings.EMBEDDING_PROVIDER}|{_embedding_model()}|{settings.EMBEDDING_DIM}|{digest}"
    vectors = await asyncio.to_thread(_read_vectors, path, key, len(texts))
    if vectors is None:
        vectors = []
        for i in range(0, len(texts), PROFILE_BATCH):
            vectors += await client.embed_text_batch(texts[i:i + PROFILE_BATCH])
        await asyncio.to_thread(_write_vectors, path, key, vectors)
    return vectors


async def get_profile(course_code: str, course_ctx: dict) -> SubjectProfile | None:
    texts = profile_texts(course_ctx)
    digest = hashlib.sha1(json.dumps(texts).encode()).hexdigest()

    async def load() -> tuple[str, SubjectProfile] | None:
        try:
            vectors = await _profile_vectors(course_code, texts, digest)
        except Exception as e:
            logger.warning("[subject_gate] profile embedding failed for %s: %s", course_code, e)
            return None
        return digest, SubjectProfile(course_code, texts, vectors, subject_name(course_ctx))

    hit = await _profile_cache.get_or_load(course_code, load)
    if hit and hit[0] != digest:  # the profile text changed since
        _profile_cache.invalidate(course_code)
        hit = await _profile_cache.get_or_load(course_code, load)
        if hit and hit[0] != digest:
            hit = await load()  # a concurrent request loaded yet another version; use our own
    return hit[1] if hit else None


def invalidate_profile(course_code: str | None = None) -> None:
    _profile_cache.invalidate(course_code)


def subject_name(course_ctx: dict) -> str:
    return course_ctx.get("course_name") or course_ctx.get("course_code") or "this course"


def cosine(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    na, nb = _norm(a), _norm(b)
    return sum(map(mul, a, b)) / (na * nb) if na and nb else 0.0


def _norm(v: list[float]) -> float:
    return math.sqrt(sum(map(mul, v, v)))


def profile_score(vec: list[float], profile: SubjectProfile | None) -> float:
    if not profile or not vec:
        return 0.0
    # Runs on the event loop for ~100 vectors, twice per question: the norms are computed once.
    norm = _norm(vec)
    if not norm:
        return 0.0
    return max((sum(map(mul, vec, v)) / (norm * n) for v, n in zip(profile.vectors, profile.norms)
                if n and len(v) == len(vec)), default=0.0)


async def chunk_score(vec: list[float], course_code: str) -> float:
    """Best cosine between the vector and this course's notes / syllabus chunks (HNSW top-1)."""
    db = await get_db()

    async def best_in(table: str) -> float:
        try:
            rows = await db.query(
                f"SELECT vector::similarity::cosine(embedding, $v) AS s FROM {table} "
                f"WHERE course_code = $c AND embedding <|3, 40|> $v",
                {"v": vec, "c": course_code},
            ) or []
            return max((float(r.get("s") or 0) for r in rows if isinstance(r, dict)), default=0.0)
        except Exception as e:
            logger.warning("[subject_gate] chunk similarity on %s failed: %s", table, e)
            return 0.0

    return max(0.0, *await asyncio.gather(best_in("text_chunk"), best_in("curriculum_chunk")))


# ── Follow-ups ──

_FILLER = set("""
a an the it its this that these those them they he she him her his hers i me my we us our you your
is are was were be been being do does did can could would should will shall may might must
please pls plz ok okay thanks thank yes no yeah sure so and or but then also again more less much
very really just still even too now here there what why how when where which who whom whose
explain elaborate continue go on tell show give say said mean means meant understand understood
dont don't didn't doesnt doesn't not got get example examples another other one simpler simply simple
detail details detailed further clarify clearly bit little step steps previous last above part
answer point idea concept same different differently way about of in on for to from with by
hi hello hey hmm huh cool great nice good fine bye
""".split())
_WORD_RE = re.compile(r"[a-z0-9']+")


def content_words(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall((text or "").lower()) if w not in _FILLER and len(w) > 1]


def is_pure_followup(query: str) -> bool:
    """A message that names no subject of its own: 'explain more', 'why?', 'give an example'."""
    # The filler list is English-only: text in another script always gets judged on its own,
    # otherwise any non-Latin question would skip the scope layers as a "follow-up".
    if any(ch.isalpha() and not ch.isascii() for ch in query or ""):
        return False
    return len(content_words(query)) == 0


def previous_user_text(history: list[dict] | None) -> str:
    for turn in reversed(history or []):
        if turn.get("role") == "user":
            return history_text(turn)[:500]
    return ""


# ── L2 verdict ──

@dataclass
class SubjectVerdict:
    zone: str = "unknown"            # pass | gray | far | conversational | unknown
    score: float | None = None
    profile_score: float | None = None
    chunk_score: float | None = None
    followup: bool = False
    judged_text: str = ""
    reason: str = ""
    query_vector: list[float] | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("query_vector", None)
        for k in ("score", "profile_score", "chunk_score"):
            if d[k] is not None:
                d[k] = round(d[k], 4)
        return d


def zone_for(score: float) -> str:
    if score >= settings.SUBJECT_PASS_THRESHOLD:
        return "pass"
    if score < settings.SUBJECT_FAR_THRESHOLD:
        return "far"
    return "gray"


async def assess_question(query: str, history: list[dict] | None, course_code: str,
                          course_ctx: dict) -> SubjectVerdict:
    v = SubjectVerdict()
    prev = previous_user_text(history)
    if is_pure_followup(query):
        if not prev:
            # "hi", "thanks", "ok" with nothing before it: nothing to answer off-subject about.
            v.zone, v.reason, v.judged_text = "conversational", "greeting/acknowledgement, no subject words", query
            return v
        v.followup = True
        judged = f"{prev}\n{query}"
    else:
        judged = query
    v.judged_text = judged[:600]

    profile = await get_profile(course_code, course_ctx)
    try:
        vec = await asyncio.wait_for(client.embed_text(judged), timeout=settings.QUERY_EMBED_TIMEOUT)
    except Exception as e:
        v.reason = f"embedding failed: {e.__class__.__name__}"
        return v
    v.query_vector = vec if not v.followup else None
    v.profile_score = profile_score(vec, profile)
    v.chunk_score = await chunk_score(vec, course_code)
    v.score = max(v.profile_score, v.chunk_score)
    v.zone = zone_for(v.score)
    v.reason = f"subject similarity {v.score:.3f}"
    return v


def answer_excerpt(answer: str, limit: int) -> str:
    """At most `limit` characters taken evenly from the start to the end of the answer, so a part that
    leaves the subject is seen wherever it is."""
    text = (answer or "").strip()
    if len(text) <= limit:
        return text
    pieces = max(1, min(5, limit // 120))
    size = max(1, limit // pieces - 1)
    step = (len(text) - size) / max(1, pieces - 1)
    return "\n".join(text[round(i * step):round(i * step) + size] for i in range(pieces))


# Created on first use, one per event loop.
_answer_slots: dict[asyncio.AbstractEventLoop, asyncio.Semaphore] = {}


def _answer_slot() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    if loop not in _answer_slots:
        _answer_slots.clear()
        _answer_slots[loop] = asyncio.Semaphore(settings.OUTPUT_CHECK_CONCURRENCY)
    return _answer_slots[loop]


async def assess_answer(answer: str, profile: SubjectProfile | None) -> float | None:
    """L5: similarity of the generated answer to the course subject profile. None if it can't be
    computed. Deliberately profile-only (course title, syllabus): retrieved chunks are not used,
    so a poisoned document about another subject cannot vouch for an off-subject answer."""
    text = answer_excerpt(answer, settings.OUTPUT_CHECK_CHARS)
    if not text:
        return None

    async def embed() -> list[float]:
        async with _answer_slot():
            return await client.embed_text(text)

    try:
        vec = await asyncio.wait_for(embed(), timeout=settings.OUTPUT_CHECK_TIMEOUT)
    except Exception as e:
        logger.warning("[subject_gate] answer embedding failed: %s: %s", e.__class__.__name__, e)
        return None
    if profile is None:
        return None
    return profile_score(vec, profile)
