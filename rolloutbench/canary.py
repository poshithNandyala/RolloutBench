"""Validate release evidence, then optionally drive trusted local deployment hooks."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import time
import tomllib
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dataset import _parse
from .journal import read_run
from .model import State, SuiteError, canonical

COMMANDS = {"canary"}
_PHASES = ("start", "measure", "promote", "rollback")
_MAX_METRICS = 64 * 1024


@dataclass(frozen=True)
class _Plan:
    root: Path
    context: State
    hooks: dict[str, list[str]]
    windows: int
    interval: float
    timeout: float
    minimum: int
    error_rate: float
    p95: float


class _Stopped(Exception):
    """A safe description of why the canary cannot continue."""


def _number(value: Any, low: float, high: float, *, integer: bool = False) -> bool:
    return (type(value) is int or (not integer and type(value) is float)) and low <= value <= high


def _command(argv: Any, root: Path, phase: str) -> list[str]:
    if (
        not isinstance(argv, list)
        or not argv
        or any(not isinstance(arg, str) or "\0" in arg for arg in argv)
        or not argv[0].strip()
    ):
        raise SuiteError(f"hooks.{phase} must be an array starting with an executable")
    name: str = argv[0]
    if "/" in name or "\\" in name:
        name = str((root / name).absolute())
    executable = shutil.which(name)
    if not executable or Path(executable).suffix.lower() in {".bat", ".cmd"}:
        raise SuiteError(
            f"hooks.{phase} needs an available executable. Batch files are unsupported"
        )
    return [str(Path(executable).absolute()), *argv[1:]]


def _prepare(path: Path, report: Path) -> _Plan:
    try:
        plan = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        run = read_run(report)
    except (OSError, ValueError, RecursionError):
        raise SuiteError("Cannot read the TOML plan or validate the release report") from None
    if set(plan) - {"project", "revision", "dataset_hash", "policy", "hooks"}:
        raise SuiteError("Unknown canary plan field")
    if (
        run["scope"]
        or run.get("candidate_run") is not None
        or type(run.get("jobs")) is not int
        or run["jobs"] < 1
        or not run["rows"]
        or run["summary"]["ok"] is not True
        or run["summary"]["errors"]
    ):
        raise SuiteError("Canary requires a full passing release run, without filters or diff")
    if run["candidate"]["type"] not in {"python", "command", "ollama", "http", "openai"}:
        raise SuiteError("Evaluate a live candidate before a canary. Replay cannot be deployed")
    revision = run["candidate"]["revision"]
    if (
        plan.get("project") != run["project"]
        or plan.get("revision") != revision
        or not re.fullmatch("[a-f0-9]{12}", revision)
        or plan.get("dataset_hash", run["dataset_hash"]) != run["dataset_hash"]
    ):
        raise SuiteError("Plan must match the release project, candidate revision and dataset")
    p = plan.get("policy")
    limits = {
        "windows": (1, 60),
        "interval_seconds": (0, 3600),
        "timeout_seconds": (0.05, 300),
        "min_samples": (1, 10**12),
        "max_error_rate": (0, 1),
        "max_p95_ms": (0.001, 86_400_000),
    }
    if not isinstance(p, dict) or p.keys() != limits.keys():
        raise SuiteError("Required policy fields: " + ", ".join(limits))
    for key, (low, high) in limits.items():
        if not _number(p[key], low, high, integer=key in {"windows", "min_samples"}):
            raise SuiteError(f"Invalid policy.{key}. Expected a value in [{low}, {high}]")
    hooks = plan.get("hooks")
    if not isinstance(hooks, dict) or set(hooks) != set(_PHASES):
        raise SuiteError("Provide exactly four hooks: start, measure, promote and rollback")
    root = path.resolve().parent
    return _Plan(
        root,
        {
            "project": run["project"],
            "run_id": run["id"],
            "revision": revision,
            "dataset_hash": run["dataset_hash"],
            "windows": p["windows"],
            "interval_seconds": p["interval_seconds"],
        },
        {phase: _command(hooks[phase], root, phase) for phase in _PHASES},
        p["windows"],
        p["interval_seconds"],
        p["timeout_seconds"],
        p["min_samples"],
        p["max_error_rate"],
        p["max_p95_ms"],
    )


def _invoke(plan: _Plan, attempt: str, phase: str, window: int = 0) -> None:
    context = {**plan.context, "attempt_id": attempt, "phase": phase, "window": window}
    try:
        result = subprocess.run(
            plan.hooks[phase],
            cwd=plan.root,
            input=(canonical(context) + "\n").encode(),
            stdout=subprocess.PIPE if phase == "measure" else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=plan.timeout,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise _Stopped(f"{phase} timed out") from None
    except (OSError, ValueError):
        raise _Stopped(f"could not run {phase}") from None
    if result.returncode:
        raise _Stopped(f"{phase} returned a failure")
    if phase == "measure":
        _evaluate(plan, context, result.stdout)


def _evaluate(plan: _Plan, context: State, output: bytes) -> None:
    if len(output) > _MAX_METRICS:
        raise _Stopped("measurement exceeded 64 KiB")
    try:
        stats = _parse(output.decode("utf-8"))
    except (ValueError, RecursionError):
        raise _Stopped("invalid measurement JSON") from None
    if (
        not isinstance(stats, dict)
        or type(stats.get("window")) is not int
        or any(stats.get(k) != context[k] for k in ("revision", "attempt_id", "window"))
    ):
        raise _Stopped("measurement does not match the current revision, attempt and window")
    samples, errors, p95 = (stats.get(k, -1) for k in ("samples", "errors", "p95_ms"))
    if (
        not _number(samples, 1, 10**12, integer=True)
        or not _number(errors, 0, samples, integer=True)
        or not _number(p95, 0, 86_400_000)
    ):
        raise _Stopped("invalid or missing samples, errors or p95_ms")
    print(
        f"Window {context['window']}/{plan.windows}: {samples} samples, "
        f"{errors} errors ({errors / samples:.3%}), p95 {p95:g} ms",
        flush=True,
    )
    if samples < plan.minimum:
        raise _Stopped("insufficient samples")
    if errors / samples > plan.error_rate:
        raise _Stopped("error rate above limit")
    if p95 > plan.p95:
        raise _Stopped("p95 latency above limit")


def _apply(plan: _Plan) -> int:
    attempt = uuid.uuid4().hex
    print(f"Starting canary attempt {attempt}", flush=True)
    # Even a timed-out start or promote may have changed traffic before it failed.
    try:
        _invoke(plan, attempt, "start")
        for window in range(1, plan.windows + 1):
            time.sleep(plan.interval)
            _invoke(plan, attempt, "measure", window)
        _invoke(plan, attempt, "promote")
    except (Exception, KeyboardInterrupt) as exc:
        reason = str(exc) if isinstance(exc, _Stopped) else "interrupted or unexpected failure"
        try:
            _invoke(plan, attempt, "rollback")
        except (Exception, KeyboardInterrupt):
            print(
                f"Canary stopped: {reason}. ROLLBACK FAILED. Verify traffic and restore manually.",
                file=sys.stderr,
            )
            return 3
        print(f"Canary stopped: {reason}. Rollback hook succeeded.", file=sys.stderr)
        return 1
    print("All windows passed. Promotion hook succeeded.")
    return 0


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "canary",
        allow_abbrev=False,
        help="Validate a release and optionally run trusted local rollout hooks",
    )
    parser.add_argument("plan", type=Path, help="Trusted canary TOML file")
    parser.add_argument("--report", type=Path, required=True, help="Release folder or results.json")
    parser.add_argument("--apply", action="store_true", help="Execute hooks and change traffic")


def main(args: argparse.Namespace) -> int:
    try:
        plan = _prepare(args.plan, args.report)
    except (OSError, ValueError, RuntimeError) as exc:
        detail = str(exc) if isinstance(exc, SuiteError) else "Check plan and local paths"
        print(f"rolloutbench canary: {detail}. No hooks ran.", file=sys.stderr)
        return 2
    print(
        f"Release {plan.context['run_id']} / revision {plan.context['revision']}\n"
        f"{plan.windows} windows, wait {plan.interval:g}s each, hook timeout {plan.timeout:g}s. "
        f"Require >= {plan.minimum} samples, error rate <= {plan.error_rate:.3%}, "
        f"p95 <= {plan.p95:g} ms per window."
    )
    if not args.apply:
        print("Plan only. No hooks ran. Pass --apply to execute trusted hooks.")
        return 0
    return _apply(plan)
