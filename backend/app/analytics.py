import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from app.config import settings
from app.db import SurrealDBManager
from app.topics import get_topic_coverage
from app.validation import (
    MAX_QUESTION_LENGTH,
    sanitize_text,
    validate_course_code,
)

# What the course views need from query_log: never user_id, and not the bulky per-turn trace.
_LOG_FIELDS = "id, course_code, question, topic, timestamp, out_of_scope"
MAX_QUESTION_ROWS = 500  # newest questions returned by the list endpoints
ACTIVITY_DAYS = 84         # how far back a student's day-by-day activity goes (12 weeks)
MIN_CLASS_SIZE = 3         # fewer students than this and an average could point at one of them


def _limit(limit: int | None) -> str:
    return f" LIMIT {int(limit)}" if limit is not None else ""


def _compute_streak(days: list[date], today: date | None = None) -> int:
    """Consecutive active UTC days up to now. Like rewards.current_streak, it stays alive until the
    end of the day after the last activity, then drops to 0."""
    today = today or datetime.now(timezone.utc).date()
    unique = sorted({d for d in days if d is not None})
    if not unique or unique[-1] < today - timedelta(days=1):
        return 0
    streak, ref = 1, unique[-1]
    for d in reversed(unique[:-1]):
        if ref - d == timedelta(days=1):
            streak += 1
            ref = d
        else:
            break
    return streak


def _serialize_query_log(r: dict) -> dict:
    return {
        "id": str(r["id"]),
        "course_code": r["course_code"],
        "question": r["question"],
        "timestamp": str(r.get("timestamp")) if r.get("timestamp") else None,
        "out_of_scope": r.get("out_of_scope", False),
    }


async def get_course_mastery(user_email: str, course_code: str) -> float:
    """Forgetting-adjusted mastery over the topics practised so far."""
    from app.knowledge_state import KnowledgeStateManager, course_mastery, topic_mastery

    ks = KnowledgeStateManager()
    states = await ks.get_student_course_states(user_email, course_code)
    if not states:
        return 0.0
    return course_mastery(topic_mastery(states, forget_scale=await ks.get_forget_scale(user_email)))


async def _activity(user_email: str) -> dict[date, dict[str, int]]:
    """UTC day -> questions asked to the tutor and quiz/flashcard answers given, for the days with any."""
    db = await SurrealDBManager.get_db()
    days: dict[date, dict[str, int]] = {}
    for table, col, kind in (("query_log", "user_id", "asked"), ("question_log", "student_id", "answered")):
        rows = await db.query(
            f"SELECT time::format(timestamp, '%Y-%m-%d') AS day, count() AS n FROM {table} "
            f"WHERE {col} = $uid GROUP BY day",
            {"uid": user_email},
        ) or []
        for r in rows:
            if r.get("day"):
                days.setdefault(date.fromisoformat(r["day"]), {"asked": 0, "answered": 0})[kind] = int(r["n"])
    return days


async def get_student_stats(user_email: str) -> dict:
    from app.knowledge_state import KnowledgeStateManager, course_mastery, topic_mastery

    db = await SurrealDBManager.get_db()
    enrolled = await db.query(
        "SELECT course_code FROM enrollment WHERE student_id = $uid",
        {"uid": user_email},
    ) or []
    course_codes = list(dict.fromkeys(r["course_code"] for r in enrolled if r.get("course_code")))

    quiz_rows = await db.query(
        "SELECT course_code, count() AS cnt FROM quiz WHERE user_id = $uid GROUP BY course_code",
        {"uid": user_email},
    ) or []
    quizzes = {r["course_code"]: r["cnt"] for r in quiz_rows}
    states_by_course: dict[str, list[dict]] = defaultdict(list)
    for row in await db.query("SELECT * FROM knowledge_state WHERE student_id = $uid", {"uid": user_email}) or []:
        states_by_course[row.get("course_code")].append(row)
    scale = await KnowledgeStateManager().get_forget_scale(user_email)

    course_stats = [
        {"course_code": cc,
         "overall_mastery": course_mastery(topic_mastery(states_by_course.get(cc, []), forget_scale=scale)),
         "quizzes_taken": quizzes.get(cc, 0)}
        for cc in course_codes
    ]
    active = await _activity(user_email)
    since = datetime.now(timezone.utc).date() - timedelta(days=ACTIVITY_DAYS - 1)
    return {
        "courses": course_stats,
        "total_quizzes": sum(c["quizzes_taken"] for c in course_stats),
        "current_streak": _compute_streak(list(active)),
        "active_days": len(active),
        "activity": [{"day": d.isoformat(), **active[d]} for d in sorted(active) if d >= since],
    }


