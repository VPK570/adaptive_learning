from app.metrics import Metrics


def test_metrics_records_requests_and_errors():
    m = Metrics()
    m.record("GET", "/healthz", 200, 10.0, "abc")
    m.record("POST", "/query/ask", 422, 20.0)
    m.record("GET", "/query/stream", 500, 30.0, "def")

    snap = m.snapshot()
    assert snap["requests"]["total"] == 3
    assert snap["requests"]["by_status"] == {"2xx": 1, "3xx": 0, "4xx": 1, "5xx": 1}
    assert snap["requests"]["errors"] == 1
    assert snap["requests"]["error_rate"] == 0.3333
    assert snap["latency_ms"]["avg"] == 20.0
    assert snap["top_paths"][0] == {"path": "/query", "count": 2}
    assert snap["recent_errors"][0]["path"] == "/query/stream"
    assert snap["recent_errors"][0]["request_id"] == "def"


def test_metrics_empty_snapshot():
    snap = Metrics().snapshot()
    assert snap["requests"]["total"] == 0
    assert snap["latency_ms"] == {"avg": 0.0, "p50": 0.0, "p95": 0.0}
    assert snap["recent_errors"] == []
