"""Run paired trials on independent workers. Only a complete merge gets a CI verdict."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path

from . import __version__
from .approval import check_lock
from .artifacts import _save
from .dataset import _parse, _rules
from .judge import Judge
from .metrics import classify
from .model import State, SuiteError, canonical
from .release import FIELDS, Plan, ReleaseReport, _report, _run_pair, _validate_result, prepare

COMMANDS = {"shard", "merge"}
_CHECK = {"name", "weight", "score", "passed"}
_SIDE = FIELDS | {"passed", "score", "error", "checks"}


@dataclass
class _Batch:
    plan: Plan
    directory: Path
    total: int
    identity: State
    secret: bytes | None = field(repr=False)

    def filename(self, index: int) -> Path:
        return self.directory / f"part-{index:05d}.json"

    def positions(self, index: int) -> range:
        return range(index, len(self.plan.cases) * self.plan.repeat, self.total)

    def case_at(self, position: int) -> tuple[State, int]:
        case, offset = divmod(position, self.plan.repeat)
        return self.plan.cases[case], offset + 1

    def checksum(self, payload: State) -> str:
        data = canonical(payload).encode()
        if self.secret is None:
            return "sha256:" + hashlib.sha256(data).hexdigest()
        return "hmac-sha256:" + hmac.digest(self.secret, data, "sha256").hex()


def _batch(
    path: str | Path,
    run_id: str,
    total: int,
    directory: str | Path | None,
    repeat: int | None,
    jobs: int | None,
    lock: str | Path | None,
    key_env: str | None,
) -> _Batch:
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", run_id):
        raise SuiteError("Use a unique run ID of 1–96 letters, digits, dots, dashes or underscores")
    secret = None
    if key_env is not None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env):
            raise SuiteError("Expected an environment variable name for --key-env")
        secret = os.environ.get(key_env, "").encode()
        if len(secret) < 32:
            raise SuiteError("Worker key missing or shorter than 32 bytes")
    plan = prepare(path, repeat=repeat, jobs=jobs)
    if lock is not None:
        check_lock(plan, Path(lock))
    if type(total) is not int or not 1 <= total <= len(plan.cases) * plan.repeat:
        raise SuiteError("Shard count must be positive and cannot exceed the number of trial pairs")
    assert plan.baseline is not None
    identity = {
        "schema": "rolloutbench/shard-v1",
        "version": __version__,
        "run_id": run_id,
        "total": total,
        "locked": lock is not None,
        "project": plan.project,
        "dataset_hash": plan.dataset_hash,
        "case_count": len(plan.cases),
        "repeat": plan.repeat,
        "thresholds": plan.thresholds,
        "baseline": plan.baseline.info,
        "candidate": plan.candidate.info,
    }
    folder = Path(directory) if directory is not None else Path(".runs/shards") / run_id
    return _Batch(plan, folder, total, identity, secret)


def _validate_side(side: State, rules: list[State], judge: Judge | None) -> None:
    """Bind a trial to the local rubric, even if an artifact's checksum was recomputed."""
    if side.keys() != _SIDE or type(side["score"]) not in (float, int):
        raise ValueError
    _validate_result(side)
    if side["error"] is not None:
        return
    for check, rule in zip(side["checks"], rules, strict=True):
        allowed = _CHECK
        if rule["type"] == "judge":
            if "judge" in check:
                meta = check["judge"]
                if (
                    not judge
                    or meta["model"] != judge.model
                    or meta["type"] != judge.provider
                    or meta["revision"] != judge.digest[:12]
                    or len(meta["scores"]) != judge.samples
                ):
                    raise ValueError
                allowed = _CHECK | {"judge"}
            elif not rule.get("path") or check["score"] != 0:
                raise ValueError
        if check.keys() != allowed or check["name"] != rule["name"]:
            raise ValueError
        if check["weight"] != rule.get("weight", 1.0):
            raise ValueError
        score = check["score"]
        if rule["type"] not in ("python", "judge", "token_f1") and score not in (0, 1):
            raise ValueError
        if check["passed"] != (score >= rule.get("threshold", 1.0)):
            raise ValueError


