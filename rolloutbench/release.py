"""Compare arbitrary agent releases on a shared, versioned evaluation set."""

from __future__ import annotations

import hashlib
import math
import re
import time
import tomllib
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice, product
from pathlib import Path
from typing import Any

from .dataset import _parse, bind_judge, fingerprint, grade, load_cases
from .judge import Judge, JudgeError, validate_grade
from .metrics import classify, number, summarize, validate_gates
from .model import State, SuiteError, canonical, clone
from .targets import TargetError, make_target

SCHEMA = "rolloutbench/release-v1"
RUN_ID = re.compile(r"\d{8}T\d{6}Z-[a-f0-9]{10}")
Target = Callable[[str, Any], State]
FIELDS = {"latency_ms", "cost_usd", "input_tokens", "output_tokens"}


@dataclass(frozen=True)
class ReleaseReport:
    """Paired observations in memory. Serialization omits requests and outputs by default."""

    data: State

    @property
    def summary(self) -> State:
        return self.data["summary"]

    @property
    def ok(self) -> bool:
        return bool(self.summary["ok"])

    def assert_passed(self) -> None:
        failed = [gate_label(g) for g in self.summary["gates"] if not g["passed"]]
        if failed:
            raise AssertionError("Blocked release: " + ", ".join(failed))

    def _export(self, include_values: bool) -> State:
        if include_values:
            return self.data

        def redact(row: State) -> State:
            public = {k: v for k, v in row.items() if k not in ("input", "expected")}
            for side in ("baseline", "candidate"):
                public[side] = {k: v for k, v in row[side].items() if k != "output"}
                public[side]["checks"] = [
                    {k: v for k, v in c.items() if k != "reason"} for c in row[side]["checks"]
                ]
            return public

        return {**self.data, "rows": [redact(row) for row in self.data["rows"]]}

    def to_dict(self, *, include_values: bool = False) -> State:
        return clone(self._export(include_values))

    def write(
        self,
        directory: Path | str = ".runs/releases",
        *,
        include_values: bool = False,
        html: bool = True,
    ) -> Path:
        from .journal import save

        return save(Path(directory), self._export(include_values), html=html)


def gate_label(gate: State) -> str:
    name = str(gate["name"])
    return f"{gate['tag']} / {name}" if "tag" in gate else name