async def get_student_course_map(user_email: str, course_code: str) -> dict:
    from app.knowledge_state import KnowledgeStateManager, course_mastery, topic_mastery
    from app.learning_path import TopicPrerequisiteGraph
    from app.topics import get_course_topics

    ksm = KnowledgeStateManager()
    states = await ksm.get_student_course_states(user_email, course_code)
    scale = await ksm.get_forget_scale(user_email)
    agg = topic_mastery(states, forget_scale=scale)
    threshold = settings.MASTERY_THRESHOLD

    topic_list = []
    for t in await get_course_topics(course_code):
        name = t["topic_name"]
        mastery = agg.get(name, {}).get("mastery", 0.0)
        attempts = agg.get(name, {}).get("attempts", 0)
        topic_list.append({
            "topic_id": name,
            "topic_name": name,
            "mastery_score": mastery,
            "module_no": t.get("module_no"),
            "prerequisites": t.get("prerequisites", []),
            "status": "not_started" if not attempts else "mastered" if mastery >= threshold else "in_progress",
            "attempts": attempts,
        })

    candidates = await TopicPrerequisiteGraph().get_zpd_candidates(
        user_email, course_code, mastery_threshold=threshold, states=states, forget_scale=scale)
    if not candidates:
        # ponytail: no prereq graph — fall back to lowest-mastery unmastered topics
        not_mastered = sorted(
            (t for t in topic_list if t["status"] != "mastered"),
            key=lambda t: t["mastery_score"],
        )
        candidates = [{"topic_id": t["topic_name"], "priority": 1.0} for t in not_mastered[:5]]

    return {
        "course_code": course_code,
        "overall_mastery": course_mastery(agg),
        "topics": topic_list,
        "next": candidates,
    }


async def log_query(
    question: str,
    course_code: str,
    response: str,
    cited_sources: list = None,
    user_id: str = "",
):
    course_code = validate_course_code(course_code)
    question = sanitize_text(question, MAX_QUESTION_LENGTH)

    refusal_phrase = "This topic is not covered"
    out_of_scope = refusal_phrase in response

    db = await SurrealDBManager.get_db()
    await db.query(
        "CREATE query_log CONTENT { user_id: $uid, course_code: $code, question: $q, response_preview: $preview, out_of_scope: $oos, cited_sources: $sources }",
        {
            "uid": user_id,
            "code": course_code,
            "q": question,
            "preview": response[:200],
            "oos": out_of_scope,
            "sources": cited_sources or [],
        },
    )


async def get_unanswered_questions(course_code: str, limit: int | None = MAX_QUESTION_ROWS):
    """Out-of-scope questions, newest first. `limit=None` returns all of them (the report export)."""
    course_code = validate_course_code(course_code)
    db = await SurrealDBManager.get_db()
    result = await db.query(
        f"SELECT {_LOG_FIELDS} FROM query_log WHERE course_code = $code AND out_of_scope = true "
        f"ORDER BY timestamp DESC{_limit(limit)}",
        {"code": course_code},
    )
    rows = result if result else []
    return [_serialize_query_log(r) for r in rows]


async def get_coverage(course_code: str):
    course_code = validate_course_code(course_code)
    db = await SurrealDBManager.get_db()
    result = await db.query(
        "SELECT cited_sources FROM query_log WHERE course_code = $code",
        {"code": course_code},
    )
    rows = result if result else []
    doc_hits = {}
    for r in rows:
        sources = r.get("cited_sources") or []
        for src in sources:
            title = src.get("source_title") if isinstance(src, dict) else str(src)
            if title:
                doc_hits[title] = doc_hits.get(title, 0) + 1
    return doc_hits