def _read_part(batch: _Batch, index: int) -> State:
    try:
        file = batch.filename(index)
        if not file.is_file() or file.is_symlink():
            raise ValueError
        data = _parse(file.read_text(encoding="utf-8"))
        tag = data.pop("checksum")
        if not isinstance(tag, str) or not hmac.compare_digest(batch.checksum(data), tag):
            raise ValueError
        if data.keys() != {"identity", "index", "jobs", "rows"}:
            raise ValueError
        if type(data["index"]) is not int or data["index"] != index:
            raise ValueError
        if type(data["jobs"]) is not int or not 1 <= data["jobs"] <= 64:
            raise ValueError
        if canonical(data["identity"]) != canonical(batch.identity):
            raise ValueError
        if not isinstance(data["rows"], list):
            raise ValueError
        for position, row in zip(batch.positions(index), data["rows"], strict=True):
            case, trial = batch.case_at(position)
            if row.keys() != {"id", "trial", "baseline", "candidate"}:
                raise ValueError
            if row["id"] != case["id"] or type(row["trial"]) is not int or row["trial"] != trial:
                raise ValueError
            rules = _rules(case)
            judge = getattr(case, "judge", None)
            _validate_side(row["baseline"], rules, judge)
            _validate_side(row["candidate"], rules, judge)
        return data
    except (
        OSError,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        ArithmeticError,
        RecursionError,
    ):
        raise SuiteError(
            f"Invalid shard {index}. Check integrity key, run ID, project, policy and trial coverage."
        ) from None


def _collect(batch: _Batch, index: int) -> list[State]:
    def observe(position: int) -> State:
        case, trial = batch.case_at(position)
        raw = _run_pair(batch.plan, position, case, trial)
        row: State = {"id": case["id"], "trial": trial}
        for name in ("baseline", "candidate"):
            item = raw[name]
            row[name] = {k: item[k] for k in _SIDE}
            row[name]["checks"] = [
                {k: v for k, v in check.items() if k != "reason"} for check in item["checks"]
            ]
        return row

    assigned = iter(batch.positions(index))
    if batch.plan.jobs == 1:
        return list(map(observe, assigned))
    rows: list[State] = []
    with ThreadPoolExecutor(max_workers=batch.plan.jobs) as pool:
        while chunk := list(islice(assigned, 4 * batch.plan.jobs)):
            rows.extend(pool.map(observe, chunk))
    return rows


def run_shard(
    path: str | Path,
    *,
    run_id: str,
    index: int,
    total: int,
    out: str | Path | None = None,
    repeat: int | None = None,
    jobs: int | None = None,
    lock: str | Path | None = None,
    key_env: str | None = None,
    resume: bool = False,
) -> Path:
    """Write one redacted artifact. A valid completed shard can be reused without new calls."""
    batch = _batch(path, run_id, total, out, repeat, jobs, lock, key_env)
    if type(index) is not int or not 0 <= index < total:
        raise SuiteError("Shard index must be between zero and total minus one")
    batch.directory.mkdir(parents=True, exist_ok=True)
    file = batch.filename(index)
    # Claim the index before any paid calls. A killed worker leaves a visible reservation.
    claim = file.with_suffix(".pending")
    try:
        claim.mkdir()
    except FileExistsError:
        raise SuiteError(
            f"Shard {index} is already reserved. Check for an active worker."
        ) from None
    try:
        if file.exists() or file.is_symlink():
            if not resume:
                raise SuiteError("Shard already exists. Use a fresh directory or --resume.")
            _read_part(batch, index)
            return file
        data = {
            "identity": batch.identity,
            "index": index,
            "jobs": batch.plan.jobs,
            "rows": _collect(batch, index),
        }
        data["checksum"] = batch.checksum(data)
        _save(file, canonical(data) + "\n")
        return file
    finally:
        claim.rmdir()