def _required(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise SuiteError(f"Expected nonempty text for {label}")
    return value


def _check_measurements(value: State) -> None:
    for key in FIELDS:
        if key in value and (
            not number(value[key]) or (key.endswith("tokens") and type(value[key]) is not int)
        ):
            raise SuiteError(f"Invalid measurement {key}")


def _replay(path: Path, cases: list[State]) -> Target:
    outputs = {}
    with path.open(encoding="utf-8-sig") as source:
        for i, text in enumerate(source, 1):
            if not text.strip():
                continue
            try:
                row = _parse(text)
            except (ValueError, RecursionError) as err:
                raise SuiteError(f"Invalid replay data on line {i}") from err
            if (
                not isinstance(row, dict)
                or "output" not in row
                or set(row) - FIELDS - {"output", "id"}
            ):
                raise SuiteError(f"Invalid replay record on line {i}")
            key = _required(row.pop("id", None), "replay id")
            if key in outputs:
                raise SuiteError(f"Duplicate replay id on line {i}")
            _check_measurements(row)
            outputs[key] = row
    missing = [c["id"] for c in cases if c["id"] not in outputs]
    if missing:
        raise SuiteError(f"Missing replay output for {missing[0]}")
    return lambda key, _: clone(outputs[key])


@dataclass
class _Side:
    info: State
    invoke: Target


def _target(config: Any, root: Path, cases: list[State], side: str) -> _Side:
    if not isinstance(config, dict):
        raise SuiteError(f"Expected a [{side}] target")
    kind = _required(config.get("type"), f"{side}.type")
    name = _required(config.get("name", side.title()), f"{side}.name")
    digest = hashlib.sha256(canonical(config).encode())
    for key in ("path", "prompt_file"):
        if key in config and isinstance(config[key], str) and (root / config[key]).is_file():
            digest.update((root / config[key]).read_bytes())
    if kind == "replay":
        if set(config) - {"name", "type", "path"}:
            raise SuiteError("Replay targets accept only name, type and path")
        call = _replay(root / _required(config.get("path"), "replay path"), cases)
    else:
        call = make_target(config, root)
    info = {"name": name, "type": kind, "revision": digest.hexdigest()[:12]}
    if "model" in config:
        info["model"] = config["model"]
    return _Side(info, call)


def _weighted_score(checks: list[State]) -> float:
    total = math.fsum(c["weight"] for c in checks)
    return math.fsum(c["score"] * c["weight"] for c in checks) / total


def _observe(side: _Side, case: State) -> State:
    replay = side.info["type"] == "replay"
    start = time.perf_counter_ns()
    try:
        raw = side.invoke(case["id"], clone(case["input"]))
        elapsed = (time.perf_counter_ns() - start) / 1e6
        _check_measurements(raw)
        output = clone(raw["output"])
    except Exception as exc:
        # Adapter messages and user exceptions can contain payloads and credentials.
        return {
            "passed": False,
            "score": 0.0,
            "checks": [],
            "error": str(exc) if isinstance(exc, TargetError) else type(exc).__name__,
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "latency_ms": None,
        }
    try:
        checks = grade(case, clone(output))
    except JudgeError as exc:
        return {
            "passed": False,
            "score": 0.0,
            "checks": [],
            "error": str(exc),
            "output": output,
            "latency_ms": raw.get("latency_ms") if replay else elapsed,
            "input_tokens": raw.get("input_tokens"),
            "output_tokens": raw.get("output_tokens"),
            "cost_usd": raw.get("cost_usd"),
        }
    score = _weighted_score(checks)
    return {
        "passed": all(c["passed"] for c in checks),
        "score": score,
        "checks": checks,
        "error": None,
        "output": output,
        "latency_ms": raw.get("latency_ms") if replay else elapsed,
        "input_tokens": raw.get("input_tokens"),
        "output_tokens": raw.get("output_tokens"),
        "cost_usd": raw.get("cost_usd"),
    }


@dataclass
class Plan:
    project: str
    cases: list[State]
    dataset_hash: str
    baseline: _Side | None
    candidate: _Side
    saved: State | None
    thresholds: State
    repeat: int
    jobs: int
    scope: str
    judge_calls: int = 0
    judge_label: str = ""


def _count(value: Any, field: str, ceiling: int) -> int:
    if type(value) is not int or not 1 <= value <= ceiling:
        raise SuiteError(f"{field} must be an integer between 1 and {ceiling}")
    return value


def prepare(
    path: Path | str,
    *,
    repeat: int | None = None,
    jobs: int | None = None,
    only: str | None = None,
    tag: str | None = None,
    baseline_run: State | None = None,
) -> Plan:
    """Validate a trusted project and prepare its targets without executing requests."""
    path = Path(path).resolve()
    try:
        config = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as err:
        raise SuiteError("Invalid TOML project file") from err
    extras = set(config) - {
        "project",
        "dataset",
        "baseline",
        "candidate",
        "gates",
        "repeat",
        "jobs",
        "judge",
    }
    if extras:
        raise SuiteError(f"Unknown project option {sorted(extras)[0]}")
    project_name = _required(config.get("project", path.stem), "project")
    root = path.parent
    threshold = validate_gates(config.get("gates", {}))
    repeat = _count(config.get("repeat", 1) if repeat is None else repeat, "repeat", 10000)
    jobs = _count(config.get("jobs", 1) if jobs is None else jobs, "jobs", 64)
    all_cases = load_cases(root / _required(config.get("dataset"), "dataset"))
    cases = [
        c
        for c in all_cases
        if (only is None or c["id"] == only) and (tag is None or tag in c.get("tags", []))
    ]
    if not cases:
        raise SuiteError("No cases match the selection")
    judge_calls = 0
    judge_label = ""
    count = sum(r["type"] == "judge" for case in cases for r in case["checks"])
    if count:
        judge = Judge(config.get("judge"), root)
        judge_label = f"{judge.provider} / {judge.model}"
        bind_judge(cases, judge)
        judge_calls = judge.budget(count * repeat * (2 if baseline_run is None else 1))
    elif "judge" in config and not any(
        r["type"] == "judge" for case in all_cases for r in case["checks"]
    ):
        raise SuiteError("A [judge] is configured but the dataset has no judge checks")
    dataset_hash = fingerprint(cases)
    scope = " · ".join(
        x for x in [f"case {only}" if only else "", f"tag {tag}" if tag else ""] if x
    )
    base = None
    if baseline_run is None:
        base = _target(config.get("baseline"), root, cases, "baseline")
    else:
        validate_saved(baseline_run)
        _compatible(baseline_run, project_name, dataset_hash, repeat)
        _saved_rows(baseline_run, [(c["id"], i) for c in cases for i in range(1, repeat + 1)])
    candidate = _target(config.get("candidate"), root, cases, "candidate")
    return Plan(
        project_name,
        cases,
        dataset_hash,
        base,
        candidate,
        baseline_run,
        threshold,
        repeat,
        jobs,
        scope,
        judge_calls,
        judge_label,
    )


def _validate_result(side: State) -> None:
    _check_measurements({k: side[k] for k in FIELDS if side[k] is not None})
    checks = side["checks"]
    if type(side["passed"]) is not bool or not isinstance(checks, list):
        raise ValueError
    if side["error"] is not None:
        _required(side["error"], "target error")
        if checks or side["passed"] or side["score"] != 0:
            raise ValueError
        return
    if not checks or side["passed"] != all(c["passed"] for c in checks):
        raise ValueError
    for check in checks:
        _required(check["name"], "check name")
        validate_grade(check)
        if (
            type(check["passed"]) is not bool
            or not number(check["score"])
            or check["score"] > 1
            or type(check["weight"]) not in (int, float)
            or not math.isfinite(check["weight"])
            or check["weight"] <= 0
        ):
            raise ValueError
    if not number(side["score"]) or side["score"] != _weighted_score(checks):
        raise ValueError


def validate_saved(data: State) -> None:
    """Reject incomplete or inconsistent saved evidence before using any of its values."""
    try:
        if data["schema"] != SCHEMA or not RUN_ID.fullmatch(data["id"]):
            raise ValueError
        datetime.fromisoformat(data["created"])
        _required(data["project"], "project")
        _required(data["dataset_hash"], "dataset")
        repeat = _count(data["repeat"], "repeat", 10000)
        if not isinstance(data["scope"], str) or not isinstance(data["rows"], list):
            raise ValueError
        for k in ("baseline", "candidate"):
            for name in ("name", "type", "revision"):
                _required(data[k][name], name)
        ids: set[tuple[str, int]] = set()
        for row in data["rows"]:
            key = (_required(row["id"], "case ID"), _count(row["trial"], "trial", repeat))
            if key in ids or not isinstance(row["tags"], list):
                raise ValueError
            for tag in row["tags"]:
                _required(tag, "tag")
            ids.add(key)
            for side in ("baseline", "candidate"):
                _validate_result(row[side])
            if row["change"] != classify(row["baseline"], row["candidate"]):
                raise ValueError
        if len(ids) != len({k for k, _ in ids}) * repeat:
            raise ValueError
        if summarize(data["rows"], validate_gates(data["thresholds"])) != data["summary"]:
            raise ValueError
    except (
        KeyError,
        IndexError,
        ValueError,
        TypeError,
        ArithmeticError,
        AttributeError,
        RecursionError,
    ) as exc:
        raise SuiteError("Invalid saved release report") from exc


def _compatible(data: State, project: str, digest: str, repeat: int) -> None:
    if (
        data.get("schema") != SCHEMA
        or data.get("project") != project
        or data.get("dataset_hash") != digest
        or data.get("repeat") != repeat
    ):
        raise SuiteError("Saved run must use the same project, dataset, selection and repeat count")


def _saved_rows(data: State, expected: list[tuple[str, int]]) -> dict[tuple[str, int], State]:
    rows = {(r["id"], r["trial"]): r["candidate"] for r in data["rows"]}
    if sorted(rows) != sorted(expected) or len(rows) != len(data["rows"]):
        raise SuiteError("Saved trial IDs do not match")
    if any(side["error"] is not None for side in rows.values()):
        raise SuiteError("A candidate with execution errors cannot be a baseline")
    return rows


def _report(metadata: State, rows: list[State], thresholds: State) -> ReleaseReport:
    now = datetime.now(UTC)
    return ReleaseReport(
        {
            "schema": SCHEMA,
            "id": now.strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:10],
            "created": now.isoformat(timespec="microseconds"),
            **metadata,
            "thresholds": thresholds,
            "summary": summarize(rows, thresholds),
            "rows": rows,
        }
    )


