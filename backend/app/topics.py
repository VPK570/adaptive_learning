import asyncio
import logging
import re
from typing import Any

from app.courses import run_transaction
from app.db import get_db
from app.validation import validate_course_code

logger = logging.getLogger(__name__)

# Syllabus extraction lives in app.curriculum_extract (#105): rule-based modules ->
# topics, CO mapping and faculty review. This module reads/writes the approved tree.


def _topic_rows(course_code: str, topics: list[dict[str, Any]]) -> tuple[list[dict], list[dict]]:
    """course_topic and topic_prerequisite rows. Prerequisites that do not name
    another topic in ``topics`` are dropped (and logged)."""
    names = {t.get("topic_name") for t in topics if isinstance(t, dict) and t.get("topic_name")}
    topic_rows, prereq_rows = [], []
    for idx, topic in enumerate(t for t in topics if isinstance(t, dict) and t.get("topic_name")):
        name = topic["topic_name"]
        prereqs = []
        for p in topic.get("prerequisites") or []:
            if isinstance(p, str) and p in names and p != name and p not in prereqs:
                prereqs.append(p)
            else:
                logger.info("Dropping dangling prerequisite %r -> %r (%s)", p, name, course_code)
        topic_rows.append({
            "course_code": course_code,
            "topic_name": name,
            "subtopics": [str(x) for x in topic.get("subtopics") or []],
            "prerequisites": prereqs,
            "learning_objectives": [str(x) for x in topic.get("learning_objectives") or []],
            "order_index": idx,
            "module_no": topic.get("module_no"),
            "source_quote": topic.get("source_quote"),
        })
        prereq_rows.extend(
            {"course_code": course_code, "topic_from": p, "topic_to": name, "prereq_type": "sequential"}
            for p in prereqs
        )
    return topic_rows, prereq_rows


async def store_course_topics(course_code: str, topics: list[dict[str, Any]]) -> None:
    """Replace a course's flat topic list (no modules/outcomes). Kept for callers
    that predate modules; approved curricula go through ``store_curriculum``."""
    db = await get_db()
    topic_rows, prereq_rows = _topic_rows(course_code, topics)
    await run_transaction(
        db,
        """BEGIN TRANSACTION;
        DELETE course_topic WHERE course_code = $code;
        DELETE topic_prerequisite WHERE course_code = $code;
        INSERT INTO course_topic $topics;
        INSERT INTO topic_prerequisite $prereqs;
        COMMIT TRANSACTION;""",
        {"code": course_code, "topics": topic_rows, "prereqs": prereq_rows},
    )


async def store_curriculum(course_code: str, payload: dict[str, Any]) -> None:
    """Atomically replace the live modules, topics, prerequisites and outcomes with
    a validated draft payload (see ``curriculum_extract.validate_payload``)."""
    from app.curriculum_extract import flat_topics

    db = await get_db()
    modules = [
        {"course_code": course_code, "module_no": m["module_no"], "title": m["title"],
         "hours": m.get("hours"), "assessable": bool(m.get("assessable", True))}
        for m in payload.get("modules") or []
    ]
    topic_rows, prereq_rows = _topic_rows(course_code, flat_topics(payload))
    outcomes = [
        {"course_code": course_code, "co_no": o["co_no"], "text": o["text"],
         "module_nos": list(o.get("module_nos") or []), "topic_names": list(o.get("topic_names") or [])}
        for o in payload.get("outcomes") or []
    ]
    await run_transaction(
        db,
        """BEGIN TRANSACTION;
        DELETE course_topic WHERE course_code = $code;
        DELETE topic_prerequisite WHERE course_code = $code;
        DELETE course_module WHERE course_code = $code;
        DELETE course_outcome WHERE course_code = $code;
        INSERT INTO course_module $modules;
        INSERT INTO course_topic $topics;
        INSERT INTO topic_prerequisite $prereqs;
        INSERT INTO course_outcome $outcomes;
        COMMIT TRANSACTION;""",
        {"code": course_code, "modules": modules, "topics": topic_rows,
         "prereqs": prereq_rows, "outcomes": outcomes},
    )


