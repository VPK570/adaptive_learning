"""SurrealDB client — primary database for all persistence."""
import asyncio
import inspect
import logging
import time
from typing import Any, Awaitable, Callable, Optional

from surrealdb import AsyncSurreal
from surrealdb.errors import ConnectionUnavailableError
from websockets.exceptions import WebSocketException

from app.config import settings
from app.observability import (
    DB_CONNECTION_ERRORS,
    DB_IN_FLIGHT,
    DB_POOL_OPEN,
    DB_POOL_SIZE,
    DB_POOL_WAIT,
    DB_QUERY_LATENCY,
)

logger = logging.getLogger(__name__)

_CONNECT_MAX_RETRIES = 5
_CONNECT_RETRY_DELAY = 2.0
_CONNECT_TIMEOUT = 30.0
_POOL_CONNECT_TIMEOUT = 10.0
_CLOSE_TIMEOUT = 2.0
_QUERY_TIMEOUT = float(__import__("os").getenv("SURREAL_QUERY_TIMEOUT", "30"))

# Errors that mean the connection itself is unusable (as opposed to a query error).
_BROKEN_CONNECTION_ERRORS = (ConnectionError, OSError, WebSocketException, ConnectionUnavailableError)


def _is_alive(conn: Any) -> bool:
    """The SDK multiplexes queries over one websocket via a receive task. If the socket drops,
    that task exits and every later query on that connection waits forever."""
    task = getattr(conn, "recv_task", None)
    return task is None or not task.done()


class SurrealPool:
    """A bounded set of SurrealDB connections behind the AsyncSurreal call surface.

    Each call (``query``, ``create``, ...) borrows one connection for its duration, so
    concurrent requests no longer serialize on a single websocket. At most ``size``
    connections are open; extra callers wait on a semaphore. Connections are opened
    lazily, and a connection whose socket died (or that raised a connection-level
    error) is discarded. Every call has a per-query timeout, and a call that hit a dead
    connection is retried once on a fresh one.

    Not for multi-call transactions or live queries: consecutive calls may land on
    different connections. Keep a transaction inside one ``query`` string.
    """

    def __init__(
        self,
        opener: Callable[[], Awaitable[Any]],
        size: int,
        acquire_timeout: float = 30.0,
        first: Any = None,
        query_timeout: float = _QUERY_TIMEOUT,
    ) -> None:
        self._opener = opener
        self.size = max(1, size)
        self._acquire_timeout = acquire_timeout
        self._query_timeout = query_timeout
        self._sem = asyncio.Semaphore(self.size)
        self._idle: list[Any] = [first] if first is not None else []
        self._open = len(self._idle)
        self._closed = False
        DB_POOL_SIZE.set(self.size)
        DB_POOL_OPEN.set(self._open)

    @property
    def open_connections(self) -> int:
        return self._open

    _is_alive = staticmethod(_is_alive)

    async def _checkout(self) -> Any:
        if self._closed:
            raise ConnectionError("SurrealDB pool is closed")
        start = time.perf_counter()
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=self._acquire_timeout)
        except asyncio.TimeoutError:
            raise TimeoutError(
                f"Timed out after {self._acquire_timeout}s waiting for a SurrealDB connection"
            ) from None
        DB_POOL_WAIT.observe(time.perf_counter() - start)
        try:
            if self._closed:  # while this call was queued
                raise ConnectionError("SurrealDB pool is closed")
            while self._idle:
                conn = self._idle.pop()
                if self._is_alive(conn):
                    return conn
                DB_CONNECTION_ERRORS.inc()
                await self._discard(conn)
            conn = await self._opener()
            self._open += 1
            DB_POOL_OPEN.set(self._open)
            return conn
        except BaseException:
            self._sem.release()
            raise

    async def _checkin(self, conn: Any, broken: bool) -> None:
        try:
            if broken or self._closed or not self._is_alive(conn):
                await self._discard(conn)
            else:
                self._idle.append(conn)
        finally:
            self._sem.release()

    async def _discard(self, conn: Any) -> None:
        self._open -= 1
        DB_POOL_OPEN.set(self._open)
        try:
            # The closing handshake waits for a reply that a dead peer never sends, and the
            # caller still holds a pool slot.
            await asyncio.wait_for(conn.close(), timeout=_CLOSE_TIMEOUT)
        except Exception:
            pass

    async def _call_once(self, method: str, *args: Any, **kwargs: Any) -> Any:
        conn = await self._checkout()
        broken = False
        try:
            result = getattr(conn, method)(*args, **kwargs)
            if inspect.isawaitable(result):
                result = await asyncio.wait_for(result, timeout=self._query_timeout)
            return result
        except asyncio.TimeoutError:
            # A slow query on a live socket is the caller's problem; a dead socket is ours.
            if not self._is_alive(conn):
                broken = True
                DB_CONNECTION_ERRORS.inc()
                raise ConnectionError("SurrealDB connection lost (query timed out on a dead socket)") from None
            raise
        except _BROKEN_CONNECTION_ERRORS:
            broken = True
            DB_CONNECTION_ERRORS.inc()
            raise
        except asyncio.CancelledError:
            # The SDK cancels in-flight futures when its socket dies. Unless this task
            # itself is being cancelled, report that as a lost connection.
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            broken = True
            DB_CONNECTION_ERRORS.inc()
            raise ConnectionError("SurrealDB connection lost") from None
        finally:
            await self._checkin(conn, broken)

    async def call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        DB_IN_FLIGHT.inc()
        start = time.perf_counter()
        try:
            try:
                return await self._call_once(method, *args, **kwargs)
            except _BROKEN_CONNECTION_ERRORS as e:
                if self._closed:
                    raise
                logger.warning("SurrealDB connection lost (%s); retrying on a fresh connection",
                               type(e).__name__)
                return await self._call_once(method, *args, **kwargs)
        finally:
            DB_IN_FLIGHT.dec()
            DB_QUERY_LATENCY.observe(time.perf_counter() - start)

    def __getattr__(self, name: str) -> Callable[..., Awaitable[Any]]:
        if name.startswith("_"):
            raise AttributeError(name)

        async def _proxy(*args: Any, **kwargs: Any) -> Any:
            return await self.call(name, *args, **kwargs)

        return _proxy

    async def close(self) -> None:
        self._closed = True
        while self._idle:
            await self._discard(self._idle.pop())