def compare_saved(previous: State, current: State) -> ReleaseReport:
    """Compare the two stored candidates without resending requests or rerunning graders."""
    validate_saved(previous)
    validate_saved(current)
    _compatible(previous, current["project"], current["dataset_hash"], current["repeat"])
    rows = clone(current["rows"])
    saved = _saved_rows(previous, [(r["id"], r["trial"]) for r in rows])
    for row in rows:
        row["baseline"] = clone(saved[(row["id"], row["trial"])])
        row["change"] = classify(row["baseline"], row["candidate"])
    metadata = {k: current[k] for k in ("project", "dataset_hash", "repeat", "scope", "candidate")}
    metadata.update(
        baseline=previous["candidate"],
        baseline_run=previous["id"],
        candidate_run=current["id"],
        jobs=0,
    )
    return _report(clone(metadata), rows, clone(current["thresholds"]))


def _run_pair(
    plan: Plan,
    index: int,
    case: State,
    trial: int,
    saved: dict[tuple[str, int], State] | None = None,
) -> State:
    key = case["id"]
    # Alternate execution order across trials to reduce first-call bias.
    if plan.baseline is None:
        assert saved is not None
        left = clone(saved[key, trial])
        right = _observe(plan.candidate, case)
    elif index % 2:
        right = _observe(plan.candidate, case)
        left = _observe(plan.baseline, case)
    else:
        left = _observe(plan.baseline, case)
        right = _observe(plan.candidate, case)
    row = {
        "id": key,
        "trial": trial,
        "tags": case.get("tags", []),
        "input": case["input"],
        "baseline": left,
        "candidate": right,
        "change": classify(left, right),
    }
    if "expected" in case:
        row["expected"] = case["expected"]
    return row


