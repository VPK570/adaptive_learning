"""#123 / #57: bounded SurrealDB connection pool."""
import asyncio
import time

import pytest

from app.db import SurrealDBManager, SurrealPool
from app.observability import DB_CONNECTION_ERRORS, DB_IN_FLIGHT


class FakeConn:
    active = 0
    peak = 0

    def __init__(self, delay=0.05):
        self.delay = delay
        self.closed = False
        self.fail_with = None
        self.recv_task = None

    async def query(self, sql, *args):
        if self.fail_with:
            raise self.fail_with
        FakeConn.active += 1
        FakeConn.peak = max(FakeConn.peak, FakeConn.active)
        try:
            await asyncio.sleep(self.delay)
            return [{"sql": sql, "conn": id(self)}]
        finally:
            FakeConn.active -= 1

    async def close(self):
        self.closed = True


@pytest.fixture
def opener():
    FakeConn.active = 0
    FakeConn.peak = 0
    opened = []

    async def _open():
        conn = FakeConn()
        opened.append(conn)
        return conn

    _open.opened = opened
    return _open


def _counter(c):
    return c._value.get()


@pytest.mark.asyncio
async def test_concurrent_calls_are_bounded_and_parallel(opener):
    pool = SurrealPool(opener, size=3)
    start = time.perf_counter()
    results = await asyncio.gather(*(pool.query(f"q{i}") for i in range(9)))
    elapsed = time.perf_counter() - start

    assert len(results) == 9
    assert len(opener.opened) == 3            # lazily grown to the limit, never beyond
    assert FakeConn.peak == 3                 # truly concurrent, but bounded
    assert elapsed < 9 * 0.05                 # not serialized on one connection
    assert DB_IN_FLIGHT._value.get() == 0
    assert pool.open_connections == 3


@pytest.mark.asyncio
async def test_first_connection_is_reused(opener):
    first = FakeConn()
    pool = SurrealPool(opener, size=2, first=first)
    await pool.query("RETURN 1")
    assert opener.opened == []


@pytest.mark.asyncio
async def test_broken_connection_is_replaced(opener):
    pool = SurrealPool(opener, size=1)
    await pool.query("ok")
    bad = opener.opened[0]
    bad.fail_with = ConnectionError("socket closed")
    before = _counter(DB_CONNECTION_ERRORS)

    await pool.query("boom")                  # retried once on a fresh connection
    assert bad.closed
    assert _counter(DB_CONNECTION_ERRORS) == before + 1
    assert len(opener.opened) == 2
    assert pool.open_connections == 1


@pytest.mark.asyncio
async def test_second_broken_connection_is_raised(opener):
    pool = SurrealPool(opener, size=1)
    await pool.query("ok")
    opener.opened[0].fail_with = ConnectionError("socket closed")
    original_open = opener

    async def failing_open():
        conn = await original_open()
        conn.fail_with = ConnectionError("still down")
        return conn

    pool._opener = failing_open
    with pytest.raises(ConnectionError):
        await pool.query("boom")
    assert pool.open_connections == 0


@pytest.mark.asyncio
async def test_query_error_keeps_connection(opener):
    pool = SurrealPool(opener, size=1)
    await pool.query("ok")
    conn = opener.opened[0]
    conn.fail_with = ValueError("parse error")
    with pytest.raises(ValueError):
        await pool.query("bad sql")
    conn.fail_with = None
    await pool.query("ok")
    assert len(opener.opened) == 1 and not conn.closed


@pytest.mark.asyncio
async def test_dead_idle_connection_is_skipped(opener):
    pool = SurrealPool(opener, size=2)
    await pool.query("ok")
    dead = opener.opened[0]
    task = asyncio.ensure_future(asyncio.sleep(0))
    await task
    dead.recv_task = task                     # socket reader finished = connection gone

    await pool.query("ok")
    assert dead.closed
    assert len(opener.opened) == 2


@pytest.mark.asyncio
async def test_sdk_cancellation_becomes_connection_error(opener):
    pool = SurrealPool(opener, size=1)
    await pool.query("ok")
    opener.opened[0].fail_with = asyncio.CancelledError()
    await pool.query("x")                     # treated as a lost connection and retried once
    assert opener.opened[0].closed
    assert len(opener.opened) == 2


