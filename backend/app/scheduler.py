"""Spaced repetition scheduler — simplified exponential-backoff algorithm.

Upgrade path: swap `_schedule_simple` for `py-fsrs` Scheduler when
Python 3.14+ compat is available (pip install py-fsrs).
"""

import importlib.util
import logging
from datetime import datetime, timedelta, timezone

from app.db import get_db

logger = logging.getLogger(__name__)

FSRS_AVAILABLE = importlib.util.find_spec("fsrs") is not None
if not FSRS_AVAILABLE:
    logger.info("py-fsrs not available — using SM-2 fallback scheduler")


async def run_nightly_scheduler():
    """Nightly housekeeping.

    Review scheduling is no longer done here: knowledge_state.apply_observation sets
    next_review_at from each topic's stability and the student's forgetting scale at the
    moment evidence arrives. (The old job rewrote every row from mastery alone, which
    would overwrite those per-student schedules.) This job only removes abandoned
    quiz drafts.
    """
    db = await get_db()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    await db.query("DELETE quiz_draft WHERE created_at < <datetime>$cutoff", {"cutoff": cutoff})
    logger.info("Nightly housekeeping done: stale quiz drafts removed")


# Legacy SM-2-style helpers, kept for reference/tests; not used for scheduling.
def _mastery_to_rating(mastery: float) -> int:
    if mastery >= 0.9:
        return 5
    elif mastery >= 0.7:
        return 4
    elif mastery >= 0.5:
        return 3
    elif mastery >= 0.3:
        return 2
    return 1


def _schedule_simple(rating: int, streak: int) -> int:
    if rating < 3:
        return 1
    if streak == 0:
        return 1
    if streak == 1:
        return 6
    return round(6 * (rating - 1) ** (streak - 1))