async def get_course_topics(course_code: str) -> list[dict[str, Any]]:
    course_code = validate_course_code(course_code)
    db = await get_db()
    res = await db.query(
        "SELECT * FROM course_topic WHERE course_code = $code ORDER BY order_index",
        {"code": course_code},
    )
    if not res:
        return []
    return [
        {
            "id": str(r["id"]) if r.get("id") is not None else None,
            "topic_name": r.get("topic_name", ""),
            "subtopics": r.get("subtopics", []),
            "prerequisites": r.get("prerequisites", []),
            "learning_objectives": r.get("learning_objectives", []),
            "order_index": r.get("order_index", 0),
            "module_no": r.get("module_no"),
            "source_quote": r.get("source_quote") or "",
        }
        for r in res
    ]


async def get_curriculum_structure(course_code: str) -> dict[str, Any]:
    """The approved, live curriculum: modules (with hours) -> topics, and course
    outcomes with the modules/topics each maps to. Never reads drafts."""
    course_code = validate_course_code(course_code)
    db = await get_db()
    module_rows = await db.query(
        "SELECT module_no, title, hours, assessable FROM course_module WHERE course_code = $code ORDER BY module_no",
        {"code": course_code},
    ) or []
    outcome_rows = await db.query(
        "SELECT co_no, text, module_nos, topic_names FROM course_outcome WHERE course_code = $code ORDER BY co_no",
        {"code": course_code},
    ) or []
    topics = await get_course_topics(course_code)
    modules = [
        {"module_no": m["module_no"], "title": m["title"], "hours": m.get("hours"),
         "assessable": m.get("assessable", True), "topics": []}
        for m in module_rows
    ]
    by_no = {m["module_no"]: m for m in modules}
    ungrouped = []
    for t in topics:
        target = by_no.get(t.get("module_no"))
        (target["topics"] if target else ungrouped).append(t)
    if ungrouped:
        # Topics stored before modules existed (#105) or by store_course_topics.
        modules.append({"module_no": None, "title": "Topics", "hours": None, "assessable": True, "topics": ungrouped})
    return {
        "course_code": course_code,
        "has_curriculum": bool(topics or module_rows),
        "modules": modules,
        "outcomes": [
            {"co_no": o["co_no"], "text": o["text"], "module_nos": o.get("module_nos") or [],
             "topic_names": o.get("topic_names") or []}
            for o in outcome_rows
        ],
    }


class UnknownTopicError(ValueError):
    """A topic id that is not one of the course's live topics."""


def _module_label(module_no: Any, title: str | None) -> str:
    if module_no is None:
        return title or ""
    return f"Module {module_no}: {title}" if title else f"Module {module_no}"


async def resolve_topic_ids(course_code: str, topic_ids: list[str]) -> list[dict[str, Any]]:
    """The course's live topics for ``topic_ids`` (request order, duplicates dropped), each as
    ``{id, topic_name, module_no, module_title, label}``. ``label`` is the topic name, or
    "name (Module n: title)" when two resolved topics share a name, so prompts can tell them apart.
    Raises ``UnknownTopicError`` for an id that is not a topic of this course (another course's,
    one replaced by a newer approved curriculum, or garbage)."""
    course_code = validate_course_code(course_code)
    wanted = [str(t).strip() for t in topic_ids if str(t).strip()]
    if not wanted:
        return []
    db = await get_db()
    rows = await db.query(
        "SELECT id, topic_name, module_no FROM course_topic WHERE course_code = $code", {"code": course_code},
    ) or []
    module_rows = await db.query(
        "SELECT module_no, title FROM course_module WHERE course_code = $code", {"code": course_code},
    ) or []
    titles = {m.get("module_no"): m.get("title") for m in module_rows}
    by_id = {str(r["id"]): r for r in rows if r.get("id") is not None}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for tid in wanted:
        if tid in seen:
            continue
        row = by_id.get(tid)
        if row is None:
            raise UnknownTopicError(tid)
        seen.add(tid)
        module_no = row.get("module_no")
        out.append({
            "id": tid,
            "topic_name": row.get("topic_name", ""),
            "module_no": module_no,
            "module_title": _module_label(module_no, titles.get(module_no)) if module_no is not None else "",
        })
    counts: dict[str, int] = {}
    for t in out:
        counts[t["topic_name"]] = counts.get(t["topic_name"], 0) + 1
    for t in out:
        dup = counts[t["topic_name"]] > 1 and t["module_title"]
        t["label"] = f"{t['topic_name']} ({t['module_title']})" if dup else t["topic_name"]
    return out


