from typing import List

from app.knowledge_state import BLOOM_LABELS
from app.provider_router import router as client


def build_paper_prompt(
    course_code: str,
    total_marks: int,
    difficulty: str,
    topics: List[str],
    chunks: List[dict],
    sections: List[dict],
    duration_mins: int = 180,
    bloom_levels: list[int] | None = None,
    topic_distribution: dict | None = None,
    difficulty_distribution: dict | None = None,
) -> tuple[str, dict]:
    context_text = "\n\n".join(
        f"Source: {c['source_title']} (Page {c['page']})\nContent: {c['text']}" for c in chunks
    )

    bloom_instruction = ""
    if bloom_levels:
        labels = [BLOOM_LABELS.get(bl, f"Level {bl}") for bl in bloom_levels]
        bloom_instruction = f"\n- Distribute questions across these Bloom's levels: {', '.join(labels)}."

    section_lines = []
    for section in sections:
        marks = section["count"] * section["marks_per_question"]
        section_lines.append(
            f"- {section['name']} ({section['question_type']}): exactly {section['count']} questions, "
            f"{section['marks_per_question']} marks each ({marks} marks)"
        )

    topic_text = ", ".join(topics) if topics else "the full course"
    topic_dist = ""
    if topic_distribution:
        topic_dist = "\n- Topic marks distribution: " + ", ".join(
            f"{topic}: {marks}" for topic, marks in topic_distribution.items()
        )
    difficulty_dist = ""
    if difficulty_distribution:
        difficulty_dist = "\n- Difficulty distribution: " + ", ".join(
            f"{level}: {pct}%" for level, pct in difficulty_distribution.items()
        )

    prompt = f"""
    You are an expert academic examiner. Generate a structured question paper for the course {course_code}.

    Duration: {duration_mins} minutes
    Total Marks: {total_marks}
    Overall Difficulty: {difficulty}
    Topics to cover: {topic_text}

    Use the following provided course material as the primary source for all questions:
    {context_text}

    Blueprint (must match exactly):
{chr(10).join(section_lines)}

    Rules:
    - Every section must contain exactly the requested number of questions and marks.
    - Use Bloom's Taxonomy (Remember, Understand, Apply, Analyze, Evaluate, Create).
    - MCQ sections need exactly four options and one correct answer.
    - Short and long answers need a concise model answer / marking points.
    - Do not repeat a question within the paper.
    - Set "topic" on every question to the topic it tests.
    - Marks must add up to exactly {total_marks}.{bloom_instruction}{topic_dist}{difficulty_dist}

    Return JSON:
    {{"course_code":"...","total_marks":{total_marks},"duration_mins":{duration_mins},"sections":[
      {{"name":"Section A","question_type":"mcq","questions":[
        {{"question":"...","options":["first option","second option","third option","fourth option"],"answer":"first option","marks":2,"taxonomy":"Remember","difficulty":"Easy","topic":"..."}}
      ]}}
    ]}}
    """

    schema = {
        "type": "object",
        "properties": {
            "course_code": {"type": "string"},
            "total_marks": {"type": "integer"},
            "duration_mins": {"type": "integer"},
            "sections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "question_type": {"type": "string", "enum": ["mcq", "short_answer", "long_answer"]},
                        "questions": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "question": {"type": "string"},
                                    "options": {"type": "array", "items": {"type": "string"}},
                                    "answer": {"type": "string"},
                                    "marks": {"type": "integer"},
                                    "taxonomy": {"type": "string"},
                                    "difficulty": {"type": "string"},
                                    "topic": {"type": "string"},
                                },
                                "required": ["question", "answer", "marks", "taxonomy"],
                            },
                        },
                    },
                    "required": ["name", "question_type", "questions"],
                },
            },
        },
        "required": ["course_code", "total_marks", "sections"],
    }
    return prompt, schema


def validate_paper(paper: dict, sections: List[dict]) -> None:
    """Raise ValueError unless the generated paper matches the blueprint exactly."""
    if not isinstance(paper, dict):
        raise ValueError("Paper response is not an object")
    generated_sections = paper.get("sections")
    if not isinstance(generated_sections, list) or len(generated_sections) != len(sections):
        raise ValueError(f"Expected {len(sections)} sections, got {len(generated_sections or [])}")

    expected_total = 0
    for spec, generated in zip(sections, generated_sections):
        expected_total += spec["count"] * spec["marks_per_question"]
        questions = generated.get("questions") or []
        if generated.get("question_type") != spec["question_type"]:
            raise ValueError(f"{spec['name']}: expected type {spec['question_type']}")
        if len(questions) != spec["count"]:
            raise ValueError(f"{spec['name']}: expected {spec['count']} questions, got {len(questions)}")
        for index, question in enumerate(questions, 1):
            if not str(question.get("question", "")).strip():
                raise ValueError(f"{spec['name']} Q{index}: missing question text")
            if question.get("marks") != spec["marks_per_question"]:
                raise ValueError(f"{spec['name']} Q{index}: expected {spec['marks_per_question']} marks")
            if not str(question.get("answer", "")).strip():
                raise ValueError(f"{spec['name']} Q{index}: missing answer key")
            if spec["question_type"] == "mcq":
                options = question.get("options")
                if not isinstance(options, list) or len(options) != 4:
                    raise ValueError(f"{spec['name']} Q{index}: MCQ needs 4 options")

    if paper.get("total_marks") != expected_total:
        raise ValueError(f"Expected total {expected_total} marks, got {paper.get('total_marks')}")


