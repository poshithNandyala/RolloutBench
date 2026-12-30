"""Bounded, opt-in performance sampling of a single trusted staging candidate."""

from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .approval import check_lock
from .metrics import number
from .model import State, SuiteError, clone
from .release import Plan, prepare

COMMANDS = {"load"}


@dataclass(frozen=True)
class _Observation:
    start: float
    finish: float
    success: bool
    cost: float | None


def _sample(
    plan: Plan,
    requests: int,
    concurrency: int,
    max_rps: float,
    max_seconds: float,
    max_cost_usd: float | None,
) -> list[_Observation]:
    # One shared, paced queue for all threads. Never enqueue a task per request.
    pending = iter(range(requests))
    observations: list[_Observation] = []
    admission = threading.Lock()
    accounting = threading.Lock()
    stop = threading.Event()
    limit = None if max_cost_usd is None else Decimal(str(max_cost_usd))
    spent = Decimal(0)
    origin = next_start = time.perf_counter()
    deadline = origin + max_seconds

    def worker() -> None:
        nonlocal next_start, spent
        for _ in range(requests):
            with admission:
                index = next(pending, None)
                if index is None or next_start >= deadline or stop.is_set():
                    return
                delay = next_start - time.perf_counter()
                if delay > 0 and stop.wait(delay):
                    return
                case = plan.cases[index % len(plan.cases)]
                payload = clone(case["input"])
                start = time.perf_counter()
                if start >= deadline or stop.is_set():
                    return
                next_start = start + 1 / max_rps
            try:
                response = plan.candidate.invoke(case["id"], payload)
                outcome = _Observation(
                    start - origin, time.perf_counter() - origin, True, response.get("cost_usd")
                )
            except Exception:
                # Keep target data and exception messages out of the report.
                outcome = _Observation(start - origin, time.perf_counter() - origin, False, None)
            with accounting:
                observations.append(outcome)
                if limit is not None:
                    if outcome.cost is None:
                        stop.set()
                    else:
                        spent += Decimal(str(outcome.cost))
                        if spent > 0 and spent >= limit:
                            stop.set()

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(worker) for _ in range(concurrency)]
        for future in futures:
            future.result()
    return observations


def _stats(observations: list[_Observation], seconds: float) -> State:
    count = len(observations)
    successes = sum(o.success for o in observations)
    durations = sorted((o.finish - o.start) * 1000 for o in observations)
    result = {
        "seconds": seconds,
        "completed": count,
        "successes": successes,
        "errors": count - successes,
        "error_rate": (count - successes) / count if count else None,
        "rps": count / seconds,
        "success_rps": successes / seconds,
    }
    for p in (50, 95, 99):
        result[f"p{p}_ms"] = durations[math.ceil(count * p / 100) - 1] if count else None
    return result


def _windows(observations: list[_Observation], seconds: float) -> list[State]:
    # Retain occupied windows only. A slow request can span a long idle interval.
    groups: dict[int, list[_Observation]] = defaultdict(list)
    last = math.ceil(seconds) - 1
    for observation in observations:
        groups[min(int(observation.finish), last)].append(observation)
    return [{"offset_s": i, **_stats(groups[i], min(1.0, seconds - i))} for i in sorted(groups)]


