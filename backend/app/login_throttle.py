"""Brute-force protection for /auth/login: counts failed attempts in a sliding window.

Two buckets for signing in, both counting only *failures*:
- (email, client IP): a handful of wrong passwords for one account from one place locks that
  pair for the rest of the window. Keyed by IP as well so nobody can lock a student out of
  their own account from elsewhere.
- client IP alone: a much higher ceiling, because a whole campus lab shares one NAT address.
  It stops one machine from spraying passwords across many accounts.

A third bucket, per account, limits guesses of the current password on /users/me/password, where
the caller already holds a session (so a stolen token can't be used to brute-force the password).

Passwords are checked off the event loop, so callers `reserve` an attempt before the check and
`release` it after: otherwise a burst of parallel guesses would all pass the limit before the
first failure is recorded.

A successful login clears its (email, IP) bucket. In-process state is fine: the API runs as
one uvicorn worker (see AGENTS.md), and a restart only resets the counters.
"""
import time
from collections import deque

from app.config import settings

_MAX_KEYS = 50_000


class _Window:
    def __init__(self, limit: int, window_s: float):
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float) -> deque[float] | None:
        q = self._hits.get(key)
        if q is None:
            return None
        while q and q[0] <= now - self.window_s:
            q.popleft()
        if not q:
            self._hits.pop(key, None)
            return None
        return q

    def retry_after(self, key: str, now: float) -> int:
        """Seconds until `key` may try again, or 0 if it is under the limit."""
        q = self._prune(key, now)
        if q is None or len(q) < self.limit:
            return 0
        return max(1, int(q[0] + self.window_s - now) + 1)

    def hit(self, key: str, now: float) -> None:
        if key not in self._hits and len(self._hits) >= _MAX_KEYS:
            self._evict(now)
        self._hits.setdefault(key, deque()).append(now)

    def unhit(self, key: str) -> None:
        """Take back the most recent hit."""
        q = self._hits.get(key)
        if q:
            q.pop()
            if not q:
                self._hits.pop(key, None)

    def clear(self, key: str) -> None:
        self._hits.pop(key, None)

    def _evict(self, now: float) -> None:
        for k in list(self._hits):
            self._prune(k, now)
        while len(self._hits) >= _MAX_KEYS:
            self._hits.pop(next(iter(self._hits)))


class LoginThrottle:
    def __init__(self, per_account: int, per_ip: int, window_s: float):
        self.account = _Window(per_account, window_s)
        self.ip = _Window(per_ip, window_s)
        self.reauth = _Window(per_account, window_s)

    @staticmethod
    def _email_key(email: str) -> str:
        # Whatever was typed as the username ends up here: cap it so junk can't fill memory.
        return (email or "").strip().lower()[:254]

    def _account_key(self, email: str, ip: str) -> str:
        return f"{self._email_key(email)}|{ip}"

    def retry_after(self, email: str, ip: str) -> int:
        now = time.monotonic()
        return max(self.account.retry_after(self._account_key(email, ip), now), self.ip.retry_after(ip, now))

    def reserve(self, email: str, ip: str) -> None:
        self.account.hit(self._account_key(email, ip), time.monotonic())

    def release(self, email: str, ip: str) -> None:
        self.account.unhit(self._account_key(email, ip))

    def record_failure(self, email: str, ip: str) -> None:
        now = time.monotonic()
        self.account.hit(self._account_key(email, ip), now)
        self.ip.hit(ip, now)

    def record_success(self, email: str, ip: str) -> None:
        self.account.clear(self._account_key(email, ip))

    def reset(self) -> None:
        self.account._hits.clear()
        self.ip._hits.clear()
        self.reauth._hits.clear()

    # ---------------------------------------------------------------- current-password checks

    def reauth_retry_after(self, email: str) -> int:
        return self.reauth.retry_after(self._email_key(email), time.monotonic())

    def reauth_reserve(self, email: str) -> None:
        """Count an attempt up front; it stays on record unless released or cleared."""
        self.reauth.hit(self._email_key(email), time.monotonic())

    def reauth_release(self, email: str) -> None:
        self.reauth.unhit(self._email_key(email))

    def reauth_clear(self, email: str) -> None:
        self.reauth.clear(self._email_key(email))

    # ---------------------------------------------------------------- admin tools

    def _entries(self, window: _Window, now: float) -> list[tuple[str, int, int]]:
        """(key, failures in window, seconds until unlocked or 0) for every live bucket."""
        out = []
        for key in list(window._hits):
            q = window._prune(key, now)
            if q is not None:
                out.append((key, len(q), window.retry_after(key, now)))
        return out

    def snapshot(self, limit: int = 200) -> dict:
        """What the admin lockouts view shows: locked (email, IP) pairs and IPs first, then
        pairs that are on their way there. `retry_after` is in seconds; 0 means not locked."""
        now = time.monotonic()
        accounts = []
        for key, failures, wait in self._entries(self.account, now):
            email, _, ip = key.rpartition("|")
            accounts.append({"email": email, "ip": ip, "failures": failures,
                             "locked": wait > 0, "retry_after": wait})
        ips = [{"ip": key, "failures": failures, "locked": wait > 0, "retry_after": wait}
               for key, failures, wait in self._entries(self.ip, now)
               # One stray typo per machine isn't worth listing; a lab NAT with many is.
               if wait > 0 or failures >= self.account.limit]

        def order(e: dict) -> tuple:
            return not e["locked"], -e["failures"]

        accounts.sort(key=order)
        ips.sort(key=order)
        return {
            "accounts": accounts[:limit],
            "ips": ips[:limit],
            "total_accounts": len(accounts),
            "total_ips": len(ips),
            "limits": {"per_account": self.account.limit, "per_ip": self.ip.limit,
                       "window_seconds": int(self.account.window_s)},
        }

    def clear_account(self, email: str, ip: str | None = None) -> int:
        """Forget failures for `email`: from one IP, or from every IP plus its wrong
        current-password attempts. Returns (email, IP) buckets cleared."""
        email = self._email_key(email)
        if ip is not None:
            key = self._account_key(email, ip)
            found = key in self.account._hits
            self.account.clear(key)
            return int(found)
        keys = [k for k in list(self.account._hits) if k.rpartition("|")[0] == email]
        for k in keys:
            self.account.clear(k)
        self.reauth_clear(email)
        return len(keys)

    def clear_ip(self, ip: str) -> int:
        """Forget the per-IP failures for `ip` (the (email, IP) pairs are left alone)."""
        found = ip in self.ip._hits
        self.ip.clear(ip)
        return int(found)


login_throttle = LoginThrottle(
    per_account=settings.LOGIN_MAX_FAILURES,
    per_ip=settings.LOGIN_MAX_FAILURES_PER_IP,
    window_s=settings.LOGIN_LOCKOUT_SECONDS,
)
