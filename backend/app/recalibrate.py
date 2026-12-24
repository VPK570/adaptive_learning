"""Rebuild every learner's state from the answers in question_log.

    python -m app.recalibrate            report only: what would change, and how well the model predicts
    python -m app.recalibrate --apply    write the rebuilt states

Run it after changing the model parameters in knowledge_state.py: stored states carry the old
ones. Stop the API first with --apply; an answer saved meanwhile would be overwritten.
States with no logged answers, or with more attempts than were logged, are left as they are.
"""
import argparse
import asyncio
import math
from collections import defaultdict
from typing import Any

from app.config import settings
from app.db import SurrealDBManager, get_db
from app.knowledge_state import Observation, _as_dt, _before, apply_observation, predict_correct

StateKey = tuple[str, str, int]  # course, topic, Bloom level


def replay(rows: list[dict[str, Any]]) -> tuple[dict[StateKey, dict], float, list[tuple[float, bool]]]:
    """One student's answers, oldest first -> (states, forgetting scale, [(predicted, was right)]). Pure."""
    states: dict[StateKey, dict] = {}
    predictions: list[tuple[float, bool]] = []
    scale = 1.0
    for row in rows:
        at = _as_dt(row.get("timestamp"))
        if at is None:
            continue
        key = (row["course_code"], row["topic_id"], int(row["bloom_level"]))
        obs = Observation(bool(row["is_correct"]), row.get("source") or "quiz")
        state = states.get(key, {})
        predictions.append((predict_correct(_before(state, at, scale)[0], obs.source), obs.is_correct))
        states[key], scale = apply_observation(state, obs, at, scale)
    return states, scale, predictions


def fit_report(predictions: list[tuple[float, bool]]) -> dict[str, float]:
    """Log loss of the model, and of always guessing the average (the model should be lower)."""
    if not predictions:
        return {"answers": 0}
    n = len(predictions)
    mean = min(0.999, max(0.001, sum(right for _, right in predictions) / n))

    def loss(pairs) -> float:
        return round(-sum(math.log(p if right else 1 - p) for p, right in pairs) / n, 4)

    return {"answers": n, "log_loss": loss(predictions), "baseline_log_loss": loss([(mean, r) for _, r in predictions])}


async def recalibrate(apply: bool = False) -> dict[str, Any]:
    db = await get_db()
    logged: dict[str, list[dict]] = defaultdict(list)
    for row in await db.query(
        "SELECT student_id, course_code, topic_id, bloom_level, is_correct, source, timestamp FROM question_log ORDER BY timestamp"
    ) or []:
        logged[row["student_id"]].append(row)
    stored: dict[tuple, dict] = {
        (s["student_id"], s["course_code"], s["topic_id"], s["bloom_level"]): s
        for s in await db.query("SELECT * FROM knowledge_state") or []
    }

    threshold = settings.MASTERY_THRESHOLD
    report = {"students": len(logged), "rebuilt": 0, "skipped": 0, "mastered_before": 0, "mastered_after": 0}
    predictions: list[tuple[float, bool]] = []
    for student, rows in logged.items():
        states, scale, predicted = replay(rows)
        predictions += predicted
        for (course, topic, bloom), fields in states.items():
            old = stored.get((student, course, topic, bloom))
            if old is None or int(old.get("total_attempts") or 0) > fields["total_attempts"]:
                report["skipped"] += 1  # deleted since, or older than the log
                continue
            report["rebuilt"] += 1
            report["mastered_before"] += float(old.get("mastery_score") or 0) >= threshold
            report["mastered_after"] += fields["mastery_score"] >= threshold
            if apply:
                await db.query("UPDATE $id MERGE $fields", {"id": old["id"], "fields": fields})
        if apply:
            await db.query("UPDATE learner_profile SET forget_scale = $f, updated_at = time::now() WHERE student_id = $sid",
                           {"f": scale, "sid": student})
    return {**report, **fit_report(predictions), "applied": apply}


async def _main(apply: bool) -> None:
    try:
        for name, value in (await recalibrate(apply)).items():
            print(f"{name:>18}: {value}")
    finally:
        await SurrealDBManager.reset()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the rebuilt states")
    asyncio.run(_main(parser.parse_args().apply))