async def embed_course_topics(course_code: str) -> None:
    """Compute and cache embeddings for all topics in a course."""
    from app.db import get_db
    from app.provider_router import router

    db = await get_db()
    topics = await get_course_topics(course_code)
    for topic in topics:
        text = f"{topic['topic_name']} {' '.join(topic.get('subtopics', []) or [])}"
        try:
            embedding = await router.embed_text(text)
            await db.query(
                "UPDATE course_topic SET embedding = $emb WHERE course_code = $code AND topic_name = $name",
                {"emb": embedding, "code": course_code, "name": topic["topic_name"]}
            )
        except Exception as e:
            logger.warning("Failed to embed topic %s: %s", topic["topic_name"], e)


SECTION_CLASSIFICATION_SCHEMA = {
    "type": "object",
    "properties": {
        "classifications": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "idx": {"type": "integer"},
                    "topic": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "split_at_paragraph": {"type": ["integer", "null"]}
                },
                "required": ["idx", "topic", "confidence"]
            }
        }
    },
    "required": ["classifications"]
}

EXTRA_TOPICS_SCHEMA = {
    "type": "object",
    "properties": {
        "extra_topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "page_range": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                    "description": {"type": "string"}
                },
                "required": ["name", "page_range"]
            }
        }
    },
    "required": ["extra_topics"]
}

CLASSIFY_SECTIONS_PROMPT = """You are classifying sections of a course PDF against the official topic tree.

Course topics:
{course_topics_str}

For each section below, assign the best-matching topic from the list above.
If a section covers content not in any listed topic, set topic to "uncategorized".
If a section clearly covers TWO topics with a clear boundary, set split_at_paragraph to the paragraph index where the split occurs.

Sections:
{sections_str}

Return ONLY valid JSON matching the provided schema."""


def levenshtein(a: str, b: str) -> int:
    m, n = len(a), len(b)
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, n + 1):
            temp = dp[j]
            dp[j] = min(prev + (0 if a[i - 1] == b[j - 1] else 1), dp[j] + 1, dp[j - 1] + 1)
            prev = temp
    return dp[n]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