@pytest.mark.asyncio
async def test_caller_cancellation_propagates_and_releases(opener):
    pool = SurrealPool(opener, size=1)
    task = asyncio.ensure_future(pool.query("slow"))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(pool.query("next"), timeout=1)   # slot was released
    assert DB_IN_FLIGHT._value.get() == 0


@pytest.mark.asyncio
async def test_acquire_timeout(opener):
    pool = SurrealPool(opener, size=1, acquire_timeout=0.02)
    slow = asyncio.ensure_future(pool.query("hold"))
    await asyncio.sleep(0.005)
    with pytest.raises(TimeoutError):
        await pool.query("waits too long")
    await slow


@pytest.mark.asyncio
async def test_failed_open_releases_slot():
    attempts = 0

    async def flaky_open():
        nonlocal attempts
        attempts += 1
        if attempts <= 2:  # the call and its one retry both fail
            raise OSError("refused")
        return FakeConn(delay=0)

    pool = SurrealPool(flaky_open, size=1)
    with pytest.raises(OSError):
        await pool.query("x")
    await asyncio.wait_for(pool.query("y"), timeout=1)
    assert pool.open_connections == 1


@pytest.mark.asyncio
async def test_hanging_close_does_not_hold_the_slot(opener, monkeypatch):
    """A dead peer never answers the closing handshake; the next caller must not wait for it."""
    monkeypatch.setattr("app.db._CLOSE_TIMEOUT", 0.05)
    pool = SurrealPool(opener, size=1)
    await pool.query("ok")
    bad = opener.opened[0]
    bad.fail_with = ConnectionError("socket closed")
    bad.close = lambda: asyncio.sleep(60)
    await asyncio.wait_for(pool.query("next"), timeout=2)
    assert pool.open_connections == 1


@pytest.mark.asyncio
async def test_queued_call_does_not_reopen_a_closed_pool(opener):
    pool = SurrealPool(opener, size=1)
    running = asyncio.ensure_future(pool.query("slow"))
    await asyncio.sleep(0.01)
    queued = asyncio.ensure_future(pool.query("queued"))
    await asyncio.sleep(0.01)
    await pool.close()
    await running
    with pytest.raises(ConnectionError):
        await queued
    assert len(opener.opened) == 1 and opener.opened[0].closed
    assert pool.open_connections == 0


@pytest.mark.asyncio
async def test_real_db_pool_runs_queries_concurrently(surreal_db, monkeypatch):
    pool = surreal_db
    assert isinstance(pool, SurrealPool)
    n = min(pool.size, 4)
    # Open the pooled connections first, so connect/sign-in latency on a loaded machine
    # doesn't count against the concurrency timing below.
    await asyncio.gather(*(pool.query("RETURN sleep(50ms); RETURN 1") for _ in range(n)))
    start = time.perf_counter()
    results = await asyncio.gather(*(pool.query("RETURN sleep(200ms); RETURN 1") for _ in range(n)))
    elapsed = time.perf_counter() - start
    assert len(results) == n
    assert pool.open_connections >= 2
    assert pool.open_connections <= pool.size
    assert elapsed < n * 0.2                  # a single connection would take n * 200ms
    assert await SurrealDBManager.health_check(timeout=2) is True


@pytest.mark.asyncio
async def test_saturated_pool_is_still_ready(surreal_db):
    """A slow answer with a full pool must not take the only API instance out of rotation (#159)."""
    from app.readiness import check_surrealdb

    pool = surreal_db
    held = [await pool._checkout() for _ in range(pool.size)]
    try:
        assert pool._sem.locked()
        assert await SurrealDBManager.health_check(timeout=2) is True
        assert await check_surrealdb() is True
    finally:
        for conn in held:
            await pool._checkin(conn, broken=False)


@pytest.mark.asyncio
async def test_health_check_replaces_a_dead_probe_connection(surreal_db):
    assert await SurrealDBManager.health_check(timeout=2) is True
    probe = SurrealDBManager._probe
    await probe.close()
    results = [await SurrealDBManager.health_check(timeout=2) for _ in range(2)]
    assert results[-1] is True
    assert SurrealDBManager._probe is not probe