async def generate_paper(
    course_code: str,
    total_marks: int,
    difficulty: str,
    topics: List[str],
    chunks: List[dict],
    sections: List[dict],
    duration_mins: int = 180,
    bloom_levels: list[int] | None = None,
    topic_distribution: dict | None = None,
    difficulty_distribution: dict | None = None,
):
    prompt, schema = build_paper_prompt(
        course_code=course_code,
        total_marks=total_marks,
        difficulty=difficulty,
        topics=topics,
        chunks=chunks,
        sections=sections,
        duration_mins=duration_mins,
        bloom_levels=bloom_levels,
        topic_distribution=topic_distribution,
        difficulty_distribution=difficulty_distribution,
    )
    messages = [
        {"role": "system", "content": "You are a helpful assistant that generates academic question papers in JSON format."},
        {"role": "user", "content": prompt},
    ]

    last_error: ValueError | None = None
    for _ in range(2):
        paper = await client.chat_with_schema(messages, schema, purpose="paper")
        if isinstance(paper, dict):
            paper["course_code"] = course_code
            paper["total_marks"] = total_marks
            paper["duration_mins"] = duration_mins
        try:
            validate_paper(paper, sections)
            return paper
        except ValueError as e:
            last_error = e
            messages.append({"role": "assistant", "content": str(paper)})
            messages.append({"role": "user", "content": f"That paper violated the blueprint: {e}. Regenerate it exactly."})
    raise last_error or ValueError("Paper generation failed")


def _question_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"}},
            "answer": {"type": "string"},
        },
        "required": ["question", "answer"],
    }


def validate_question(question: dict, question_type: str) -> None:
    if not isinstance(question, dict):
        raise ValueError("Question response is not an object")
    if not str(question.get("question", "")).strip():
        raise ValueError("missing question text")
    if not str(question.get("answer", "")).strip():
        raise ValueError("missing answer key")
    if question_type == "mcq":
        options = question.get("options")
        if not isinstance(options, list) or len(options) != 4:
            raise ValueError("MCQ needs 4 options")


async def generate_question(
    course_code: str,
    question_type: str,
    marks: int,
    taxonomy: str,
    difficulty: str,
    topic: str,
    chunks: List[dict],
    avoid: List[str],
) -> dict:
    """One replacement question for a saved paper (#170): same section type, marks, Bloom level,
    difficulty and topic as the question it replaces, and different from the paper's others."""
    context_text = "\n\n".join(
        f"Source: {c.get('source_title', '')} (Page {c.get('page', '')})\nContent: {c.get('text', '')}" for c in chunks
    )
    avoid_text = "\n".join(f"- {q}" for q in avoid if q) or "- (none)"
    kind = {"mcq": "multiple-choice", "short_answer": "short-answer", "long_answer": "long-answer"}.get(
        question_type, question_type
    )
    mcq_rule = "\n    - Give exactly four options; the answer must be the text of the correct option." \
        if question_type == "mcq" else "\n    - Give a concise model answer / marking points."
    prompt = f"""
    You are an expert academic examiner for the course {course_code}. Write ONE new {kind} question.

    Marks: {marks}
    Bloom's level: {taxonomy or "any"}
    Difficulty: {difficulty or "Medium"}
    Topic: {topic or "the full course"}

    Use the following course material as the primary source:
    {context_text}

    The paper already has these questions; the new one must be different from all of them:
{avoid_text}

    Rules:
    - The question must test the given topic at the given Bloom's level and suit {marks} marks.{mcq_rule}

    Return JSON: {{"question":"...","options":[...],"answer":"..."}}
    """
    messages = [
        {"role": "system", "content": "You are a helpful assistant that writes academic exam questions in JSON format."},
        {"role": "user", "content": prompt},
    ]
    last_error: ValueError | None = None
    for _ in range(2):
        question = await client.chat_with_schema(messages, _question_schema(), purpose="paper")
        try:
            validate_question(question, question_type)
        except ValueError as e:
            last_error = e
            messages.append({"role": "assistant", "content": str(question)})
            messages.append({"role": "user", "content": f"That question was invalid: {e}. Write it again."})
            continue
        result = {
            "question": str(question["question"]).strip(),
            "answer": str(question["answer"]).strip(),
            "marks": marks,
            "taxonomy": taxonomy,
            "difficulty": difficulty,
            "topic": topic,
        }
        if question_type == "mcq":
            result["options"] = [str(o) for o in question["options"]]
        return result
    raise last_error or ValueError("Question generation failed")
