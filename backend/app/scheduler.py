"""Nightly housekeeping. Reviews are not scheduled here: knowledge_state.apply_observation sets
next_review_at when an answer arrives, and adaptive.due_topics reads what is due."""

import logging
from datetime import datetime, timedelta, timezone

from app.db import get_db

logger = logging.getLogger(__name__)


async def run_nightly_scheduler():
    """Remove abandoned quiz drafts."""
    db = await get_db()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    await db.query("DELETE quiz_draft WHERE created_at < <datetime>$cutoff", {"cutoff": cutoff})
    logger.info("Nightly housekeeping done: stale quiz drafts removed")
