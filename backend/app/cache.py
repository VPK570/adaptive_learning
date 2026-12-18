"""Tiny in-process TTL cache for hot, rarely-changing lookups (users, course context).

Single uvicorn process per container, so an in-memory cache is coherent enough.
Entries that must reflect writes immediately are invalidated explicitly.
"""
import time
from typing import Any, Hashable


class TTLCache:
    def __init__(self, ttl_seconds: float, max_entries: int = 4096):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._data: dict[Hashable, tuple[float, Any]] = {}

    def get(self, key: Hashable) -> Any | None:
        hit = self._data.get(key)
        if hit is None:
            return None
        expires, value = hit
        if time.monotonic() >= expires:
            self._data.pop(key, None)
            return None
        return value

    def set(self, key: Hashable, value: Any) -> None:
        if len(self._data) >= self.max_entries:
            now = time.monotonic()
            for k in [k for k, (exp, _) in self._data.items() if exp <= now]:
                self._data.pop(k, None)
            if len(self._data) >= self.max_entries:
                self._data.pop(next(iter(self._data)), None)
        self._data[key] = (time.monotonic() + self.ttl, value)

    def invalidate(self, key: Hashable | None = None) -> None:
        if key is None:
            self._data.clear()
        else:
            self._data.pop(key, None)


# Auth middleware runs on every request; a 30 s window bounds how long a
# deactivated user keeps access while removing a DB round trip per request.
user_cache = TTLCache(ttl_seconds=30)
# Course context (doc previews + topic list) only changes on ingestion / curriculum edits.
course_context_cache = TTLCache(ttl_seconds=300, max_entries=512)
