"""Commands for the release evaluation workflow."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from importlib.resources import files
from pathlib import Path

from .approval import check_lock, create_lock
from .journal import dashboard, history, resolve
from .judge import usage
from .metrics import RATES
from .model import State, SuiteError
from .release import ReleaseReport, compare_saved, execute, gate_label, prepare
from .terminal import Progress, accent, invocation, open_local, quote

COMMANDS = {"lock", "new", "run", "history", "dashboard", "diff"}


def register(commands: argparse._SubParsersAction) -> None:
    new = commands.add_parser("new", help="Create a release project with a 12-case starter dataset")
    new.add_argument("path", type=Path, nargs="?", default=Path("evaluation"))
    lock = commands.add_parser(
        "lock", help="Save reviewed dataset, baseline, repeat count and release policy"
    )
    lock.add_argument("path", type=Path, nargs="?", default=Path("bench.toml"))
    lock.add_argument("--out", type=Path, help="New lock file, defaults to PROJECT.lock.json")
    run = commands.add_parser(
        "run", help="Evaluate a trusted TOML project and enforce its release gates"
    )
    run.add_argument(
        "path",
        metavar="PROJECT",
        type=Path,
        nargs="?",
        default=Path("bench.toml"),
        help="Project directory or TOML file (default bench.toml)",
    )
    run.add_argument(
        "--lock",
        type=Path,
        help="Reject a partial or changed evaluation before calling either target",
    )
    run.add_argument("--only", metavar="ID", help="Only this dataset row")
    run.add_argument("--tag", help="Only cases carrying this tag")
    run.add_argument("--repeat", type=int, help="Trials per case")
    run.add_argument("--jobs", type=int, help="Concurrent case pairs (default 1)")
    run.add_argument(
        "--baseline-run",
        metavar="ID_OR_PATH",
        help="Use a saved candidate instead of calling the baseline",
    )
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="Load trusted files and check configuration without sending cases",
    )
    diff = commands.add_parser("diff", help="Recompare two saved candidate runs without inference")
    diff.add_argument("previous", help="Run ID or path to results.json")
    diff.add_argument("current", help="Run ID or path to results.json")
    listing = commands.add_parser("history", help="List recent release evaluations")
    view = commands.add_parser(
        "dashboard", help="Build a self-contained HTML dashboard with recent runs"
    )
    for cmd in (run, diff, listing, view):
        cmd.add_argument(
            "--out",
            type=Path,
            default=Path(".runs/releases"),
            help="Run history root (default .runs/releases)",
        )
    for cmd in (listing, view):
        cmd.add_argument("--limit", type=int, default=30)
        cmd.add_argument("--project", help="Show a single project")
    for cmd in (run, diff, view):
        cmd.add_argument("--open", action="store_true", help="Open the dashboard in a browser")
    for cmd in (run, diff):
        cmd.add_argument(
            "--json",
            action="store_true",
            help="Write one JSON report to stdout, redacted by default",
        )
        cmd.add_argument(
            "--no-html",
            action="store_true",
            help="Write JSON, Markdown and JUnit only. Skip the combined dashboard in CI.",
        )
        cmd.add_argument(
            "--include-values",
            action="store_true",
            help="Include potentially sensitive inputs, expected values and responses in saved reports",
        )


def copy_starter(path: Path) -> None:
    if path.exists():
        raise SuiteError(f"Choose a new directory. {path} already exists.")
    source = files("rolloutbench.assets").joinpath("starter")
    path.mkdir(parents=True)
    for item in source.iterdir():
        if item.is_file() and item.name.endswith((".toml", ".md", ".jsonl")):
            (path / item.name).write_bytes(item.read_bytes())


def _demo(path: Path) -> None:
    copy_starter(path)
    print(f"Created {path} with 12 synthetic support cases. No API key is required.")
    print(f"1. {invocation()} run {quote(path)} --include-values --open  (expected block)")
    print(
        f"2. {invocation()} run {quote(path / 'fixed.toml')} --include-values --open  (expected pass)"
    )


def _project(path: Path) -> Path:
    file = path / "bench.toml" if path.is_dir() else path
    if not file.is_file():
        raise SuiteError(
            f"Could not find {file}. Pass a project directory or TOML file.\n  Try {invocation()} start for an offline example or {invocation()} create for a new project."
        )
    return file


def _count(n: int, singular: str, plural: str | None = None) -> str:
    return f"{n} {singular if n == 1 else plural or singular + 's'}"


def _show(data: State) -> None:
    s = data["summary"]
    b, c = s["baseline"], s["candidate"]
    verdict = accent("PASS", 32) if s["ok"] else accent("BLOCK", 31)
    print(
        f"{verdict}  {data['project']}   {b['passed']}/{s['total']} -> {c['passed']}/{s['total']} passed"
    )
    print(f"  {data['baseline']['name']} vs {data['candidate']['name']}   |   {data['id']}")
    print(
        f"  {_count(s['regressions'], 'regression')}   {_count(s['fixes'], 'fix', 'fixes')}   {_count(s['errors'], 'error')}"
    )
    if data["scope"]:
        print(f"  Filtered only: {data['scope']}")


def _display(key: str, value: float | None) -> str:
    if value is None:
        return "missing"
    if key in RATES or key == "score":
        return f"{value:.2%}".replace(".00%", "%")
    if key.endswith("_pct"):
        return f"{value:.2f}%"
    if key.endswith("_ms"):
        return f"{value:,.2f}".rstrip("0").rstrip(".") + " ms"
    if key.endswith("_usd"):
        return f"${value:.6g}"
    return f"{value:,}"


def _print_summary(report: ReleaseReport) -> None:
    _show(report.data)
    s = report.summary
    print()
    for field, label in [
        ("score", "Quality"),
        ("p95_ms", "p95 latency"),
        ("cost_usd", "Total cost"),
        ("tokens", "Tokens"),
    ]:
        old, new = [s[side][field] for side in ("baseline", "candidate")]
        if old is None and new is None:
            continue
        change = ""
        if old is not None and new is not None and old != new:
            if field == "score":
                change = f"{100 * (new - old):+.2f} pp"
            elif old:
                change = f"{100 * (new - old) / old:+.1f}%"
        print(
            f"  {label:<13} {_display(field, old):>13}  ->  {_display(field, new):>13}  {change}".rstrip()
        )
    meter = usage(report.data["rows"])
    if meter["calls"]:
        print(
            f"\n  AI judge   {_count(meter['calls'], 'valid vote')}   |   {_count(meter['disagreements'], 'split score')}"
        )
        print(
            f"  Judge use  {_display('tokens', meter['tokens'])} tokens, {_display('cost_usd', meter['cost_usd'])} cost (separate)"
        )
    failed = [g for g in s["gates"] if not g["passed"]]
    if failed:
        print("\n" + accent("  Release checks", 33))
        for gate in failed:
            op = ">=" if gate["name"].startswith("min_") else "<="
            print(
                f"  {gate_label(gate)}   {_display(gate['name'], gate['actual'])}   (required {op} {_display(gate['name'], gate['limit'])})"
            )
    problems = [
        r for r in report.data["rows"] if r["change"] in ("regression", "error", "persistent")
    ]
    if problems:
        print("\n" + accent("  Cases to inspect"))
        for row in problems[:8]:
            side = row["candidate"]
            reasons = (
                side["error"]
                or row["baseline"]["error"]
                or ", ".join(check["name"] for check in side["checks"] if not check["passed"])
            )
            trial = f"  trial {row['trial']}" if report.data["repeat"] > 1 else ""
            print(f"  {row['change']:<11}  {row['id']}{trial}   {reasons}")
        if len(problems) > 8:
            print(f"  {len(problems) - 8} more in the report")
        if not s["ok"] and not report.data.get("candidate_run"):
            print(
                "  Use --only " + quote(problems[0]["id"]) + " on an unlocked run to investigate."
            )
    elif failed:
        print("  Check the measured limits and missing data in the report.")
    print()


def _evaluate(args: argparse.Namespace) -> ReleaseReport | State:
    if args.command == "diff":
        return compare_saved(resolve(args.out, args.previous), resolve(args.out, args.current))
    path = _project(args.path)
    saved = resolve(args.out, args.baseline_run) if args.baseline_run else None
    plan = prepare(
        path, only=args.only, tag=args.tag, repeat=args.repeat, jobs=args.jobs, baseline_run=saved
    )
    if args.lock:
        check_lock(plan, args.lock)
    total = len(plan.cases) * plan.repeat
    details = {
        "project": plan.project,
        "dataset_hash": plan.dataset_hash,
        "cases": len(plan.cases),
        "repeat": plan.repeat,
        "pairs": total,
        "jobs": plan.jobs,
        "scope": plan.scope,
        "baseline": plan.baseline.info["type"] if plan.baseline else "saved",
        "candidate": plan.candidate.info["type"],
        "judge": plan.judge_label or None,
        "judge_calls": plan.judge_calls,
        "lock_verified": bool(args.lock),
    }
    if not args.json:
        if args.lock:
            print("Release lock verified.")
        print(
            f"{plan.project}  /  {total} trial pairs  /  {details['baseline']} vs {details['candidate']}  /  {plan.jobs} concurrent",
            flush=True,
        )
        if plan.judge_calls:
            print(
                f"  AI grading enabled | {plan.judge_label} | up to {plan.judge_calls} separate judge requests",
                flush=True,
            )
    if args.dry_run:
        return details
    if not args.json and sys.stderr.isatty() and os.getenv("TERM") != "dumb":
        progress = Progress(total)
        try:
            return execute(plan, on_pair=progress.tick)
        finally:
            progress.finish()
    return execute(plan)


def main(args: argparse.Namespace) -> int:
    if args.command == "lock":
        path = _project(args.path)
        file = args.out or path.with_suffix(".lock.json")
        create_lock(prepare(path), file)
        print(f"Created {file}. Review and keep this lock with your CI policy.")
        return 0
    if args.command == "new":
        _demo(args.path)
        return 0
    if args.command == "history":
        runs = history(args.out, args.limit, args.project)
        for data in runs:
            _show(data)
        if not runs:
            print(f"No matching runs under {args.out}. Run {invocation()} run in a project first.")
        return 0
    status = 0
    if args.open and getattr(args, "no_html", False):
        raise SuiteError("Use either --open or --no-html")
    if args.command == "dashboard":
        html = dashboard(args.out, limit=args.limit, project=args.project)
    else:
        if args.json:
            if args.open:
                raise SuiteError("Use either --json or --open")
            # Imported adapters may print messages. Reserve stdout for a single JSON value.
            with open(os.devnull, "w", encoding="utf-8") as sink, contextlib.redirect_stdout(sink):
                report = _evaluate(args)
        else:
            report = _evaluate(args)
        if isinstance(report, dict):
            if args.json:
                print(json.dumps({"dry_run": True, **report}, allow_nan=False))
            else:
                print(f"Validated. Dataset {report['dataset_hash'][:12]}. No target calls.")
            return 0
        path = report.write(args.out, include_values=args.include_values, html=not args.no_html)
        status = 0 if report.ok else 1
        if args.json:
            # Read back the exact saved record, including its redaction policy.
            with path.with_name("results.json").open(encoding="utf-8") as stream:
                for block in iter(lambda: stream.read(65536), ""):
                    sys.stdout.write(block)
            return status
        _print_summary(report)
        print(f"Report: {path}")
        if args.no_html:
            return status
        html = dashboard(args.out)
    print(f"Dashboard: {html}")
    if args.open:
        open_local(html)
    return status


def dispatch(args: argparse.Namespace) -> int:
    try:
        return main(args)
    except (OSError, SuiteError, ValueError, OverflowError) as exc:
        print(f"rolloutbench: {exc}", file=sys.stderr)
        return 2
