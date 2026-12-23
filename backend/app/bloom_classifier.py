"""Classifies student questions into Bloom's Taxonomy levels via LLM."""

from app.cache import TTLCache
from app.llm_json import safe_json_parse
from app.provider_router import router as client

CLASSIFY_PROMPT = """Classify this student question into one Bloom's Taxonomy cognitive level.

1 = Remember: recall facts, definitions, lists
2 = Understand: explain, summarize, interpret
3 = Apply: use in new situation, solve problems
4 = Analyze: compare, contrast, find patterns, break down
5 = Evaluate: judge, critique, justify, defend
6 = Create: design, construct, invent, generate new ideas

Return ONLY a single integer (1-6).

Question: {text}"""

CLASSIFY_BATCH_PROMPT = """Classify each of the following student questions into one Bloom's Taxonomy cognitive level.

1 = Remember: recall facts, definitions, lists
2 = Understand: explain, summarize, interpret
3 = Apply: use in new situation, solve problems
4 = Analyze: compare, contrast, find patterns, break down
5 = Evaluate: judge, critique, justify, defend
6 = Create: design, construct, invent, generate new ideas

Return ONLY a JSON array of integers (1-6). One entry per question, in the same order.

Questions:
{text}"""

_bloom_cache = TTLCache(ttl_seconds=24 * 3600, max_entries=5000)


async def classify_bloom_level(question: str) -> int | None:
    cached = _bloom_cache.get(question)
    if cached is not None:
        return cached
    try:
        response = await client.chat(
            [{"role": "user", "content": CLASSIFY_PROMPT.format(text=question)}],
            temperature=0.1,
            max_tokens=10,
            purpose="bloom",
        )
        cleaned = response.strip()
        level = int(cleaned)
        if 1 <= level <= 6:
            _bloom_cache.set(question, level)
            return level
    except (ValueError, TypeError):
        pass
    return None


async def classify_bloom_levels(questions: list[str]) -> list[int | None]:
    if not questions:
        return []

    results: dict[str, int] = {q: lvl for q in questions if (lvl := _bloom_cache.get(q)) is not None}
    unclassified = [q for q in dict.fromkeys(questions) if q not in results]

    if unclassified:
        numbered = "\n".join(f"{i+1}. {q}" for i, q in enumerate(unclassified))
        try:
            response = await client.chat(
                [{"role": "user", "content": CLASSIFY_BATCH_PROMPT.format(text=numbered)}],
                temperature=0.1,
                max_tokens=max(100, 8 * len(unclassified)),
                purpose="bloom",
            )
            parsed = safe_json_parse(response)
            # A list of another length can't be matched to its questions.
            if isinstance(parsed, list) and len(parsed) == len(unclassified):
                for q, level in zip(unclassified, parsed):
                    if type(level) is int and 1 <= level <= 6:
                        _bloom_cache.set(q, level)
                        results[q] = level
        except (ValueError, TypeError):
            pass

    return [results.get(q) for q in questions]