def execute(plan: Plan, *, on_pair: Callable[[], None] | None = None) -> ReleaseReport:
    pairs = product(plan.cases, range(1, plan.repeat + 1))
    saved = {}
    if plan.saved is not None:
        saved = _saved_rows(
            plan.saved, [(c["id"], i) for c in plan.cases for i in range(1, plan.repeat + 1)]
        )
        base_info = plan.saved["candidate"]
    else:
        assert plan.baseline is not None
        base_info = plan.baseline.info

    def pair(indexed: tuple[int, tuple[State, int]]) -> State:
        index, (case, trial) = indexed
        observed = _run_pair(plan, index, case, trial, saved)
        if on_pair is not None:
            on_pair()
        return observed

    if plan.jobs == 1:
        rows = list(map(pair, enumerate(pairs)))
    else:
        with ThreadPoolExecutor(max_workers=plan.jobs) as pool:
            # Avoid submitting an unbounded future for every input on older Python versions.
            pending = enumerate(pairs)
            rows = []
            while batch := list(islice(pending, 4 * plan.jobs)):
                rows.extend(pool.map(pair, batch))
    return _report(
        {
            "project": plan.project,
            "dataset_hash": plan.dataset_hash,
            "scope": plan.scope,
            "repeat": plan.repeat,
            "jobs": plan.jobs,
            "baseline": base_info,
            "candidate": plan.candidate.info,
            "baseline_run": plan.saved["id"] if plan.saved else None,
            "candidate_run": None,
        },
        rows,
        plan.thresholds,
    )


def evaluate(
    path: Path | str,
    *,
    repeat: int | None = None,
    jobs: int | None = None,
    only: str | None = None,
    tag: str | None = None,
    baseline_run: State | None = None,
    lock: Path | str | None = None,
) -> ReleaseReport:
    """Run the same cases against two targets specified by a trusted TOML project."""
    plan = prepare(path, repeat=repeat, jobs=jobs, only=only, tag=tag, baseline_run=baseline_run)
    if lock is not None:
        from .approval import check_lock

        check_lock(plan, Path(lock))
    return execute(plan)