def _topic_hits(topics: list[str], course_logs: list) -> dict[str, int]:
    """Questions per syllabus topic: the planner assigned the topic, or the question names it as a
    whole phrase (so a topic called "C" does not match every question containing the letter)."""
    # Many students ask the same thing: match each distinct (topic, question) pair once.
    asked = Counter(
        (str(log.get("topic") or "").lower(), str(log.get("question") or "").lower()) for log in course_logs
    )
    hits = {}
    for topic in topics:
        name = topic.strip().lower()
        if not name:
            hits[topic] = 0
            continue
        phrase = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")
        hits[topic] = sum(n for (planned, q), n in asked.items() if planned == name or phrase.search(q))
    return hits


async def _compute_topic_insights(course_code: str, course_logs: list) -> dict:
    """Coverage gaps: topics without materials that students ask about (`weak_topics`, most asked
    first), and those nobody has asked about yet (`suggested_revision`)."""
    topics = (await get_topic_coverage(course_code)).get("topics", [])
    uncovered = [t["topic_name"] for t in topics if t.get("status") != "covered"]
    hits = _topic_hits(uncovered, course_logs)
    return {
        "weak_topics": sorted((t for t in uncovered if hits[t]), key=lambda t: -hits[t]),
        "suggested_revision": [t for t in uncovered if not hits[t]],
        "topic_coverage": topics,
    }


def _day(ts) -> str | None:
    """UTC day of a query_log timestamp."""
    try:
        parsed = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo:
        parsed = parsed.astimezone(timezone.utc)
    return parsed.strftime("%Y-%m-%d")


async def _summarize_query_logs(course_code: str, course_logs: list) -> dict:
    """`course_logs` must be newest first."""
    top_questions = Counter(row["question"] for row in course_logs).most_common(10)
    days = Counter(d for d in (_day(row.get("timestamp")) for row in course_logs) if d)
    insights = await _compute_topic_insights(course_code, course_logs)

    return {
        "top_questions": [{"question": q, "count": c} for q, c in top_questions],
        "questions_per_day": dict(days),
        "weak_topics": insights["weak_topics"],
        "suggested_revision": insights["suggested_revision"],
        "topic_coverage": insights["topic_coverage"],
        "recent_questions": [_serialize_query_log(r) for r in course_logs[:10]],
    }


async def get_analytics(course_code: str):
    course_code = validate_course_code(course_code)
    db = await SurrealDBManager.get_db()
    result = await db.query(
        f"SELECT {_LOG_FIELDS} FROM query_log WHERE course_code = $code ORDER BY timestamp DESC",
        {"code": course_code},
    )
    summary = await _summarize_query_logs(course_code, result if result else [])
    summary["feedback"] = await get_feedback_stats(course_code)
    return summary


async def get_feedback_stats(course_code: str) -> dict:
    db = await SurrealDBManager.get_db()
    rows = await db.query(
        "SELECT topic, helpful FROM chat_message "
        "WHERE course_code = $code AND message_role = 'assistant' AND helpful != NONE",
        {"code": course_code},
    )
    by_topic: dict[str, dict] = {}
    for row in rows or []:
        topic = row.get("topic") or "general"
        stats = by_topic.setdefault(topic, {"topic": topic, "total": 0, "helpful": 0})
        stats["total"] += 1
        if row.get("helpful"):
            stats["helpful"] += 1

    topics = []
    for stats in by_topic.values():
        stats["percent"] = round(stats["helpful"] * 100 / stats["total"], 1) if stats["total"] else 0.0
        topics.append(stats)
    topics.sort(key=lambda s: s["percent"])

    total = sum(s["total"] for s in topics)
    helpful = sum(s["helpful"] for s in topics)
    return {
        "total": total,
        "helpful": helpful,
        "percent": round(helpful * 100 / total, 1) if total else None,
        "by_topic": topics,
    }


