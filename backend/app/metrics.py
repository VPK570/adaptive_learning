"""Process-local request metrics for the admin observability endpoint."""
import time
from collections import Counter, deque

_MAX_LATENCIES = 1000
_MAX_ERRORS = 20


class Metrics:
    def __init__(self) -> None:
        self.started_at = time.time()
        self.total = 0
        self.by_status: Counter[str] = Counter()
        self.by_path: Counter[str] = Counter()
        self.durations: deque[float] = deque(maxlen=_MAX_LATENCIES)
        self.recent_errors: deque[dict] = deque(maxlen=_MAX_ERRORS)

    def record(self, method: str, path: str, status_code: int, duration_ms: float, request_id: str = "") -> None:
        self.total += 1
        self.by_status[f"{status_code // 100}xx"] += 1
        parts = [p for p in path.split("/") if p]
        self.by_path["/" + parts[0] if parts else "/"] += 1
        self.durations.append(duration_ms)
        if status_code >= 500:
            self.recent_errors.append({
                "time": time.time(),
                "method": method,
                "path": path,
                "status": status_code,
                "request_id": request_id,
                "duration_ms": round(duration_ms, 1),
            })

    def snapshot(self) -> dict:
        for label in ("2xx", "3xx", "4xx", "5xx"):
            self.by_status.setdefault(label, 0)
        errors = self.by_status["5xx"]
        latencies = sorted(self.durations)
        return {
            "uptime_seconds": round(time.time() - self.started_at, 1),
            "requests": {
                "total": self.total,
                "by_status": dict(self.by_status),
                "errors": errors,
                "error_rate": round(errors / self.total, 4) if self.total else 0.0,
            },
            "latency_ms": {
                "avg": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
                "p50": round(latencies[int(len(latencies) * 0.50)], 1) if latencies else 0.0,
                "p95": round(latencies[min(int(len(latencies) * 0.95), len(latencies) - 1)], 1) if latencies else 0.0,
            },
            "top_paths": [{"path": p, "count": c} for p, c in self.by_path.most_common(10)],
            "recent_errors": list(self.recent_errors),
        }


metrics = Metrics()
