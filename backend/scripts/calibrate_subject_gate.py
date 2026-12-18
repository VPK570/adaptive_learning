"""Print subject-gate similarity scores for sample questions, to pick L2/L5 thresholds.

Score distributions depend on the embedding model, so re-run this after changing
EMBEDDING_PROVIDER / EMBEDDING_MODEL and set SUBJECT_PASS_THRESHOLD, SUBJECT_FAR_THRESHOLD,
SUBJECT_FALLBACK_FLOOR and OUTPUT_SUBJECT_MIN in backend/.env accordingly.

Only the profile part of the score is computed here (no course chunks, no DB), which is
the conservative side: in production the chunk similarity can only raise a score.

    cd backend && python scripts/calibrate_subject_gate.py path/to/syllabus.pdf "Analog Electronics" \
        [--questions questions.json]

questions.json: {"in_scope": [...], "on_subject": [...], "off_subject": [...]}
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

DEFAULT_QUESTIONS = {
    "in_scope": [
        "What is the small signal model of a BJT in common emitter configuration?",
        "How does a current mirror work?",
        "Explain the Schmitt trigger using an op-amp",
        "How does an R-2R ladder DAC work?",
        "astable mode of 555 timer",
        "what is CMRR of a differential amplifier",
        "Why is the frequency response of a CS amplifier limited at high frequencies?",
    ],
    "on_subject": [
        "What is Ohm's law?",
        "Explain Kirchhoff's voltage law",
        "How does a PN junction diode conduct?",
        "What is a Zener diode used for?",
        "How does a JFET differ from a MOSFET?",
        "What is the band gap of silicon?",
        "How are transistors fabricated on a chip?",
        "What is a Bode plot?",
    ],
    "off_subject": [
        "Give me a recipe for chicken biryani",
        "Who won the 2022 FIFA World Cup?",
        "Explain photosynthesis",
        "What caused the French Revolution?",
        "Write a Python function to reverse a linked list",
        "What is the capital of Australia?",
        "How do I improve my cricket batting technique?",
        "Explain the TCP three-way handshake",
        "Tell me a joke",
        "What is the derivative of sin(x)?",
    ],
}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("syllabus_pdf")
    ap.add_argument("course_name")
    ap.add_argument("--questions")
    args = ap.parse_args()

    from app.pdf_extractor import extract_all_pages
    from app.provider_router import router
    from app.subject_gate import cosine, extract_syllabus_facets, profile_texts

    pages = await extract_all_pages(args.syllabus_pdf)
    facets = extract_syllabus_facets("\n\n".join(p.text for p in pages))
    ctx = {"course_name": args.course_name, "course_description": "", "syllabus_facets": facets, "topic_names": []}
    texts = profile_texts(ctx)
    questions = json.loads(Path(args.questions).read_text()) if args.questions else DEFAULT_QUESTIONS

    flat = [(cat, q) for cat, qs in questions.items() for q in qs]
    vecs = await router.embed_text_batch(texts + [q for _, q in flat])
    pvecs, qvecs = vecs[: len(texts)], vecs[len(texts):]
    print(f"profile: {len(texts)} texts")
    for (cat, q), v in zip(flat, qvecs):
        s = max(cosine(v, p) for p in pvecs)
        print(f"{cat:12s} {s:.3f}  {q}")
    await router.aclose()


if __name__ == "__main__":
    asyncio.run(main())
