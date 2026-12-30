"""Turn local observations into reviewed release regression cases."""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import BinaryIO

from ._trace_capture import MAX_FILE, MAX_LINE, Record, capture, encode, scrub
from ._trace_input import MEASUREMENTS, measurements, observations, records
from .dataset import _rules
from .model import SuiteError

__all__ = ["capture", "import_traces", "build_project"]
COMMANDS = {"traces"}
_MAX_CASES = 5_000
_REVIEW_FIELDS = {"id", "input", "observed", "decision", "expected", "checks", "tags"}
_CONFIG = """# Initial smoke check. Replace the candidate with a real adapter before comparing releases.
project = "Reviewed traces"
dataset = "cases.jsonl"

[baseline]
type = "replay"
name = "Historical observations"
path = "baseline.jsonl"

[candidate]
type = "replay"
name = "Same observations (self-check)"
path = "candidate.jsonl"

[gates]
max_regressions = 0
min_pass_rate = 1.0
"""
_REVIEW = """# Review captured examples

Open review.jsonl locally and remove any remaining personal or confidential data.
For each record choose "skip" or "approve" in the decision field. For each
approved record, add an independent expected value or one or more built-in checks.
Keep observed as the historical output, even if it was wrong.

For example, a reviewed record can look like this.

    {"id":"trace-000001","input":"Missing invoice","observed":"sales","decision":"approve","expected":"billing"}

Run 'rolloutbench traces build .' here when every row is reviewed. The starter
compares the historical output against itself to test the rubric. Replace the
candidate in project/bench.toml before using the result to assess a new release.
"""


@contextmanager
def _staging(target: Path) -> Iterator[Path]:
    if target.exists() or target.is_symlink():
        raise SuiteError("Choose an output directory that does not already exist")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staging = Path(temp) / "private"
        staging.mkdir(mode=0o700)
        yield staging
        if target.exists() or target.is_symlink():
            raise SuiteError("Destination already exists")
        staging.rename(target)


def _private(path: Path) -> BinaryIO:
    return open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))


def import_traces(source: Path | str, out: Path | str, *, limit: int = 1_000) -> Record:
    """Write a fresh review queue. Discard source identifiers, labels and arbitrary metadata."""
    if type(limit) is not int or not 1 <= limit <= _MAX_CASES:
        raise SuiteError(f"Choose a limit between 1 and {_MAX_CASES}")
    saved = skipped = 0
    limited = False
    with _staging(Path(out)) as staging:
        with _private(staging / "review.jsonl") as queue:
            for item in observations(Path(source)):
                if saved >= limit:
                    limited = True
                    break
                if item is None:
                    skipped += 1
                    continue
                try:
                    item["input"] = scrub(item["input"])
                    item["observed"] = scrub(item["observed"])
                except ValueError:
                    skipped += 1
                    continue
                row = {"id": f"trace-{saved + 1:06d}", "decision": "pending", **item}
                raw = encode(row)
                if len(raw) > MAX_LINE:
                    skipped += 1
                    continue
                if queue.tell() + len(raw) > MAX_FILE:
                    raise SuiteError("Review file exceeds 32 MiB. Reduce --limit")
                queue.write(raw)
                saved += 1
        if not saved:
            raise SuiteError(
                f"No usable input/output pairs ({skipped} skipped). "
                "Metadata-only traces cannot be replayed. Check the capture settings and format."
            )
        with _private(staging / "README.md") as guide:
            guide.write(_REVIEW.encode())
    return {"saved": saved, "skipped": skipped, "limited": limited}