async def classify_sections_llm(sections: list, course_code: str) -> list[dict] | None:
    """Send sections to LLM for topic classification. Returns [{idx, topic, confidence, split_at_paragraph}]."""
    from app.provider_router import router

    course_topics = await get_course_topics(course_code)
    if not course_topics:
        return None

    topic_lines = []
    for i, t in enumerate(course_topics, 1):
        subs = ", ".join(t.get("subtopics", []) or [])
        topic_lines.append(f"{i}. {t['topic_name']}" + (f" — subtopics: {subs}" if subs else ""))
    course_topics_str = "\n".join(topic_lines)

    sections_str_parts = []
    for i, sec in enumerate(sections):
        text = sec.text
        if len(text) > 4500:
            text = text[:4000] + "\n[...]\n" + text[-500:]
        sections_str_parts.append(
            f"--- Section {i} ---\nHeading: {sec.heading}\nPages: {sec.page_start}-{sec.page_end}\nText:\n{text}"
        )

    async def _classify_batch(batch: list[str]) -> list[dict]:
        sections_str = "\n\n".join(batch)
        messages = [{"role": "user", "content": CLASSIFY_SECTIONS_PROMPT.format(
            course_topics_str=course_topics_str, sections_str=sections_str
        )}]
        for attempt in range(2):
            try:
                result = await router.chat_with_schema(messages, response_schema=SECTION_CLASSIFICATION_SCHEMA, max_tokens=4096,
                                                    purpose="topics")
                classifications = result.get("classifications", result.get(".classifications", []))
                if classifications:
                    return classifications
            except Exception:
                if attempt == 1:
                    return []
        return []

    batches = [sections_str_parts[i:i + 10] for i in range(0, len(sections_str_parts), 10)]
    batch_results = await asyncio.gather(*[_classify_batch(b) for b in batches])
    # Models return the odd malformed entry (no idx, an unknown section, a null topic):
    # skip it, so the section counts as uncategorized instead of failing the ingest.
    all_results = [
        item for sublist in batch_results for item in sublist
        if isinstance(item, dict) and isinstance(item.get("idx"), int) and 0 <= item["idx"] < len(sections)
    ]
    if not all_results:
        return None  # nothing usable: let the caller fall back to embeddings

    valid_topics = {t["topic_name"].lower(): t["topic_name"] for t in course_topics}
    for r in all_results:
        tl = str(r.get("topic") or "").strip().lower()
        if tl in valid_topics:
            r["topic"] = valid_topics[tl]
        else:
            matched = False
            for cl, cn in valid_topics.items():
                # Typos only: two edits turn one short name into another (TCP / UDP).
                if tl and levenshtein(tl, cl) <= min(2, len(cl) // 5):
                    r["topic"] = cn
                    matched = True
                    break
            if not matched:
                r["topic"] = "uncategorized"

    return all_results


async def classify_sections_embedding(sections: list, course_code: str) -> list[dict] | None:
    """Fallback: assign topics via cosine similarity to cached topic embeddings."""
    from app.db import get_db
    from app.provider_router import router

    db = await get_db()
    topics = await db.query(
        "SELECT topic_name, embedding FROM course_topic WHERE course_code = $code AND embedding != NONE",
        {"code": course_code}
    )
    if not topics:
        return None

    results = []
    for i, sec in enumerate(sections):
        sec_emb = await router.embed_text(sec.text[:32000])
        best_topic = "uncategorized"
        best_sim = 0.0
        for t in topics:
            sim = cosine_similarity(sec_emb, t["embedding"])
            if sim > best_sim:
                best_sim = sim
                best_topic = t["topic_name"]
        results.append({
            "idx": i,
            "topic": best_topic if best_sim > 0.5 else "uncategorized",
            "confidence": "high" if best_sim > 0.7 else "medium" if best_sim > 0.5 else "low",
            "split_at_paragraph": None,
        })

    return results


def resolve_topic_boundaries(sections: list, classifications: list[dict]) -> list[dict]:
    """Convert sections + classifications into topic regions. Handles splits and merges adjacent same-topic."""
    class_map = {c["idx"]: c for c in classifications}
    regions = []
    for i, sec in enumerate(sections):
        c = class_map.get(i, {"topic": "uncategorized", "confidence": "low", "split_at_paragraph": None})
        topic = c.get("topic", "uncategorized")
        split = c.get("split_at_paragraph")
        if isinstance(split, int) and split > 0:
            paragraphs = sec.text.split("\n\n")
            if split < len(paragraphs):
                text_a = "\n\n".join(paragraphs[:split])
                text_b = "\n\n".join(paragraphs[split:])
                regions.append({"topic": topic, "heading": sec.heading, "page_start": sec.page_start, "page_end": sec.page_end, "text": text_a})
                marks = re.findall(r"\[Page (\d+)\]", text_a)
                page_b = int(marks[-1]) if marks else sec.page_start
                regions.append({"topic": "uncategorized", "heading": sec.heading + " (cont.)", "page_start": page_b, "page_end": sec.page_end, "text": text_b})
                continue
        regions.append({"topic": topic, "heading": sec.heading, "page_start": sec.page_start, "page_end": sec.page_end, "text": sec.text})

    merged = []
    for r in regions:
        if merged and merged[-1]["topic"] == r["topic"]:
            merged[-1]["text"] += "\n\n" + r["text"]
            merged[-1]["page_end"] = r["page_end"]
        else:
            merged.append(dict(r))
    return merged


async def extract_extra_topics_llm(unmatched_texts: list[dict], course_code: str) -> list[dict]:
    """Batch uncategorized sections and ask LLM for topic suggestions."""
    if not unmatched_texts:
        return []
    from app.provider_router import router
    batch_text = "\n\n".join(
        f"--- Chunk from pages {t['page_start']}-{t['page_end']} ---\n{t['text'][:1000]}"
        for t in unmatched_texts
    )
    messages = [
        {"role": "user", "content": (
            "These text fragments from a course PDF don't match any known curriculum topics. "
            f"Suggest 1-3 topic names that describe what they cover. Course code: {course_code}.\n\n{batch_text}"
        )}
    ]
    for attempt in range(2):
        try:
            result = await router.chat_with_schema(messages, response_schema=EXTRA_TOPICS_SCHEMA, max_tokens=1024,
                                                purpose="topics")
            extras = result.get("extra_topics", result.get(".extra_topics", []))
            return extras
        except Exception:
            if attempt == 1:
                return []
    return []


async def get_topic_coverage(course_code: str) -> dict[str, Any]:
    topics = await get_course_topics(course_code)
    db = await get_db()
    res = await db.query(
        "SELECT topic, count() as cnt FROM text_chunk WHERE course_code = $code GROUP BY topic",
        {"code": course_code},
    )
    covered = {r["topic"]: r["cnt"] for r in res} if res else {}

    result = []
    for t in topics:
        name = t["topic_name"]
        chunk_count = covered.get(name, 0)
        status = "covered" if chunk_count > 0 else "missing"
        result.append({
            "topic_name": name,
            "status": status,
            "chunk_count": chunk_count,
            "subtopics": t["subtopics"],
            "module_no": t.get("module_no"),
        })

    return {
        "course_code": course_code,
        "total_topics": len(topics),
        "covered": sum(1 for r in result if r["status"] == "covered"),
        "missing": sum(1 for r in result if r["status"] == "missing"),
        "topics": result,
    }


async def classify_sections_fallback(sections: list, course_code: str) -> list[dict]:
    """Fallback classification when no curriculum topics exist.
    Uses simple keyword matching on section headings to assign generic topics."""
    topic_keywords = {
        "introduction": "Introduction",
        "overview": "Overview",
        "summary": "Summary",
        "conclusion": "Conclusion",
        "basics": "Basics",
        "fundamentals": "Fundamentals",
        "advanced": "Advanced",
        "definition": "Definitions",
        "example": "Examples",
        "exercise": "Exercises",
        "problem": "Problems",
        "solution": "Solutions",
        "theory": "Theory",
        "practice": "Practice",
        "lab": "Lab Work",
        "assignment": "Assignments",
        "quiz": "Quiz",
        "test": "Test",
        "exam": "Exam",
        "homework": "Homework",
        "reference": "References",
        "appendix": "Appendix",
        "chapter": "Chapter",
        "lesson": "Lesson",
        "unit": "Unit",
        "part": "Part",
        "section": "Section",
        "topic": "Topic",
        "content": "Content",
        "material": "Material",
        "notes": "Notes",
        "lecture": "Lecture",
        "discussion": "Discussion",
        "question": "Questions",
        "answer": "Answers",
        "review": "Review",
        "feedback": "Feedback",
        "project": "Project",
        "research": "Research",
        "case study": "Case Study",
        "methodology": "Methodology",
        "results": "Results",
        "analysis": "Analysis",
        "background": "Background",
        "motivation": "Motivation",
        "objectives": "Objectives",
        "goals": "Goals",
        "outline": "Outline",
        "agenda": "Agenda",
        "schedule": "Schedule",
        "timeline": "Timeline",
        "bibliography": "Bibliography",
        "glossary": "Glossary",
        "index": "Index",
        "preface": "Preface",
        "foreword": "Foreword",
        "acknowledgments": "Acknowledgments",
        "epilogue": "Epilogue",
        "prologue": "Prologue",
    }

    # Whole words only: "lab" is not in "available", nor "part" in "particle".
    patterns = [(re.compile(rf"\b{re.escape(k)}(?:s|es)?\b"), name) for k, name in topic_keywords.items()]

    results = []
    for i, sec in enumerate(sections):
        heading_lower = sec.heading.lower()
        text_lower = sec.text.lower()[:500]

        topic_found = None
        for pattern, topic_name in patterns:
            if pattern.search(heading_lower):
                topic_found = topic_name
                break

        if not topic_found:
            for pattern, topic_name in patterns:
                if pattern.search(text_lower):
                    topic_found = topic_name
                    break

        if not topic_found:
            if i == 0:
                topic_found = "Introduction"
            elif i == len(sections) - 1:
                topic_found = "Conclusion"
            else:
                topic_found = f"Section {i+1}"

        results.append({
            "idx": i,
            "topic": topic_found,
            "confidence": "low",
            "split_at_paragraph": None,
        })

    return results
