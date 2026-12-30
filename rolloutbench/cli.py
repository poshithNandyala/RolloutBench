"""Command-line entry point. A suite is trusted, local Python code."""

from __future__ import annotations

import argparse
import difflib
import runpy
import sys
from importlib.resources import files
from pathlib import Path
from typing import Any

from . import __version__, demo, release_cli
from .model import Agent, Case, SuiteError
from .report import Report, passed, reasons
from .runner import compare
from .terminal import Parser, start


def _extensions() -> tuple[Any, ...]:
    from . import canary, distributed, judge, load, onboarding, traces, workspace

    return onboarding, distributed, traces, judge, load, canary, workspace


def _parser() -> argparse.ArgumentParser:
    parser = Parser(
        prog="rolloutbench",
        description="Compare AI releases and test agent recovery before shipping.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(
        dest="command", required=True, parser_class=argparse.ArgumentParser, metavar="COMMAND"
    )
    quick = commands.add_parser(
        "start",
        help="Run the offline release walkthrough",
        description="Compare a broken update and its repair on 12 synthetic cases. No account or project required.",
    )
    quick.add_argument(
        "--out",
        type=Path,
        default=Path(".runs/start"),
        help="Save each walkthrough in a fresh subdirectory",
    )
    quick.add_argument(
        "--open",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Open the local dashboard (default in interactive terminals)",
    )
    release_cli.register(commands)
    for module in _extensions():
        module.register(commands)
    init = commands.add_parser(
        "init", help="Create a small editable suite without overwriting a file"
    )
    init.add_argument("path", type=Path, nargs="?", default=Path("suite.py"))
    for name, help_text in [
        ("demo", "Run a synthetic shipping incident with a known regression"),
        ("check", "Execute a trusted Python suite using only disposable tools"),
    ]:
        cmd = commands.add_parser(name, help=help_text, description=help_text)
        if name == "check":
            cmd.add_argument("path", type=Path)
            cmd.add_argument(
                "--include-values",
                action="store_true",
                help="Write arguments, state, and responses to JSON and HTML",
            )
        else:
            cmd.add_argument(
                "--fixed", action="store_true", help="Compare the broken retry to its fix"
            )
        cmd.add_argument("--out", type=Path, help="Directory for HTML, JSON, Markdown and JUnit")
        cmd.add_argument(
            "--only", metavar="ID", help="One case or exact row ID (quote IDs containing #)"
        )
        cmd.add_argument("--repeat", type=int, default=1, help="Independent runs of every row")
        cmd.add_argument(
            "--max-calls", type=int, default=64, help="Tool calls allowed per agent run"
        )
    return parser


def _run(path: Path) -> dict[str, Any]:
    if path.suffix != ".py" or not path.is_file():
        raise SuiteError("Expected an existing trusted Python suite (.py)")
    original_path = sys.path[:]
    try:
        sys.path[:0] = [str(path.resolve().parent), str(Path.cwd())]
        return runpy.run_path(str(path.resolve()))
    except Exception as exc:
        raise SuiteError(f"Cannot load suite ({type(exc).__name__}): {exc}") from exc
    finally:
        sys.path[:] = original_path


def _show(report: Report, path: Path) -> None:
    s = report.summary
    print(
        "PASS" if report.ok else "FAIL",
        f" {s['passed']}/{s['total']} trial pairs passed"
        if report.rows[0]["baseline"]
        else f" {s['passed']}/{s['total']} trials passed",
    )
    print(
        f"{s['regressions']} regressions | {s['fixed']} fixes | {s['uncovered']} uncovered | "
        f"{s['faults_fired']}/{s['faults_planned']} timeouts observed"
    )
    if report.repeat > 1:
        print(f"{s['always_passed']}/{s['scenarios']} scenarios passed every trial")
    if report.filtered:
        print(f"Filtered run only: {report.filtered}")
    for row in report.rows:
        if not passed(row):
            print(f"  {row['change']:11} {row['id']} [{row['trial']}]  {', '.join(reasons(row))}")
    print(f"Report: {path}")


def main(argv: list[str] | None = None) -> int:
    args_in = list(sys.argv[1:] if argv is None else argv)
    parser = _parser()
    if not args_in:
        if not sys.stdin.isatty():
            parser.print_help()
            return 0
        args_in = ["create"]
    if not args_in[0].startswith("-"):
        names = release_cli.COMMANDS.union(
            {"demo", "init", "check", "start"}, *(m.COMMANDS for m in _extensions())
        )
        if args_in[0] not in names:
            matches = difflib.get_close_matches(args_in[0], names, n=1, cutoff=0.65)
            hint = (
                f"Did you mean 'rolloutbench {matches[0]}'?"
                if matches
                else "See 'rolloutbench --help'."
            )
            print("Unknown command. " + hint, file=sys.stderr)
            return 2
    args = parser.parse_args(args_in)
    try:
        if args.command == "start":
            return start(args)
        for module in _extensions():
            if args.command in module.COMMANDS:
                return int(module.main(args))
        if args.command in release_cli.COMMANDS:
            return release_cli.dispatch(args)
        if args.command == "init":
            if args.path.suffix != ".py":
                raise SuiteError("Use a .py file for the suite")
            content = files("rolloutbench").joinpath("quickstart.py").read_text(encoding="utf-8")
            with args.path.open("x", encoding="utf-8") as file:
                file.write(content)
            print(f'Created {args.path}. Try rolloutbench check "{args.path}" --include-values')
            return 0

        is_demo = args.command == "demo"
        cases: list[Case] | None
        new: Agent | None
        base: Agent | None
        if is_demo:
            base, new = (
                (demo.candidate, demo.fixed) if args.fixed else (demo.baseline, demo.candidate)
            )
            cases = demo.CASES
            command = "rolloutbench demo" + (" --fixed" if args.fixed else "")
            suffix = "fixed" if args.fixed else "demo"
        else:
            namespace = _run(args.path)
            cases = namespace.get("CASES")
            new = namespace.get("candidate")
            base = namespace.get("baseline")
            if cases is None or new is None:
                raise SuiteError("Define CASES and candidate(request, tools) in the suite")
            command = f'rolloutbench check "{args.path}"'
            if args.include_values:
                command += " --include-values"
            suffix = "check"
        if args.max_calls != 64:
            command += f" --max-calls {args.max_calls}"
        directory = args.out or Path(".runs") / (suffix + ("-focus" if args.only else ""))
        report = compare(
            cases,
            baseline=base,
            candidate=new,
            only=args.only,
            repeat=args.repeat,
            max_calls=args.max_calls,
        )
        output = report.write(
            directory, include_values=is_demo or args.include_values, command=command
        )
        _show(report, output)
        if is_demo and not args.fixed and not args.only:
            print("The demo intentionally fails. Run rolloutbench demo --fixed to test the repair.")
        return 0 if report.ok else 1
    except SystemExit:
        print("rolloutbench: suite exited before completing", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("RolloutBench stopped.", file=sys.stderr)
        return 130
    except (SuiteError, OSError, TypeError, ValueError, OverflowError) as exc:
        print(f"rolloutbench: {exc}", file=sys.stderr)
        return 2
