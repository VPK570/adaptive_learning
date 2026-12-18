"""Per-user limits for the chat WebSocket (#118).

State is kept in process memory: the API runs as ONE uvicorn worker by design, so a single
limiter instance sees every connection. Every method is synchronous and never awaits, so each
call runs atomically on the event loop and needs no lock.

Three limits, each disabled when set to 0 or less:
- connections per user: a new connection over the limit evicts the user's oldest one, so a
  reloaded tab is never locked out by its own dead predecessor;
- running queries per user: a query while the user already has this many is refused ("busy");
- queries per rolling minute per user: refused ("rate_limited") once the window is full.

Eviction tradeoff (deliberate): evicting the oldest connection means one account can knock its
own other tab offline, and anyone holding the account's token can do the same. Rejecting the
newest instead would lock a user out after a reload until the dead socket times out, which is the
common case; a token holder can already act as the user, so eviction adds no new power. The
frontend never auto-reconnects after a 4000 close, so two tabs cannot evict each other in a loop.
Connections are keyed by the caller's account key (user id, else lower-cased email).
"""
from __future__ import annotations

import time
from collections import deque
from typing import Callable, Protocol

from app.config import settings

REPLACED_CLOSE_CODE = 4000
REPLACED_CLOSE_REASON = "replaced by a newer connection"
RATE_WINDOW_SECONDS = 60.0


class Evictable(Protocol):
    def evict(self) -> None: ...


class QueryLease:
    """One running query slot. release() is idempotent, so every exit path may call it."""

    def __init__(self, limiter: ChatLimiter, uid: str):
        self._limiter = limiter
        self._uid = uid
        self.released = False

    def release(self) -> None:
        if self.released:
            return
        self.released = True
        self._limiter._release_query(self._uid)


class ChatLimiter:
    def __init__(self, max_connections: int, max_running: int, per_minute: int,
                 window: float = RATE_WINDOW_SECONDS, clock: Callable[[], float] = time.monotonic):
        self.max_connections = max_connections
        self.max_running = max_running
        self.per_minute = per_minute
        self.window = window
        self._clock = clock
        self._connections: dict[str, list[Evictable]] = {}
        self._running: dict[str, int] = {}
        self._starts: dict[str, deque[float]] = {}

    # ── connections ──
    def register_connection(self, uid: str, conn: Evictable) -> list[Evictable]:
        """Add a connection; evict (and return) the oldest ones that push the user over the limit."""
        conns = self._connections.setdefault(uid, [])
        evicted: list[Evictable] = []
        if self.max_connections > 0:
            while len(conns) >= self.max_connections:
                evicted.append(conns.pop(0))
        conns.append(conn)
        for old in evicted:
            old.evict()
        return evicted

    def unregister_connection(self, uid: str, conn: Evictable) -> None:
        conns = self._connections.get(uid)
        if not conns:
            return
        if conn in conns:
            conns.remove(conn)
        if not conns:
            del self._connections[uid]

    def connection_count(self, uid: str) -> int:
        return len(self._connections.get(uid, ()))

    # ── queries ──
    def try_start_query(self, uid: str) -> tuple[QueryLease | None, str | None, float]:
        """Returns (lease, None, 0) when allowed, else (None, "busy"|"rate_limited", retry_after_s).

        A refused query does not use up rate budget."""
        if self.max_running > 0 and self._running.get(uid, 0) >= self.max_running:
            return None, "busy", 0.0
        now = self._clock()
        self._prune(uid)
        if self.per_minute > 0:
            starts = self._starts.setdefault(uid, deque())
            if len(starts) >= self.per_minute:
                return None, "rate_limited", max(0.0, self.window - (now - starts[0]))
            starts.append(now)
        self._running[uid] = self._running.get(uid, 0) + 1
        return QueryLease(self, uid), None, 0.0

    def _release_query(self, uid: str) -> None:
        n = self._running.get(uid, 0) - 1
        if n > 0:
            self._running[uid] = n
        else:
            self._running.pop(uid, None)
        self._prune(uid)

    def _prune(self, uid: str) -> None:
        """Drop expired timestamps, and the user's entry once nothing is left to track."""
        starts = self._starts.get(uid)
        if starts is None:
            return
        now = self._clock()
        while starts and now - starts[0] >= self.window:
            starts.popleft()
        if not starts:
            del self._starts[uid]

    def running_count(self, uid: str) -> int:
        return self._running.get(uid, 0)


def _from_settings() -> ChatLimiter:
    return ChatLimiter(
        max_connections=settings.WS_MAX_CONNECTIONS_PER_USER,
        max_running=settings.WS_MAX_RUNNING_QUERIES_PER_USER,
        per_minute=settings.WS_QUERIES_PER_MINUTE,
    )


limiter = _from_settings()


def reset() -> None:
    """Fresh limiter from current settings (tests)."""
    global limiter
    limiter = _from_settings()
