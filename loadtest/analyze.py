#!/usr/bin/env python3
"""Summarize a load test and compare it with the December baseline.

    python3 loadtest/analyze.py loadtest/results/<run-id>
    python3 loadtest/analyze.py loadtest/results/<run-id> loadtest/results/<other-run-id>

run.sh also uses it on one level's file: `--check` (exit 1 on any error) and `--not-overloaded`.
"""
import json
import sys
from pathlib import Path

# Runs full-223357 and knee-225233 (2026-12-15), before the optimizations: students -> p95 seconds to first word.
BASELINE = {1: 5.1, 5: 9.1, 6: 10.1, 8: 42.5, 10: 45.2, 15: 108.6}


def val(metrics, name, key, default=0.0):
    m = metrics.get(name, {})
    values = m.get("values", m)  # k6 summary-export is flat; older format nests under "values"
    try:
        return values[key]
    except (KeyError, TypeError):
        return default


def load(path: Path) -> dict:
    m = json.loads(path.read_text()).get("metrics", {})
    row = {
        "queries": int(val(m, "lt_queries_total", "count")),
        "errors": val(m, "lt_error_rate", "value"),
        "ttft50": val(m, "lt_ttft", "med") / 1000,
        "ttft95": val(m, "lt_ttft", "p(95)") / 1000,
        "e2e95": val(m, "lt_e2e", "p(95)") / 1000,
        "tokps50": val(m, "lt_tokps", "med"),
        "refused": val(m, "lt_refused_rate", "value"),
        "unverified": val(m, "lt_unverified_rate", "value"),
    }
    if row["errors"] >= 0.10 or row["ttft95"] > 30 or row["queries"] == 0:
        row["verdict"] = "overload"
    elif row["errors"] <= 0.02 and row["refused"] <= 0.05 and row["ttft95"] <= 10 and row["tokps50"] >= 15:
        row["verdict"] = "good"
    else:
        row["verdict"] = "usable"
    return row


def load_run(folder: Path) -> dict[int, dict]:
    files = {int(f.stem.split("-")[1]): f for f in folder.glob("vus-*.json")}
    return {vus: load(files[vus]) for vus in sorted(files)}


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] in ("--check", "--not-overloaded"):
        if not Path(args[1]).exists():
            return 1
        row = load(Path(args[1]))
        if args[0] == "--check":
            return 0 if row["queries"] and not row["errors"] else 1
        return 1 if row["verdict"] == "overload" else 0

    out = Path(args[0] if args else "loadtest/results")
    rows = load_run(out)
    if not rows:
        print(f"no vus-*.json files in {out}")
        return 1
    before = {v: r["ttft95"] for v, r in load_run(Path(args[1])).items()} if len(args) > 1 else BASELINE

    print("First word = seconds from sending the question to the first word of the answer.\n")
    print(f"{'students':>8} {'answers':>7} {'errors':>6} {'first word':>10} {'p95':>7} {'before':>7} {'finished':>8} "
          f"{'tok/s':>5} {'refused':>7} {'unverif.':>8} {'verdict':>9}")
    for vus, r in rows.items():
        old = f"{before[vus]:.1f}s" if vus in before else "-"
        print(f"{vus:>8} {r['queries']:>7} {r['errors']:>6.1%} {r['ttft50']:>9.1f}s {r['ttft95']:>6.1f}s {old:>7} "
              f"{r['e2e95']:>7.1f}s {r['tokps50']:>5.0f} {r['refused']:>7.0%} {r['unverified']:>8.0%} {r['verdict']:>9}")

    good = [v for v, r in rows.items() if r["verdict"] == "good"]
    usable = [v for v, r in rows.items() if r["verdict"] != "overload"]
    print(f"\ngood   (errors <= 2%, refused <= 5%, p95 first word <= 10 s, >= 15 tok/s): up to {max(good, default=0)} students")
    print(f"usable (errors < 10%, p95 first word <= 30 s): up to {max(usable, default=0)} students")
    return 0


if __name__ == "__main__":
    sys.exit(main())
