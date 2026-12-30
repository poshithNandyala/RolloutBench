"""Commands for the release evaluation workflow."""

from __future__ import annotations

import argparse
import sys
import webbrowser
from importlib.resources import files
from pathlib import Path

from .approval import check_lock, create_lock
from .journal import dashboard, history, resolve
from .judge import usage
from .model import State, SuiteError
from .release import ReleaseReport, compare_saved, execute, gate_label, prepare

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
    run.add_argument("path", type=Path, nargs="?", default=Path("bench.toml"))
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
            "--no-html",
            action="store_true",
            help="Write JSON, Markdown and JUnit only. Skip the combined dashboard in CI.",
        )
        cmd.add_argument(
            "--include-values",
            action="store_true",
            help="Include potentially sensitive inputs, expected values and responses in saved reports",
        )


def _demo(path: Path) -> None:
    if path.exists():
        raise SuiteError(f"Choose a new directory. {path} already exists.")
    source = files("rolloutbench.assets").joinpath("starter")
    path.mkdir(parents=True)
    for item in source.iterdir():
        if item.is_file() and item.name.endswith((".toml", ".md", ".jsonl")):
            (path / item.name).write_bytes(item.read_bytes())
    print(f"Created {path} with 12 synthetic support cases. No API key is required.")
    print(f'1. rolloutbench run "{path / "bench.toml"}" --include-values --open  (expected block)')
    print(f'2. rolloutbench run "{path / "fixed.toml"}" --include-values --open  (expected pass)')


def _show(data: State) -> None:
    s = data["summary"]
    b, c = s["baseline"], s["candidate"]
    print(f"{'PASS' if s['ok'] else 'BLOCK'}  {data['project']}  {data['id']}")
    print(
        f"  {data['baseline']['name']} vs {data['candidate']['name']}  |  "
        f"{b['passed']}/{s['total']} -> {c['passed']}/{s['total']} passed"
    )
    print(f"  {s['regressions']} regressions | {s['fixes']} fixes | {s['errors']} errors")
    if data["scope"]:
        print(f"  Filtered only: {data['scope']}")


def _print_summary(report: ReleaseReport) -> None:
    _show(report.data)
    meter = usage(report.data["rows"])
    if meter["calls"]:
        print(
            f"  Judge evidence: {meter['calls']} valid votes | {meter['disagreements']} split scores | tokens {meter['tokens'] if meter['tokens'] is not None else 'unknown'} | USD {meter['cost_usd'] if meter['cost_usd'] is not None else 'unknown'} (separate from target costs)"
        )
    for field, label in (
        ("score", "Quality"),
        ("p95_ms", "p95 ms"),
        ("cost_usd", "Total USD"),
        ("tokens", "Tokens"),
    ):
        values = [report.summary[side][field] for side in ("baseline", "candidate")]
        pair = " -> ".join("unknown" if v is None else f"{v:.7g}" for v in values)
        print(f"  {label}: {pair}")
    for gate in report.summary["gates"]:
        if not gate["passed"]:
            seen = gate["actual"] if gate["actual"] is not None else "missing data"
            print(f"  BLOCK {gate_label(gate)}: {seen} (limit {gate['limit']})")
    for row in [
        r for r in report.data["rows"] if r["change"] in ("regression", "error", "persistent")
    ][:10]:
        side = row["candidate"]
        reasons = (
            side["error"]
            or row["baseline"]["error"]
            or ", ".join(check["name"] for check in side["checks"] if not check["passed"])
        )
        print(f"  {row['change']} {row['id']} [{row['trial']}] {reasons}")


def main(args: argparse.Namespace) -> int:
    if args.command == "lock":
        file = args.out or args.path.with_suffix(".lock.json")
        create_lock(prepare(args.path), file)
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
            print(f"No matching runs under {args.out}")
        return 0
    status = 0
    if args.open and getattr(args, "no_html", False):
        raise SuiteError("Use either --open or --no-html")
    if args.command == "dashboard":
        html = dashboard(args.out, limit=args.limit, project=args.project)
    else:
        if args.command == "diff":
            report = compare_saved(
                resolve(args.out, args.previous), resolve(args.out, args.current)
            )
        else:
            saved = resolve(args.out, args.baseline_run) if args.baseline_run else None
            plan = prepare(
                args.path,
                only=args.only,
                tag=args.tag,
                repeat=args.repeat,
                jobs=args.jobs,
                baseline_run=saved,
            )
            if args.lock:
                check_lock(plan, args.lock)
                print("Release lock verified.")
            print(
                f"{plan.project} | {len(plan.cases)} cases x {plan.repeat} | "
                f"{plan.baseline.info['type'] if plan.baseline else 'saved'} vs "
                f"{plan.candidate.info['type']} | concurrency {plan.jobs}",
                flush=True,
            )
            if plan.judge_calls:
                print(
                    f"  AI grading enabled | {plan.judge_label} | up to {plan.judge_calls} separate judge requests",
                    flush=True,
                )
            if args.dry_run:
                print(f"Validated. Dataset {plan.dataset_hash[:12]}. No target calls.")
                return 0
            report = execute(plan)
        path = report.write(args.out, include_values=args.include_values, html=not args.no_html)
        _print_summary(report)
        print(f"Report: {path}")
        status = 0 if report.ok else 1
        if args.no_html:
            return status
        html = dashboard(args.out)
    print(f"Dashboard: {html}")
    if args.open:
        webbrowser.open(html.resolve().as_uri())
    return status


def dispatch(args: argparse.Namespace) -> int:
    try:
        return main(args)
    except (OSError, SuiteError, ValueError, OverflowError) as exc:
        print(f"rolloutbench: {exc}", file=sys.stderr)
        return 2
