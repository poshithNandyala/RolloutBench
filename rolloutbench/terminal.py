"""Short, copyable command paths and output shared by the local CLI and zipapp."""

from __future__ import annotations

import argparse
import os
import shlex
import sys
import time
import webbrowser
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Any


def quote(value: str | Path) -> str:
    if os.name == "nt":
        return "'" + str(value).replace("'", "''") + "'"
    return shlex.quote(str(value))


def invocation() -> str:
    if sys.argv and Path(sys.argv[0]).suffix.lower() == ".pyz":
        return "python " + quote(Path(sys.argv[0]).resolve())
    return "rolloutbench"


def accent(text: str, color: int = 36) -> str:
    if sys.stdout.isatty() and "NO_COLOR" not in os.environ and os.getenv("TERM") != "dumb":
        return f"\033[1;{color}m{text}\033[0m"
    return text


class Parser(argparse.ArgumentParser):
    """Present tasks in usage order. Leave argument details to command --help."""

    def format_help(self) -> str:
        cmd = invocation()
        return f"""{accent("RolloutBench")}   Compare two versions of an AI agent.

  {accent(cmd + " start")}             See a regression and its fix offline
  {cmd} create            Pick a template for your own agent
  {cmd} run evaluation    Compare the project in ./evaluation

{accent("Build a test suite")}
  create       Create a project from ten editable templates
  doctor       Check files and dependencies offline
  new          Write the 12 support cases used by start
  traces       Review and replay recorded interactions
  calibrate    Check AI judge scores against human labels

{accent("Check a release")}
  run          Compare versions on your cases
  history      List saved runs
  diff         Compare two previous runs offline
  dashboard    Explore saved results in your browser
  lock         Pin a reviewed test policy

{accent("Run with a team")}
  shard, merge Split the suite across workers and verify a complete run
  workspace    Collect independent approvals
  load         Profile a staging endpoint with explicit limits
  canary       Validate a plan or run your deployment hooks

{accent("Test tool failures")}
  demo         Reproduce a duplicate charge after a timeout
  init, check  Write or run a Python fault-injection suite

Use {cmd} COMMAND --help for options, or --version for the installed version.
"""


class Progress:
    """Only write progress for interactive terminals. Workers may finish out of order."""

    def __init__(self, total: int):
        self.total = total
        self.completed = 0
        self.last = 0.0
        self.lock = Lock()

    def tick(self) -> None:
        with self.lock:
            self.completed += 1
            now = time.monotonic()
            if self.completed < self.total and now - self.last < 0.12:
                return
            self.last = now
            width = 18
            done = self.completed * width // self.total
            print(
                f"\r  [{'=' * done}{'.' * (width - done)}]  {self.completed}/{self.total} pairs",
                end="",
                file=sys.stderr,
                flush=True,
            )

    def finish(self) -> None:
        if self.completed:
            print(file=sys.stderr, flush=True)


def open_local(path: Path) -> None:
    try:
        if webbrowser.open(path.resolve().as_uri()):
            return
    except (OSError, webbrowser.Error):
        pass
    print("Browser unavailable. Open the saved HTML file manually.", file=sys.stderr)


def start(args: Any) -> int:
    """Never run a user project or mix demonstration rows into their real history."""
    from .journal import _dashboard
    from .model import SuiteError
    from .release import evaluate
    from .release_cli import copy_starter

    with TemporaryDirectory(prefix="rolloutbench-start-") as temp:
        project = Path(temp) / "support"
        copy_starter(project)
        before = evaluate(project / "bench.toml")
        after = evaluate(project / "fixed.toml")
    regressions = [row for row in before.data["rows"] if row["change"] == "regression"]
    if (
        before.ok
        or len(regressions) != 3
        or not after.ok
        or after.summary["candidate"]["passed"] != 12
    ):
        raise SuiteError("Bundled example did not reproduce the expected results")
    output = args.out / before.data["id"]
    output.mkdir(parents=True, exist_ok=False)
    path = output / "index.html"
    path.write_text(
        _dashboard([before.to_dict(include_values=True), after.to_dict(include_values=True)]),
        encoding="utf-8",
    )
    s = before.summary
    print(accent("RolloutBench") + "  /  Support desk    Offline example, 12 synthetic cases")
    print(
        f"\n  {accent('BLOCK', 31)}  Fast update     {s['baseline']['passed']}/12 -> {s['candidate']['passed']}/12 passed"
    )
    for row in regressions:
        failed = next(check["name"] for check in row["candidate"]["checks"] if not check["passed"])
        print(f"         {row['id']:<17} {failed}")
    print(f"\n  {accent('PASS', 32)}   After repair    12/12 passed")
    print("\n  The update approved a return on day 31. The policy allows 30 days.")
    print("  Open Run history in the report to inspect the repair.")
    print(f"\n  Report  {path}\n  Next    {invocation()} create")
    launch = sys.stdout.isatty() if args.open is None else args.open
    if launch:
        open_local(path)
    return 0
