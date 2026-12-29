"""Measure local replay evaluation and verify a single known regression.

Run from a checkout with python scripts/scale_check.py --cases 10000 --jobs 1.
Only evaluate() is timed. The result excludes fixture generation, report rendering,
model inference and network traffic. Exit zero means the expected release block
was verified. It does not measure production traffic capacity.
"""

import argparse
import json
import sys
import tracemalloc
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

# Benchmark this checkout even when a different wheel is installed.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rolloutbench import __version__, evaluate


def write_fixtures(root: Path, count: int) -> Path:
    config = root / "bench.toml"
    config.write_text(
        'dataset = "orders.jsonl"\n'
        '[baseline]\ntype = "replay"\npath = "old.jsonl"\n'
        '[candidate]\ntype = "replay"\npath = "new.jsonl"\n',
        encoding="utf-8",
    )
    with (
        (root / "orders.jsonl").open("w", encoding="utf-8") as cases,
        (root / "old.jsonl").open("w", encoding="utf-8") as baseline,
        (root / "new.jsonl").open("w", encoding="utf-8") as candidate,
    ):
        for order in range(1, count + 1):
            key = f"order-{order}"
            cents = 100 + order % 900
            case = {"id": key, "input": {"subtotal_cents": cents}, "expected": cents}
            # The last order is charged twice. All other outputs agree exactly.
            charged = cents * 2 if order == count else cents
            print(json.dumps(case), file=cases)
            print(json.dumps({"id": key, "output": cents}), file=baseline)
            print(json.dumps({"id": key, "output": charged}), file=candidate)
    return config


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=10_000)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument(
        "--trace-memory",
        action="store_true",
        help="Measure peak Python allocations during evaluate(). Tracing slows the run.",
    )
    args = parser.parse_args()
    if args.cases < 1 or not 1 <= args.jobs <= 64:
        parser.error("--cases must be positive and --jobs must be between 1 and 64")

    with TemporaryDirectory(prefix="rolloutbench-") as folder:
        project = write_fixtures(Path(folder), args.cases)
        if args.trace_memory:
            tracemalloc.start()
        start = perf_counter()
        report = evaluate(project, jobs=args.jobs)
        elapsed = perf_counter() - start
        peak_mib = None
        if args.trace_memory:
            peak_mib = round(tracemalloc.get_traced_memory()[1] / 2**20, 2)
            tracemalloc.stop()

    summary = report.summary
    rows = report.data["rows"]
    failed = sorted(g["name"] for g in summary["gates"] if not g["passed"])
    verified = (
        not report.ok
        and failed == ["max_regressions", "min_pass_rate"]
        and summary["total"] == summary["cases"] == len(rows) == args.cases
        and summary["baseline"]["passed"] == args.cases
        and summary["candidate"]["passed"] == args.cases - 1
        and summary["regressions"] == 1
        and summary["errors"] == 0
        and all(
            row["id"] == f"order-{i}"
            and row["change"] == ("regression" if i == args.cases else "stable")
            for i, row in enumerate(rows, 1)
        )
    )
    result = {
        "rolloutbench": __version__,
        "python": sys.version.split()[0],
        "workload": "synthetic replay",
        "cases": args.cases,
        "jobs": args.jobs,
        "seconds": round(elapsed, 6),
        "pairs_per_second": round(args.cases / elapsed, 2),
        "traced_python_peak_mib": peak_mib,
        "baseline_passed": summary["baseline"]["passed"],
        "candidate_passed": summary["candidate"]["passed"],
        "regressions": summary["regressions"],
        "failed_gates": failed,
        "release": "PASS" if report.ok else "BLOCK",
        "verified": verified,
    }
    print(json.dumps(result, indent=2))
    return 0 if verified else 1


if __name__ == "__main__":
    raise SystemExit(main())
