"""Tiny in-process TTL cache for hot, rarely-changing lookups (users, course context).

Single uvicorn process per container, so an in-memory cache is coherent enough.
Entries that must reflect writes immediately are invalidated explicitly.
"""
import asyncio
import time
from typing import Any, Awaitable, Callable, Hashable


class TTLCache:
    def __init__(self, ttl_seconds: float, max_entries: int = 4096):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._data: dict[Hashable, tuple[float, Any]] = {}
        self._loading: dict[Hashable, asyncio.Task] = {}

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
        self._data.pop(key, None)  # refreshing a key must not evict another one
        if len(self._data) >= self.max_entries:
            now = time.monotonic()
            for k in [k for k, (exp, _) in self._data.items() if exp <= now]:
                self._data.pop(k, None)
            if len(self._data) >= self.max_entries:
                self._data.pop(next(iter(self._data)), None)
        self._data[key] = (time.monotonic() + self.ttl, value)

    def invalidate(self, key: Hashable | None = None) -> None:
        # A load that is still running read its data before this call: forget it, so its result
        # is not cached (its current waiters still get it).
        if key is None:
            self._data.clear()
            self._loading.clear()
        else:
            self._data.pop(key, None)
            self._loading.pop(key, None)

    async def get_or_load(self, key: Hashable, loader: Callable[[], Awaitable[Any]]) -> Any:
        """The cached value, or ``loader()``'s. Concurrent misses share one load, a load overtaken
        by ``invalidate`` is not cached, and one caller being cancelled doesn't fail the others.
        None is returned but never cached."""
        hit = self.get(key)
        if hit is not None:
            return hit
        task = self._loading.get(key)
        if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
            async def load() -> Any:
                try:
                    value = await loader()
                    if value is not None and self._loading.get(key) is asyncio.current_task():
                        self.set(key, value)
                    return value
                finally:
                    if self._loading.get(key) is asyncio.current_task():
                        del self._loading[key]

            task = asyncio.ensure_future(load())
            # Retrieve the exception even when every waiter was cancelled.
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            self._loading[key] = task
        return await asyncio.shield(task)


# Auth middleware runs on every request; a 30 s window bounds how long a
# deactivated user keeps access while removing a DB round trip per request.
user_cache = TTLCache(ttl_seconds=30)
# Course context (doc previews + topic list) only changes on ingestion / curriculum edits.
course_context_cache = TTLCache(ttl_seconds=300, max_entries=512)
