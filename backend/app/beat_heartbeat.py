"""Liveness for celery beat (#123).

Beat has no ping endpoint, and a broker ping only proves Redis is up. This scheduler touches a
heartbeat file on every scheduler tick, and `python -m app.beat_heartbeat` (the compose
healthcheck) fails when that file is missing or older than BEAT_HEARTBEAT_MAX_AGE_S.
Run beat with `-S app.beat_heartbeat:HeartbeatScheduler --max-interval <s>` so ticks happen
at least that often even when the next scheduled task is hours away.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from celery.beat import PersistentScheduler

HEARTBEAT_FILE = Path(os.environ.get("BEAT_HEARTBEAT_FILE", "/tmp/celery-beat-heartbeat"))
MAX_AGE_S = float(os.environ.get("BEAT_HEARTBEAT_MAX_AGE_S", "120"))


def touch(path: Path | None = None) -> None:
    path = path or HEARTBEAT_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(time.time()))


class HeartbeatScheduler(PersistentScheduler):
    def tick(self, *args, **kwargs):
        interval = super().tick(*args, **kwargs)
        try:
            touch()
        except OSError:
            pass  # a full /tmp must not stop scheduling; the healthcheck will flag it
        return interval


def heartbeat_age(path: Path | None = None, now: float | None = None) -> float | None:
    path = path or HEARTBEAT_FILE
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return None
    return (time.time() if now is None else now) - mtime


def main() -> int:
    age = heartbeat_age()
    if age is None:
        print(f"beat heartbeat {HEARTBEAT_FILE} missing", file=sys.stderr)
        return 1
    if age > MAX_AGE_S:
        print(f"beat heartbeat is {age:.0f}s old (max {MAX_AGE_S:.0f}s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