def _consume_connect_result(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.warning("Background SurrealDB connect failed: %s", task.exception())


async def _close_quietly(conn: Any) -> None:
    try:
        await asyncio.wait_for(conn.close(), timeout=_CLOSE_TIMEOUT)
    except Exception:
        pass


class SurrealDBManager:
    _instance: Optional[SurrealPool] = None
    _lock = asyncio.Lock()
    _connect_task: Optional[asyncio.Task] = None
    _schema_checked = False
    # Health checks own one connection outside the pool: a busy pool is not a broken database (#159).
    _probe: Optional[Any] = None
    _probe_loop: Optional[asyncio.AbstractEventLoop] = None

    @classmethod
    def connect_in_background(cls) -> asyncio.Task:
        """Start one detached get_db(), or return the one already running.

        Probes with a deadline use this so their timeout never cancels the shared connect
        path (retries, schema check, manager lock) half way through.
        """
        task = cls._connect_task
        if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
            task = asyncio.get_running_loop().create_task(cls.get_db())
            task.add_done_callback(_consume_connect_result)
            cls._connect_task = task
        return task

    @classmethod
    async def get_db(cls) -> SurrealPool:
        if cls._instance is not None:
            return cls._instance
        async with cls._lock:
            if cls._instance is not None:
                return cls._instance

            instance = await cls._connect_with_retries()
            if not cls._schema_checked:
                # Once per process: never mutate the schema here (unless AUTO_MIGRATE),
                # only refuse to run against a DB this build doesn't match.
                from app.migrate import startup_check
                try:
                    await startup_check(instance)
                except Exception:
                    await instance.close()
                    raise
                cls._schema_checked = True
            cls._instance = SurrealPool(
                cls._open_connection,
                settings.SURREAL_POOL_SIZE,
                settings.SURREAL_POOL_ACQUIRE_TIMEOUT,
                first=instance,
            )
            return cls._instance

    @classmethod
    async def _connect_with_retries(cls) -> AsyncSurreal:
        last_error: Optional[Exception] = None
        for attempt in range(1, _CONNECT_MAX_RETRIES + 1):
            try:
                instance = await cls._connect_once()
                logger.info("Connected to SurrealDB (attempt %d)", attempt)
                return instance
            except Exception as e:
                last_error = e
                logger.warning(
                    "SurrealDB connection attempt %d/%d failed: %s",
                    attempt, _CONNECT_MAX_RETRIES, e,
                )
                if attempt < _CONNECT_MAX_RETRIES:
                    await asyncio.sleep(_CONNECT_RETRY_DELAY)

        raise ConnectionError(
            f"Could not connect to SurrealDB at {settings.SURREAL_URL} "
            f"after {_CONNECT_MAX_RETRIES} attempts"
        ) from last_error

    @classmethod
    async def _open(cls, timeout: float) -> AsyncSurreal:
        instance = AsyncSurreal(settings.SURREAL_URL)

        async def _do_connect() -> AsyncSurreal:
            await instance.connect()
            await instance.signin({
                "user": settings.SURREAL_USER,
                "pass": settings.SURREAL_PASS,
            })
            await instance.use(settings.SURREAL_NS, settings.SURREAL_DB)
            return instance

        try:
            return await asyncio.wait_for(_do_connect(), timeout=timeout)
        except BaseException:
            try:
                await asyncio.wait_for(instance.close(), timeout=_CLOSE_TIMEOUT)
            except Exception:
                pass
            raise

    @classmethod
    async def _connect_once(cls) -> AsyncSurreal:
        """One raw connection (no pool, no schema check). Also used by `python -m app.migrate`."""
        logger.info("Creating SurrealDB instance: url=%s ns=%s db=%s",
                    settings.SURREAL_URL, settings.SURREAL_NS, settings.SURREAL_DB)
        return await cls._open(_CONNECT_TIMEOUT)

    @classmethod
    async def _open_connection(cls) -> AsyncSurreal:
        """Open an extra pooled connection. The schema was checked on the first one."""
        return await cls._open(_POOL_CONNECT_TIMEOUT)

    @classmethod
    async def _ping_database(cls) -> None:
        """One query on the probe connection, which is replaced after any failure."""
        loop = asyncio.get_running_loop()
        conn = cls._probe if cls._probe_loop is loop and _is_alive(cls._probe) else None
        if conn is None:
            conn = await cls._open_connection()
        cls._probe = None  # taken: a concurrent check opens its own
        try:
            await conn.query("RETURN 1")
        except BaseException:
            loop.create_task(_close_quietly(conn))  # not awaited: the caller has a deadline
            raise
        if cls._probe is None:
            cls._probe, cls._probe_loop = conn, loop
        else:
            await _close_quietly(conn)

    @classmethod
    async def health_check(cls, timeout: Optional[float] = None) -> bool:
        """Ping SurrealDB. With a timeout, never connect inline: if there is no pool yet, start
        (or join) a background connect and report unhealthy, so the deadline cannot cancel the
        shared connect path and leak a half-open socket. Never waits for a pooled connection."""
        async def _ping() -> None:
            if cls._instance is None:
                if timeout is not None:
                    cls.connect_in_background()
                    raise ConnectionError("not connected; reconnect started in background")
                await cls.get_db()
            await cls._ping_database()

        try:
            if timeout is None:
                await _ping()
            else:
                await asyncio.wait_for(_ping(), timeout=timeout)
            return True
        except Exception as e:
            logger.error("SurrealDB health check failed: %s", e)
            return False

    @classmethod
    async def reset(cls) -> None:
        async with cls._lock:
            probe, cls._probe = cls._probe, None
            if probe is not None and cls._probe_loop is asyncio.get_running_loop():
                await _close_quietly(probe)
            if cls._instance is not None:
                try:
                    await cls._instance.close()
                    logger.info("Closed stale SurrealDB instance")
                except Exception as e:
                    logger.warning("Error closing stale SurrealDB instance: %s", e)
                cls._instance = None


async def get_db():
    return await SurrealDBManager.get_db()


async def close_db():
    await SurrealDBManager.reset()
