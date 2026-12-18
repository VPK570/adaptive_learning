"""SurrealDB client — primary database for all persistence."""
import asyncio
import logging
from typing import Optional

from surrealdb import AsyncSurreal

from app.config import settings

logger = logging.getLogger(__name__)

_CONNECT_MAX_RETRIES = 5
_CONNECT_RETRY_DELAY = 2.0
_CONNECT_TIMEOUT = 30.0
_QUERY_TIMEOUT = float(__import__("os").getenv("SURREAL_QUERY_TIMEOUT", "30"))


def _is_alive(instance) -> bool:
    """The SDK multiplexes queries over one websocket via a receive task. If the
    socket drops, that task exits and every later query waits forever, so treat
    a finished receive task as a dead connection."""
    task = getattr(instance, "recv_task", None)
    return task is None or not task.done()


class ResilientDB:
    """Thin proxy over AsyncSurreal: per-query timeout + one reconnect on a dead socket."""

    def __init__(self, manager: "type[SurrealDBManager]"):
        self._manager = manager

    async def query(self, sql: str, params: dict | None = None):
        for attempt in (1, 2):
            instance = await self._manager._get_instance()
            try:
                return await asyncio.wait_for(instance.query(sql, params), timeout=_QUERY_TIMEOUT)
            except (asyncio.CancelledError, ConnectionError, OSError) as e:
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise  # genuine cancellation from the caller, not a dead socket
                if attempt == 2 or _is_alive(instance):
                    raise
                logger.warning("SurrealDB connection lost (%s); reconnecting", type(e).__name__)
                await self._manager.reset(instance)
            except asyncio.TimeoutError:
                if _is_alive(instance):
                    raise
                if attempt == 2:
                    raise
                await self._manager.reset(instance)

    async def close(self):
        await self._manager.reset()

    def __getattr__(self, name: str):
        """Pass other SDK methods (create, select, ...) through to the live connection."""
        async def _call(*args, **kwargs):
            instance = await self._manager._get_instance()
            return await asyncio.wait_for(getattr(instance, name)(*args, **kwargs), timeout=_QUERY_TIMEOUT)
        return _call


class SurrealDBManager:
    _instance: Optional[AsyncSurreal] = None
    _lock = asyncio.Lock()
    _proxy: Optional["ResilientDB"] = None
    _schema_checked = False

    @classmethod
    async def get_db(cls) -> "ResilientDB":
        await cls._get_instance()
        if cls._proxy is None:
            cls._proxy = ResilientDB(cls)
        return cls._proxy

    @classmethod
    async def _get_instance(cls) -> AsyncSurreal:
        inst = cls._instance
        if inst is not None and _is_alive(inst):
            return inst
        async with cls._lock:
            if cls._instance is not None and not _is_alive(cls._instance):
                logger.warning("SurrealDB receive task ended; dropping dead connection")
                cls._instance = None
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
            cls._instance = instance
            return instance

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
    async def _connect_once(cls) -> AsyncSurreal:
        async def _do_connect() -> AsyncSurreal:
            logger.info("Creating SurrealDB instance: url=%s ns=%s db=%s",
                        settings.SURREAL_URL, settings.SURREAL_NS, settings.SURREAL_DB)
            instance = AsyncSurreal(settings.SURREAL_URL)
            await instance.connect()
            await instance.signin({
                "user": settings.SURREAL_USER,
                "pass": settings.SURREAL_PASS,
            })
            await instance.use(settings.SURREAL_NS, settings.SURREAL_DB)
            return instance

        return await asyncio.wait_for(_do_connect(), timeout=_CONNECT_TIMEOUT)

    @classmethod
    async def health_check(cls) -> bool:
        try:
            db = await cls.get_db()
            await db.query("INFO FOR DB")
            return True
        except Exception as e:
            logger.error("SurrealDB health check failed: %s", e)
            return False

    @classmethod
    async def reset(cls, only_if=None) -> None:
        async with cls._lock:
            if only_if is not None and cls._instance is not only_if:
                return  # someone else already replaced it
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