def profile(
    path: Path | str,
    *,
    requests: int,
    concurrency: int,
    allow_live: bool = False,
    max_rps: float = 5.0,
    max_seconds: float = 60.0,
    max_error_rate: float = 0.0,
    max_p95_ms: float | None = None,
    min_success_rps: float | None = None,
    max_cost_usd: float | None = None,
    lock: str | Path | None = None,
) -> State:
    """Measure adapter calls, without grading, retries, baseline requests or replay timings."""
    if allow_live is not True:
        raise SuiteError("Only profile an approved staging candidate. Opt in with --allow-live.")
    if type(requests) is not int or not 1 <= requests <= 500:
        raise SuiteError("requests must be an integer from 1 to 500")
    if type(concurrency) is not int or not 1 <= concurrency <= min(8, requests):
        raise SuiteError("concurrency must be 1 to 8 and cannot exceed requests")
    if not number(max_rps) or not 0.2 <= max_rps <= 20:
        raise SuiteError("max_rps must be between 0.2 and 20")
    if not number(max_seconds) or not 0 < max_seconds <= 600:
        raise SuiteError("max_seconds must be positive and at most 600")
    if not number(max_error_rate) or max_error_rate > 1:
        raise SuiteError("max_error_rate must be between 0 and 1")
    for bound in (max_p95_ms, min_success_rps, max_cost_usd):
        if bound is not None and not number(bound):
            raise SuiteError("Performance limits must be nonnegative finite numbers")
    plan = prepare(path)
    if lock is not None:
        check_lock(plan, Path(lock))
    if plan.candidate.info["type"] == "replay":
        raise SuiteError("Choose a live staging candidate. Replay timings cannot measure load.")
    observations = _sample(plan, requests, concurrency, max_rps, max_seconds, max_cost_usd)
    seconds = max((o.finish for o in observations), default=max_seconds)
    seconds = max(seconds, 1e-9)
    summary = _stats(observations, seconds)
    costs = [o.cost for o in observations if o.cost is not None]
    summary["cost_usd"] = (
        float(sum(Decimal(str(cost)) for cost in costs))
        if observations and len(costs) == len(observations)
        else None
    )
    summary["cost_observations"] = len(costs)
    gates = []
    for gate, actual, limit in (
        ("min_completed", summary["completed"], requests),
        ("min_successes", summary["successes"], 1),
        ("max_seconds", seconds, max_seconds),
        ("max_error_rate", summary["error_rate"], max_error_rate),
        ("max_p95_ms", summary["p95_ms"], max_p95_ms),
        ("min_success_rps", summary["success_rps"], min_success_rps),
        ("max_cost_usd", summary["cost_usd"], max_cost_usd),
    ):
        if limit is not None:
            passed = actual is not None and (
                actual >= limit if gate.startswith("min") else actual <= limit
            )
            gates.append({"name": gate, "actual": actual, "limit": limit, "passed": passed})
    return {
        "schema": "rolloutbench/load-v1",
        "project": plan.project,
        "candidate": plan.candidate.info,
        "dataset_hash": plan.dataset_hash,
        "requests": requests,
        "concurrency": concurrency,
        "max_rps": max_rps,
        "summary": summary,
        "windows": _windows(observations, seconds),
        "gates": gates,
        "ok": all(item["passed"] for item in gates),
    }


def register(commands: argparse._SubParsersAction) -> None:
    cmd = commands.add_parser(
        "load",
        allow_abbrev=False,
        help="Profile an approved staging candidate with bounded requests",
    )
    cmd.add_argument("path", type=Path, nargs="?", default=Path("bench.toml"))
    cmd.add_argument(
        "--allow-live",
        action="store_true",
        help="Confirm authorized staging use, side effects and potential charges",
    )
    cmd.add_argument("--requests", type=int, required=True, help="Total calls, 1 to 500")
    cmd.add_argument(
        "--concurrency", type=int, required=True, help="Maximum simultaneous calls, 1 to 8"
    )
    cmd.add_argument(
        "--max-rps",
        type=float,
        default=5.0,
        help="Global start rate, 0.2 to 20 per second (default 5)",
    )
    cmd.add_argument(
        "--max-seconds",
        type=float,
        default=60.0,
        help="Admission deadline and total time limit, up to 600 s",
    )
    cmd.add_argument("--max-error-rate", type=float, default=0.0)
    cmd.add_argument("--max-p95-ms", type=float)
    cmd.add_argument("--min-success-rps", type=float)
    cmd.add_argument(
        "--max-cost-usd",
        type=float,
        help="Stop admitting calls on reported spend. In-flight calls can overshoot.",
    )
    cmd.add_argument("--lock", type=Path, help="Verify the reviewed project before starting")
    cmd.add_argument(
        "--out", type=Path, help="New summary JSON file. Existing files are preserved."
    )


def main(args: argparse.Namespace) -> int:
    options = {k: v for k, v in vars(args).items() if k not in {"command", "path", "out"}}
    try:
        if args.out and (
            args.out.exists() or args.out.is_symlink() or not args.out.parent.is_dir()
        ):
            raise SuiteError("Choose a new report file in an existing directory")
        report = profile(args.path, **options)
        if args.out:
            with args.out.open("x", encoding="utf-8") as f:
                json.dump(report, f, indent=2, allow_nan=False)
                f.write("\n")
        summary = report["summary"]
        print(
            "PASS" if report["ok"] else "BLOCK",
            f"{summary['completed']}/{args.requests} calls | {summary['errors']} errors | "
            f"{summary['rps']:.2f} calls/s | {summary['success_rps']:.2f} successes/s",
        )
        if summary["completed"]:
            print(" | ".join(f"{key} {summary[key]:.2f}" for key in ("p50_ms", "p95_ms", "p99_ms")))
        for gate in report["gates"]:
            if not gate["passed"]:
                print(f"  BLOCK {gate['name']} (observed {gate['actual']}, limit {gate['limit']})")
        return 0 if report["ok"] else 1
    except (OSError, ValueError, OverflowError) as exc:
        print(f"rolloutbench: {exc}", file=sys.stderr)
        return 2
