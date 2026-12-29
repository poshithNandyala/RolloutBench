"""Paired release metrics. Missing observations stay unknown, including for gates."""

from __future__ import annotations

import math
from collections import Counter
from decimal import Decimal
from typing import Any

from .model import State, SuiteError

# A release is green only when the candidate passes its configured checks and
# neither version errored. Tolerances may be relaxed explicitly in the project.
DEFAULT_GATES: State = {"max_regressions": 0, "min_pass_rate": 1.0}
RATES = {"min_pass_rate", "min_score", "max_score_drop", "max_pass_rate_drop"}
LIMITS = RATES | {
    "max_regressions",
    "max_p95_ms",
    "max_p95_increase_pct",
    "max_cost_usd",
    "max_cost_increase_pct",
    "max_tokens",
}


def number(value: Any) -> bool:
    return type(value) in (int, float) and 0 <= value <= 1e100


def validate_gates(config: Any) -> State:
    if not isinstance(config, dict):
        raise SuiteError("gates must be a TOML table")
    for key, value in config.items():
        if key not in LIMITS:
            raise SuiteError(f"Unknown gate {key}")
        if not number(value) or (key in RATES and value > 1):
            raise SuiteError(f"Invalid threshold for {key}")
        if key in {"max_regressions", "max_tokens"} and type(value) is not int:
            raise SuiteError(f"{key} requires an integer")
    return {**DEFAULT_GATES, **config}


def classify(left: State, right: State) -> str:
    if left.get("error") or right.get("error"):
        return "error"
    if left["passed"] and not right["passed"]:
        return "regression"
    if right["passed"] and not left["passed"]:
        return "fix"
    return "stable" if right["passed"] else "persistent"


def _metrics(sides: list[State]) -> State:
    n = len(sides)
    durations = sorted(side["latency_ms"] for side in sides if side["latency_ms"] is not None)
    costs = [Decimal(str(side["cost_usd"])) for side in sides if side["cost_usd"] is not None]
    counts = [
        side["input_tokens"] + side["output_tokens"]
        for side in sides
        if side["input_tokens"] is not None and side["output_tokens"] is not None
    ]
    passes = sum(side["passed"] for side in sides)
    return {
        "passed": passes,
        "pass_rate": passes / n,
        "score": math.fsum(side["score"] for side in sides) / n,
        "p95_ms": durations[math.ceil(0.95 * n) - 1] if len(durations) == n else None,
        "mean_ms": math.fsum(durations) / n if len(durations) == n else None,
        "cost_usd": float(sum(costs)) if len(costs) == n else None,
        "tokens": sum(counts) if len(counts) == n else None,
        "coverage": {"cost": len(costs), "latency": len(durations), "tokens": len(counts)},
    }


def _increase(old: float | None, new: float | None) -> float | None:
    if old is None or new is None:
        return None
    if old == 0:
        return 0.0 if new == 0 else None
    change = 100 * (new / old - 1)
    return change if math.isfinite(change) else None


def summarize(rows: list[State], thresholds: State) -> State:
    if not rows:
        raise SuiteError("No cases to evaluate")
    baseline = _metrics([r["baseline"] for r in rows])
    candidate = _metrics([r["candidate"] for r in rows])
    counts = Counter(row["change"] for row in rows)
    values = {
        "max_regressions": counts["regression"],
        "min_pass_rate": candidate["pass_rate"],
        "min_score": candidate["score"],
        "max_score_drop": baseline["score"] - candidate["score"],
        "max_pass_rate_drop": baseline["pass_rate"] - candidate["pass_rate"],
        "max_p95_ms": candidate["p95_ms"],
        "max_p95_increase_pct": _increase(baseline["p95_ms"], candidate["p95_ms"]),
        "max_cost_usd": candidate["cost_usd"],
        "max_cost_increase_pct": _increase(baseline["cost_usd"], candidate["cost_usd"]),
        "max_tokens": candidate["tokens"],
        "max_errors": counts["error"],
    }
    gates = []
    for name, limit in {**thresholds, "max_errors": 0}.items():
        actual = values[name]
        passed = actual is not None and (
            (actual >= limit if name.startswith("min_") else actual <= limit)
            or math.isclose(actual, limit, abs_tol=1e-14, rel_tol=1e-14)
        )
        gates.append({"name": name, "limit": limit, "actual": actual, "passed": passed})
    unique = {row["id"] for row in rows}
    failed = {row["id"] for row in rows if not row["candidate"]["passed"]}
    return {
        "ok": all(gate["passed"] for gate in gates),
        "total": len(rows),
        "cases": len(unique),
        "always_passed": len(unique - failed),
        "regressions": counts["regression"],
        "fixes": counts["fix"],
        "errors": counts["error"],
        "persistent": counts["persistent"],
        "baseline": baseline,
        "candidate": candidate,
        "gates": gates,
    }
