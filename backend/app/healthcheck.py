"""Container healthchecks for the Celery worker and beat (#123).

    python -m app.healthcheck worker            # this worker answers a broker ping
    python -m app.healthcheck beat --max-age 120 # beat ticked recently

Exit 0 when healthy, 1 otherwise.
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import time


def beat_ok(path: str, max_age: float) -> bool:
    try:
        return time.time() - os.path.getmtime(path) <= max_age
    except OSError:
        return False


def worker_ok(timeout: float) -> bool:
    """Ping this container's worker through the broker: fails if it cannot consume."""
    from app.tasks import celery_app

    replies = celery_app.control.ping(destination=[f"celery@{socket.gethostname()}"], timeout=timeout)
    return bool(replies)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["worker", "beat"])
    parser.add_argument("--max-age", type=float, default=120.0, help="beat: max heartbeat age in seconds")
    parser.add_argument("--timeout", type=float, default=10.0, help="worker: ping timeout in seconds")
    parser.add_argument("--file", default=None, help="beat: heartbeat file (default BEAT_HEARTBEAT_FILE)")
    args = parser.parse_args(argv)

    if args.role == "beat":
        from app.config import settings

        ok = beat_ok(args.file or settings.BEAT_HEARTBEAT_FILE, args.max_age)
    else:
        try:
            ok = worker_ok(args.timeout)
        except Exception as exc:
            print(f"worker ping failed: {type(exc).__name__}", file=sys.stderr)
            ok = False
    if not ok:
        print(f"{args.role} unhealthy", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
