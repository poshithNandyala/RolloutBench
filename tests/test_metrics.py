"""Contracts for release gates. Kept separate from the synthetic integration examples."""

import pytest

from rolloutbench import SuiteError
from rolloutbench.metrics import classify, summarize, validate_gates


def outcome(passed=True, score=1.0, price=0.01, ms=1):
    return {
        "error": None,
        "passed": passed,
        "score": score,
        "latency_ms": ms,
        "input_tokens": 5,
        "output_tokens": 3,
        "cost_usd": price,
    }


def pair(a, b, key="one"):
    return {"id": key, "baseline": a, "candidate": b, "change": classify(a, b)}


def test_pairing_holds_even_when_net_pass_rate_is_identical():
    success = outcome()
    failure = outcome(False, 0.5)
    rows = [pair(success, failure), pair(failure, success)]
    s = summarize(rows, validate_gates({"min_pass_rate": 0.5}))
    assert s["cases"] == 1
    assert s["always_passed"] == 0
    assert s["fixes"] == s["regressions"] == 1
    assert s["candidate"]["score"] == 0.75
    assert not s["ok"]
    assert summarize(rows, validate_gates({"min_pass_rate": 0.5, "max_regressions": 1}))["ok"]


def test_nearest_rank_and_usage_sums():
    rows = [pair(outcome(), outcome(ms=i)) for i in range(20, 0, -1)]
    s = summarize(rows, validate_gates({"max_tokens": 160, "max_cost_usd": 0.2, "max_p95_ms": 19}))
    assert s["ok"]
    assert s["candidate"]["p95_ms"] == 19
    assert s["candidate"]["mean_ms"] == 10.5
    assert s["candidate"]["cost_usd"] == 0.20
    assert s["candidate"]["tokens"] == 160


@pytest.mark.parametrize(
    "name,value",
    [
        ("max_p95_ms", 1.5),
        ("max_p95_increase_pct", 99),
        ("max_tokens", 7),
        ("max_cost_usd", 0.015),
        ("max_cost_increase_pct", 90),
        ("max_score_drop", 0.01),
        ("min_score", 0.99),
        ("max_pass_rate_drop", 0.5),
    ],
)
def test_blocking_thresholds(name, value):
    row = pair(outcome(), outcome(name != "max_pass_rate_drop", score=0.9, price=0.02, ms=2))
    s = summarize([row], validate_gates({"min_pass_rate": 0, "max_regressions": 1, name: value}))
    assert [g["name"] for g in s["gates"] if not g["passed"]] == [name]


@pytest.mark.parametrize(
    "field,gate",
    [("latency_ms", "max_p95_ms"), ("cost_usd", "max_cost_usd"), ("output_tokens", "max_tokens")],
)
def test_incomplete_measurements_never_substitute_zero(field, gate):
    rows = [pair(outcome(), outcome()), pair(outcome(), {**outcome(), field: None})]
    assert summarize(rows, validate_gates({}))["ok"]
    s = summarize(rows, validate_gates({gate: 100}))
    assert not s["ok"]
    assert next(g for g in s["gates"] if g["name"] == gate)["actual"] is None


def test_unknown_ratio_and_zero_baseline():
    budget = validate_gates({"max_cost_increase_pct": 100})
    assert not summarize([pair(outcome(price=0), outcome())], budget)["ok"]
    assert summarize([pair(outcome(price=0), outcome(price=0))], budget)["ok"]


@pytest.mark.parametrize(
    "cfg",
    [
        {"min_score": True},
        {"min_pass_rate": 1.4},
        {"max_regressions": 1.1},
        {"max_cost_usd": float("nan")},
        {"max_tokens": -1},
        {"max_errors": 2},
        {"max_cost": 5},
        42,
    ],
)
def test_invalid_gates_rejected(cfg):
    with pytest.raises(SuiteError):
        validate_gates(cfg)
