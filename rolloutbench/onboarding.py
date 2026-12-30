"""Interactive and scriptable first-run experience without network access."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from ._doctor import Doctor
from ._starters import STARTERS, project_files, steps
from .model import SuiteError
from .terminal import accent as _accent
from .terminal import invocation, open_local
from .terminal import quote as _quote

COMMANDS = {"create", "doctor"}


def register(commands: argparse._SubParsersAction) -> None:
    create = commands.add_parser(
        "create",
        help="Start an evaluation with an interactive guide or a connector template",
        description="Create a local evaluation project. No installation, API calls or keys required.",
    )
    create.add_argument(
        "path", nargs="?", type=Path, help="New or empty directory (default evaluation)"
    )
    create.add_argument(
        "-t", "--template", choices=STARTERS, help="Skip the menu and choose a starter"
    )
    create.add_argument(
        "-y", "--yes", "--no-input", action="store_true", help="Accept defaults without prompting"
    )
    create.add_argument("--list", action="store_true", help="List templates and exit")
    create.add_argument(
        "--open",
        action="store_true",
        help="Run only the generated offline sample and open its local report",
    )
    create.add_argument("--model", help="Model ID for a model or SDK template")
    create.add_argument(
        "--judge-provider",
        choices=("ollama", "openai"),
        help="For the judge template, use your local model or an OpenAI-compatible API",
    )
    create.add_argument(
        "--url",
        help="Ollama origin, compatible API base or application webhook URL without secrets",
    )
    create.add_argument("--dry-run", action="store_true", help="Preview files without writing them")
    doctor = commands.add_parser(
        "doctor", help="Check local setup without executing any project code or requests"
    )
    doctor.add_argument("path", nargs="?", type=Path, help="Project directory or TOML path")
    doctor.add_argument("--json", action="store_true", help="Print a machine-readable summary")


def _menu(*, numbered: bool) -> None:
    for i, (slug, starter) in enumerate(STARTERS.items(), 1):
        label = f"{i:2}. {starter.label}" if numbered else slug
        print(f"  {_accent(label.ljust(24 if numbered else 16))} {starter.description}")


def _ask(label: str, default: str) -> str:
    return input(f"{_accent('?')} {label} [{default}] ").strip() or default


def _choose() -> str:
    print("\nPick what to evaluate\n")
    _menu(numbered=True)
    print()
    while True:
        value = _ask("Template number or name", "1").lower()
        if value in STARTERS:
            return value
        for index, slug in enumerate(STARTERS, 1):
            if value in {str(index), STARTERS[slug].label.lower()}:
                return slug
        print(f"  Choose 1 through {len(STARTERS)} or a listed template name.")


def _validate(slug: str, model: str, url: str) -> None:
    if model and (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]*", model)
        or model.lower().startswith(("sk-", "ghp_", "github_pat_"))
        or "://" in model
    ):
        raise SuiteError("Use a model ID without credentials or spaces.")
    if slug in {"ollama", "judge"} and model.lower().endswith((":cloud", "-cloud")):
        raise SuiteError("Choose a locally installed Ollama model.")
    if not url:
        return
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise SuiteError("Invalid URL. Supply a URL without credentials.") from None
    local = host in {"127.0.0.1", "::1", "localhost"}
    if (
        not host
        or port == 0
        or parsed.username is not None
        or any(c in url for c in ("?", "#", "\\"))
        or any(not 32 < ord(c) < 127 for c in url)
        or (parsed.scheme != "https" and not (local and parsed.scheme == "http"))
    ):
        raise SuiteError("Use HTTPS or local HTTP without credentials, query strings or fragments.")
    if slug in {"ollama", "judge"} and (not local or parsed.path not in ("", "/")):
        raise SuiteError("Use a local Ollama origin such as http://127.0.0.1:11434.")


def _project(args: argparse.Namespace) -> tuple[Path, str, str, str, str]:
    interactive = not args.yes and args.template is None and sys.stdin.isatty()
    destination = args.path
    if interactive:
        print(_accent("RolloutBench  /  Create an evaluation"))
        print("Setup is local. Every starter includes a test you can run offline.\n")
        if destination is None:
            destination = Path(_ask("Project directory", "evaluation"))
    destination = destination or Path("evaluation")
    if not str(destination).isprintable() or destination.name.lower().startswith(
        ("sk-", "ghp_", "github_pat_")
    ):
        raise SuiteError("Choose a project directory without credentials or control characters.")
    if destination.is_symlink() or (
        destination.exists() and (not destination.is_dir() or any(destination.iterdir()))
    ):
        raise SuiteError("Choose a new or empty directory. Existing files were left untouched.")
    slug = args.template or (_choose() if interactive else "replay")
    starter = STARTERS[slug]
    if args.judge_provider and slug != "judge":
        raise SuiteError("Use --judge-provider with --template judge.")
    provider = args.judge_provider or "ollama"
    if slug == "judge" and interactive and not args.judge_provider:
        print("\nYou provide the judge. Each answer is scored separately against your rubric.")
        print("  1. Local Ollama             Use your installed model")
        print("  2. OpenAI-compatible API    Your endpoint receives the input, answer and rubric.")
        print("                              Provider charges may apply. Never paste a key here.")
        while True:
            selected = _ask("Judge provider", "1").lower()
            if selected in {"1", "ollama", "2", "openai"}:
                provider = "openai" if selected in {"2", "openai"} else "ollama"
                break
            print("  Choose 1 or 2.")
    if slug == "judge" and provider == "openai":
        starter = STARTERS["openai"]
    if args.model is not None and not starter.model:
        raise SuiteError("This template does not use --model.")
    if args.url is not None and not starter.url:
        raise SuiteError("Use --url with http, n8n, openai, ollama or judge.")
    model = args.model or starter.model
    url = args.url or starter.url
    if interactive:
        if model and args.model is None:
            model = _ask("Model ID", model)
        if url and args.url is None:
            url = _ask("Endpoint without credentials", url)
    _validate(provider if slug == "judge" else slug, model, url)
    return destination, slug, model, url, provider


def _create(args: argparse.Namespace) -> int:
    if args.open and (args.list or args.dry_run):
        raise SuiteError(
            "Choose --open to run a new offline sample, or --dry-run or --list for a preview."
        )
    if args.list:
        print(_accent("RolloutBench templates") + "\n")
        _menu(numbered=False)
        print("\nUse rolloutbench create evaluation --template NAME")
        return 0
    destination, slug, model, url, provider = _project(args)
    files = project_files(slug, model, url, provider)
    starter = STARTERS[slug]
    if args.dry_run:
        print(f"{starter.label}  /  Preview only. No files written.")
        for filename in sorted(files):
            print(f"  {filename}")
        return 0
    destination.mkdir(parents=True, exist_ok=True)
    for filename, content in files.items():
        with (destination / filename).open("x", encoding="utf-8", newline="\n") as output:
            output.write(content)
    print(f"\n{_accent('Created')}  {starter.label}  /  {len(files)} files in {destination}")
    print("  No dependencies installed or network requests sent.")
    command = invocation()
    sample = "bench.toml" if slug == "replay" else "smoke.toml"
    if args.open:
        from .release import evaluate

        report = evaluate(destination / sample)
        saved = report.write(destination / ".runs" / "samples", include_values=True)
        summary = report.summary
        state = _accent("PASS" if report.ok else "BLOCK", 32 if report.ok else 31)
        print(
            f"  {state}  Offline sample   {summary['candidate']['passed']}/{summary['total']} passed"
        )
        print(f"  Report  {saved}")
        open_local(saved)
        if not report.ok:
            return 1
    print("\n" + _accent("Your next steps" if args.open else "Try it offline") + "\n")
    if destination != Path("."):
        print(f"  cd {_quote(destination)}")
    if not args.open:
        print(f"  {command} run {sample} --include-values --open")
    if slug == "replay":
        print("\n" + _accent("See a release get blocked") + "\n")
        print(f"  {command} run regression.toml --include-values --open")
    else:
        print("\n" + _accent("Connect your target") + "\n")
    for item in steps(slug, url != starter.url, provider):
        print("  " + item.replace("rolloutbench calibrate", command + " calibrate"))
    if slug != "replay":
        print(f"\n  {command} doctor .")
        print(f"  {command} run --dry-run")
        print(f"  {command} run --open")
    print("\n  Edit cases.jsonl to change the tests. See README.md for the next steps.")
    return 0


def main(args: argparse.Namespace) -> int:
    try:
        if args.command == "doctor":
            return Doctor().run(args.path, as_json=args.json)
        return _create(args)
    except (EOFError, KeyboardInterrupt):
        print("\nSetup cancelled.", file=sys.stderr)
        return 130
    except SuiteError as exc:
        print(f"rolloutbench: {exc}", file=sys.stderr)
    except (OSError, ValueError):
        print("rolloutbench: Check the project path and directory permissions.", file=sys.stderr)
    return 2