def merge_shards(
    path: str | Path,
    *,
    run_id: str,
    total: int,
    parts: str | Path | None = None,
    repeat: int | None = None,
    lock: str | Path | None = None,
    key_env: str | None = None,
) -> ReleaseReport:
    """Check an exact partition, restore dataset order and compute one global release policy."""
    batch = _batch(path, run_id, total, parts, repeat, None, lock, key_env)
    if not batch.directory.is_dir() or len(list(batch.directory.glob("*.json"))) != total:
        raise SuiteError(f"Expected exactly {total} JSON files in the shard directory")
    if any(batch.directory.glob("part-*.pending")):
        raise SuiteError("A worker reservation is still present")
    plan = batch.plan
    rows: list[State] = [{}] * (len(plan.cases) * plan.repeat)
    jobs = 0
    for index in range(total):
        part = _read_part(batch, index)
        jobs += part["jobs"]
        for position, row in zip(batch.positions(index), part["rows"], strict=True):
            case, _ = batch.case_at(position)
            rows[position] = {
                **row,
                "tags": case["tags"],
                "change": classify(row["baseline"], row["candidate"]),
            }
    return _report(
        {
            "project": plan.project,
            "dataset_hash": plan.dataset_hash,
            "repeat": plan.repeat,
            "scope": "",
            "jobs": jobs,
            "baseline": batch.identity["baseline"],
            "candidate": batch.identity["candidate"],
            "baseline_run": None,
            "candidate_run": None,
            "distributed": {
                "run_id": run_id,
                "workers": total,
                "keyed": key_env is not None,
                "locked": lock is not None,
            },
        },
        rows,
        plan.thresholds,
    )


def register(commands: argparse._SubParsersAction) -> None:
    shard = commands.add_parser("shard", help="Run one partition without a release verdict")
    merge = commands.add_parser("merge", help="Verify every partition and evaluate global policy")
    for cmd in (shard, merge):
        cmd.add_argument("path", type=Path, nargs="?", default=Path("bench.toml"))
        cmd.add_argument(
            "--run-id", required=True, help="Unique evaluation ID shared by all workers"
        )
        cmd.add_argument("--total", type=int, required=True, help="Total number of partitions")
        cmd.add_argument("--repeat", type=int, help="Full-suite trial count per case")
        cmd.add_argument("--lock", type=Path, help="Verify this reviewed release lock first")
        cmd.add_argument("--key-env", help="Environment variable holding the shared integrity key")
    shard.add_argument("--index", type=int, required=True, help="Zero-based worker index")
    shard.add_argument(
        "--out", type=Path, help="Dedicated partition folder (default .runs/shards/RUN_ID)"
    )
    shard.add_argument("--jobs", type=int, help="Parallel pairs per worker")
    shard.add_argument("--resume", action="store_true", help="Reuse a verified completed partition")
    merge.add_argument("--parts", type=Path, help="Partition folder (default .runs/shards/RUN_ID)")
    merge.add_argument(
        "--out", type=Path, default=Path(".runs/releases"), help="Run history directory"
    )
    merge.add_argument("--no-html", action="store_true", help="Write only JSON, Markdown and JUnit")


def main(args: argparse.Namespace) -> int:
    options: State = {
        "run_id": args.run_id,
        "total": args.total,
        "repeat": args.repeat,
        "lock": args.lock,
        "key_env": args.key_env,
    }
    try:
        if args.command == "shard":
            path = run_shard(
                args.path,
                index=args.index,
                out=args.out,
                jobs=args.jobs,
                resume=args.resume,
                **options,
            )
            print(
                f"Shard {args.index} ready. Merge all {args.total} for a release verdict.\n{path}"
            )
            return 0
        report = merge_shards(args.path, parts=args.parts, **options)
        dest = report.write(args.out, html=not args.no_html)
        print(
            "PASS" if report.ok else "BLOCK",
            f"{report.summary['total']} trial pairs across {args.total} shards\nReport: {dest}",
        )
        return 0 if report.ok else 1
    except (OSError, ValueError, OverflowError) as exc:
        print(f"rolloutbench: {exc}", file=sys.stderr)
        return 2