def _reviewed(row: Record, index: int) -> tuple[Record, Record] | None:
    if row.get("decision") == "skip":
        return None
    label = f"Review row {index}"
    if row.get("decision") != "approve":
        raise SuiteError(f"{label}: set decision to approve or skip")
    if not {"id", "input", "observed"} <= row.keys() or row.keys() - _REVIEW_FIELDS - MEASUREMENTS:
        raise SuiteError(f"{label}: invalid fields")
    if not isinstance(row["id"], str) or not re.fullmatch(r"trace-[0-9]{6}", row["id"]):
        raise SuiteError(f"{label}: keep the generated trace ID")
    if "expected" not in row and not row.get("checks"):
        raise SuiteError(f"{label}: supply an independent expected value or checks")
    case: Record = {k: row[k] for k in ("id", "input", "tags", "checks", "expected") if k in row}
    try:
        # Review must not opt a project into executable graders or remote model calls.
        rules = _rules(case)
        if any(rule["type"] in {"python", "judge"} or "value" not in rule for rule in rules):
            raise SuiteError("Use built-in checks in trace review")
        values = [row["input"], row["observed"], row.get("expected"), row.get("tags")]
        for rule in rules:
            values.extend([rule["name"], rule["value"], rule.get("path")])
        if any(scrub(value) != value for value in values):
            raise SuiteError("Remove sensitive fields before approval")
        replay = {"id": row["id"], "output": row["observed"], **measurements(row)}
    except (ValueError, OverflowError, RecursionError):
        raise SuiteError(
            f"{label}: check the rubric, measurements and privacy of edited fields. "
            "Use only built-in check types."
        ) from None
    return case, replay


def build_project(directory: Path | str, out: Path | str | None = None) -> int:
    """Materialize approved data only. A pending decision blocks the entire export."""
    source = Path(directory)
    target = Path(out) if out is not None else source / "project"
    seen: set[str] = set()
    with _staging(target) as staging:
        with ExitStack() as stack:
            cases, baseline, candidate = [
                stack.enter_context(_private(staging / f"{name}.jsonl"))
                for name in ("cases", "baseline", "candidate")
            ]
            for index, row in enumerate(records(source / "review.jsonl"), 1):
                if index > _MAX_CASES or len(encode(row)) > MAX_LINE:
                    raise SuiteError("Review exceeds the row or size limit")
                pair = _reviewed(row, index)
                if pair is None:
                    continue
                case, replay = pair
                if case["id"] in seen:
                    raise SuiteError(f"Review row {index}: duplicate trace ID")
                seen.add(case["id"])
                cases.write(encode(case))
                baseline.write(encode(replay))
                candidate.write(encode(replay))
        if not seen:
            raise SuiteError("No approved rows to export")
        with _private(staging / "bench.toml") as config:
            config.write(_CONFIG.encode())
    return len(seen)


def register(commands: argparse._SubParsersAction) -> None:
    traces = commands.add_parser("traces", help="Import local traces for review and replay")
    actions = traces.add_subparsers(dest="trace_action", required=True)
    load = actions.add_parser(
        "import", help="Extract sanitized input/output pairs from JSONL or OTLP JSON"
    )
    load.add_argument("source", type=Path)
    load.add_argument("--out", type=Path, required=True, help="New private review directory")
    load.add_argument("--limit", type=int, default=1000, help="First usable pairs to keep (1-5000)")
    build = actions.add_parser("build", help="Export reviewed rows as a new replay project")
    build.add_argument("directory", type=Path, help="Folder containing review.jsonl")
    build.add_argument("--out", type=Path, help="New project directory (default DIRECTORY/project)")


def main(args: argparse.Namespace) -> int:
    try:
        if args.trace_action == "import":
            stats = import_traces(args.source, args.out, limit=args.limit)
            print(f"{stats['saved']} for review, {stats['skipped']} skipped.")
            if stats["limited"]:
                print("Selection limit reached. Additional records were not reviewed.")
            print(f"Review {args.out / 'review.jsonl'} locally. Redaction is best effort.")
            print(f'After review: rolloutbench traces build "{args.out}"')
        else:
            out = args.out or args.directory / "project"
            count = build_project(args.directory, out)
            print(f"Exported {count} approved cases. Both targets replay the same answers.")
            print("Replace the candidate before evaluating a release.")
            print(f'Check the rubric: rolloutbench run "{out / "bench.toml"}"')
        return 0
    except (SuiteError, OSError, ValueError) as exc:
        message = str(exc) if isinstance(exc, SuiteError) else "Check local paths and permissions"
        print(f"rolloutbench traces: {message}", file=sys.stderr)
        return 2
