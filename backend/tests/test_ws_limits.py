"""Unit tests for the per-user chat WebSocket limiter (#118)."""
from app.ws_limits import ChatLimiter


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Conn:
    def __init__(self):
        self.evicted = False

    def evict(self):
        self.evicted = True


def test_busy_until_released():
    lim = ChatLimiter(1, 1, 20)
    lease, code, _ = lim.try_start_query("u")
    assert lease and code is None
    assert lim.try_start_query("u")[1] == "busy"
    assert lim.try_start_query("other")[0] is not None  # limits are per user
    lease.release()
    lease.release()  # idempotent: a double release must not free a second slot
    assert lim.running_count("u") == 0
    assert lim.try_start_query("u")[0] is not None


def test_rate_window_slides():
    clock = Clock()
    lim = ChatLimiter(1, 0, 3, clock=clock)
    for _ in range(3):
        lease, _, _ = lim.try_start_query("u")
        lease.release()
        clock.t += 10
    lease, code, retry = lim.try_start_query("u")
    assert lease is None and code == "rate_limited"
    assert retry == 30.0  # first start at t=1000 expires at t=1060; now is 1030
    clock.t += 30  # the oldest start leaves the window
    assert lim.try_start_query("u")[0] is not None
    assert lim.try_start_query("u")[1] == "rate_limited"


def test_refused_queries_do_not_use_rate_budget():
    lim = ChatLimiter(1, 1, 2)
    lease, _, _ = lim.try_start_query("u")
    for _ in range(5):
        assert lim.try_start_query("u")[1] == "busy"
    lease.release()
    assert lim.try_start_query("u")[0] is not None


def test_release_on_cancel_and_state_cleared_after_window():
    clock = Clock()
    lim = ChatLimiter(1, 1, 20, clock=clock)
    lease, _, _ = lim.try_start_query("u")
    lease.release()  # what cancel/disconnect does
    assert lim.running_count("u") == 0
    clock.t += 61
    lim.try_start_query("u")[0].release()
    clock.t += 61
    lim.try_start_query("x")[0].release()
    lim._prune("u")
    assert "u" not in lim._starts and "u" not in lim._running


def test_new_connection_evicts_oldest():
    lim = ChatLimiter(1, 1, 20)
    a, b = Conn(), Conn()
    assert lim.register_connection("u", a) == []
    assert lim.register_connection("u", b) == [a]
    assert a.evicted and not b.evicted
    assert lim.connection_count("u") == 1
    lim.unregister_connection("u", a)  # the evicted socket's own cleanup is a no-op
    assert lim.connection_count("u") == 1
    lim.unregister_connection("u", b)
    assert lim.connection_count("u") == 0 and "u" not in lim._connections


def test_zero_disables_limits():
    lim = ChatLimiter(0, 0, 0)
    conns = [Conn() for _ in range(5)]
    for c in conns:
        lim.register_connection("u", c)
    assert not any(c.evicted for c in conns)
    leases = [lim.try_start_query("u")[0] for _ in range(50)]
    assert all(leases)