async def get_my_analytics(user_email: str, course_code: str):
    from app.adaptive import due_topics
    from app.knowledge_state import KnowledgeStateManager, bloom_mastery, topic_mastery

    course_code = validate_course_code(course_code)
    db = await SurrealDBManager.get_db()
    result = await db.query(
        f"SELECT {_LOG_FIELDS} FROM query_log WHERE course_code = $code AND user_id = $uid ORDER BY timestamp DESC",
        {"code": course_code, "uid": user_email},
    )
    summary = await _summarize_query_logs(course_code, result if result else [])
    # For a student, "weak" and "revise" come from the learner model, not from question counts.
    ks = KnowledgeStateManager()
    states = await ks.get_student_course_states(user_email, course_code)
    scale = await ks.get_forget_scale(user_email)
    agg = topic_mastery(states, forget_scale=scale)
    summary["bloom_mastery"] = bloom_mastery(states, scale)
    summary["weak_topics"] = sorted(
        (t for t, v in agg.items() if v["attempts"] and v["mastery"] < settings.MASTERY_THRESHOLD),
        key=lambda t: agg[t]["mastery"])
    summary["suggested_revision"] = [d["topic"] for d in due_topics(states, datetime.now(timezone.utc), scale)]
    return summary


async def get_class_mastery(course_code: str) -> dict:
    """How well the class knows each topic it has practised, weakest first.

    Averages only: a topic (or Bloom level) practised by fewer than MIN_CLASS_SIZE students is
    counted in `hidden_topics` instead, so no figure describes one or two students."""
    from app.knowledge_state import bloom_mastery, topic_mastery
    from app.topics import get_course_topics

    db = await SurrealDBManager.get_db()
    rows = await db.query(
        "SELECT * FROM knowledge_state WHERE course_code = $code "
        "AND student_id IN (SELECT VALUE student_id FROM enrollment WHERE course_code = $code)",
        {"code": course_code},
    ) or []
    enrolled = await db.query(
        "SELECT count() AS n FROM enrollment WHERE course_code = $code GROUP ALL", {"code": course_code}) or []
    by_student: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_student[r["student_id"]].append(r)
    scales = {
        r["student_id"]: float(r["forget_scale"])
        for r in await db.query("SELECT student_id, forget_scale FROM learner_profile WHERE student_id IN $ids",
                                {"ids": list(by_student)}) or []
        if r.get("forget_scale") is not None
    }
    topics: dict[str, list[float]] = defaultdict(list)
    levels: dict[int, list[float]] = defaultdict(list)
    practised = 0
    for student, states in by_student.items():
        scale = scales.get(student, 1.0)
        known = {t: v["mastery"] for t, v in topic_mastery(states, forget_scale=scale).items() if v["attempts"]}
        practised += bool(known)
        for topic, m in known.items():
            topics[topic].append(m)
        for level, m in bloom_mastery(states, scale).items():
            levels[level].append(m)

    names = {t["topic_name"]: t.get("module_no") for t in await get_course_topics(course_code)}
    current = {t: v for t, v in topics.items() if not names or t in names}
    shown = [
        {"topic": t, "module_no": names.get(t), "students": len(v), "mastery": round(sum(v) / len(v), 3)}
        for t, v in current.items() if len(v) >= MIN_CLASS_SIZE
    ]
    return {
        "course_code": course_code,
        "students": int(enrolled[0]["n"]) if enrolled else 0,
        # One or two active students are not named by a number either.
        "practising": practised if practised >= MIN_CLASS_SIZE or not practised else None,
        "min_students": MIN_CLASS_SIZE,
        "topics": sorted(shown, key=lambda t: (t["mastery"], t["topic"])),
        "hidden_topics": len(current) - len(shown),
        "bloom_mastery": {lvl: round(sum(v) / len(v), 3) for lvl, v in sorted(levels.items())
                          if len(v) >= MIN_CLASS_SIZE},
    }


async def get_all_questions(course_code: str, limit: int | None = MAX_QUESTION_ROWS):
    """The course's questions, newest first."""
    course_code = validate_course_code(course_code)
    db = await SurrealDBManager.get_db()
    result = await db.query(
        f"SELECT {_LOG_FIELDS} FROM query_log WHERE course_code = $code ORDER BY timestamp DESC{_limit(limit)}",
        {"code": course_code},
    )
    rows = result if result else []
    return [_serialize_query_log(r) for r in rows]
