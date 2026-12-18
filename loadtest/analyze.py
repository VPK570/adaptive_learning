#!/usr/bin/env python3
"""Summarize k6 level results: python3 loadtest/analyze.py loadtest/results/<run-id>"""
import json
import sys
from pathlib import Path


def val(metrics, name, key, default=0.0):
    m = metrics.get(name, {})
    values = m.get("values", m)  # k6 summary-export is flat; older format nests under "values"
    try:
        return values[key]
    except (KeyError, TypeError):
        return default


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "loadtest/results")
    rows = []
    for f in sorted(out.glob("vus-*.json"), key=lambda p: int(p.stem.split("-")[1])):
        data = json.loads(f.read_text())
        m = data.get("metrics", {})
        vus = int(f.stem.split("-")[1])
        rows.append(
            {
                "vus": vus,
                "queries": int(val(m, "lt_queries_total", "count")),
                "errors": val(m, "lt_error_rate", "value"),
                "ttft50": val(m, "lt_ttft", "med") / 1000,
                "ttft95": val(m, "lt_ttft", "p(95)") / 1000,
                "e2e95": val(m, "lt_e2e", "p(95)") / 1000,
                "tokps50": val(m, "lt_tokps", "med"),
                "tokens": int(val(m, "lt_tokens_total", "count")),
            }
        )

    if not rows:
        print(f"no vus-*.json files in {out}")
        return

    print(f"{'VUs':>4} {'queries':>7} {'err%':>5} {'TTFT50':>7} {'TTFT95':>7} {'E2E95':>7} {'tok/s50':>7} {'verdict':>9}")
    good, usable = [], []
    for r in rows:
        if r["errors"] >= 0.10 or r["ttft95"] > 30 or r["queries"] == 0:
            verdict = "overload"
        elif r["errors"] <= 0.02 and r["ttft95"] <= 10 and r["tokps50"] >= 15:
            verdict = "good"
            good.append(r["vus"])
        else:
            verdict = "usable"
            usable.append(r["vus"])
        print(
            f"{r['vus']:>4} {r['queries']:>7} {r['errors'] * 100:>4.1f}% "
            f"{r['ttft50']:>6.2f}s {r['ttft95']:>6.2f}s {r['e2e95']:>6.1f}s "
            f"{r['tokps50']:>7.1f} {verdict:>9}"
        )

    print()
    print(f"good UX (err<=2%, p95 TTFT<=10s, >=15 tok/s): up to {max(good) if good else 0} people")
    print(f"usable  (err<=10%, p95 TTFT<=30s, any speed): up to {max(good + usable) if good or usable else 0} people")


if __name__ == "__main__":
    main()
