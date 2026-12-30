"""Offline preflight. Never import a user's target/graders or contact a service."""

from __future__ import annotations

import ast
import json
import os
import platform
import shutil
import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import __version__
from .dataset import _rows, _rules
from .judge import Judge
from .metrics import validate_gates
from .model import State
from .release import _count, _replay
from .targets import make_target


class Doctor:
    def __init__(self) -> None:
        self.checks: list[dict[str, str]] = []

    def add(self, name: str, message: str, status: str = "ok") -> None:
        self.checks.append({"name": name, "status": status, "message": message})

    def python(self, root: Path, spec: State, side: str) -> None:
        # A normal dry run imports the target. AST parsing lets doctor run before installation.
        path = root / spec["path"]
        if path.suffix != ".py":
            raise ValueError
        tree = ast.parse(path.read_bytes())
        imports = {
            node.module.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        }
        imports.update(
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        )
        if "prompt_file" in spec:
            (root / spec["prompt_file"]).read_text(encoding="utf-8-sig")
        self.add(side, "Python source parsed. Verify the callable with run --dry-run.")
        for module, package in (("agents", "openai-agents"), ("langgraph", "langgraph")):
            if module in imports:
                try:
                    self.add(package, f"Installed version {version(package)}")
                except PackageNotFoundError:
                    self.add(package, f"Install with python -m pip install {package}", "error")
        if "agents" in imports and not os.environ.get("OPENAI_API_KEY"):
            self.add("Credentials", "Set OPENAI_API_KEY for the hosted SDK example.", "warn")

    def target(self, side: str, root: Path, spec: State, cases: list[State]) -> None:
        kind = spec["type"]
        if kind == "python":
            self.python(root, spec, side)
            return
        if kind == "replay":
            _replay(root / spec["path"], cases)
            self.add(side, "Replay covers all cases.")
            return
        make_target(spec, root)  # compile only
        if kind == "command":
            exe = spec["argv"][0]
            lookup = str((root / exe).resolve()) if os.path.dirname(exe) else exe
            if not shutil.which(lookup):
                self.add(side, "Command unavailable. Check argv and PATH.", "error")
                return
            if exe == "node" and len(spec["argv"]) > 1 and spec["argv"][1].endswith(".mjs"):
                if not (root / spec["argv"][1]).is_file():
                    self.add(side, "Missing Node.js script.", "error")
                    return
            self.add(side, "Command found.")
        else:
            self.add(side, "Client configured. Service reachability was not tested.")
            if kind == "ollama":
                self.ollama()

    def ollama(self) -> None:
        if not shutil.which("ollama"):
            self.add(
                "Ollama", "CLI unavailable. Check that the local server has the model.", "warn"
            )

    def inspect(self, path: Path) -> None:
        root = path.parent
        try:
            config = tomllib.loads(path.read_text(encoding="utf-8-sig"))
            validate_gates(config.get("gates", {}))
            repeat = _count(config.get("repeat", 1), "repeat", 10000)
            _count(config.get("jobs", 1), "jobs", 64)
        except (OSError, ValueError, TypeError, RecursionError):
            self.add(
                "Project", "Check the TOML file, repeat count, jobs and release gates.", "error"
            )
            return
        self.add("Project", "TOML and gate definitions parsed.")
        cases = []
        seen = set()
        judge_checks = 0
        try:
            for _, record in _rows(root / config["dataset"]):
                rules = _rules(record)
                if record["id"] in seen:
                    raise ValueError
                seen.add(record["id"])
                cases.append(record)
                for rule in rules:
                    if rule["type"] == "judge":
                        judge_checks += 1
                    if rule["type"] == "python":
                        ast.parse(
                            (root / config["dataset"]).parent.joinpath(rule["file"]).read_bytes()
                        )
            if not cases:
                raise ValueError
        except (KeyError, OSError, ValueError, TypeError, RecursionError, SyntaxError):
            self.add("Dataset", "Check the dataset path, case IDs and graders.", "error")
            return
        self.add("Dataset", f"{len(cases)} unique cases with grading rules.")
        for side in ("baseline", "candidate"):
            try:
                self.target(side, root, config[side], cases)
            except (KeyError, OSError, ValueError, TypeError, RecursionError, SyntaxError):
                spec = config.get(side)
                hint = "Check the target fields and referenced files."
                if isinstance(spec, dict):
                    if "api_key_env" in spec:
                        hint = (
                            "Check the target settings and the configured key environment variable."
                        )
                    elif spec.get("type") == "openai":
                        hint = "Check the OpenAI settings and OPENAI_API_KEY."
                self.add(side, hint, "error")
        if judge_checks or "judge" in config:
            try:
                if not judge_checks:
                    raise ValueError
                judge = Judge(config["judge"], root)
                calls = judge.budget(2 * judge_checks * repeat)
                self.add("Judge", f"Full comparison plans {calls} model calls.")
                if judge.provider == "ollama":
                    self.ollama()
            except (KeyError, OSError, ValueError, TypeError, RecursionError):
                settings = config.get("judge")
                hint = "Check judge settings, check types and call budget."
                if isinstance(settings, dict) and settings.get("type") == "openai":
                    hint = (
                        "Check the judge API URL, model, key environment variable and call budget."
                    )
                self.add("Judge", hint, "error")

    def run(self, path: Path | None, *, as_json: bool) -> int:
        self.add("Runtime", f"RolloutBench {__version__} on Python {platform.python_version()}")
        if path is None and not Path("bench.toml").is_file():
            self.add(
                "Project", "Run rolloutbench create to start or pass a project directory.", "warn"
            )
        else:
            path = path or Path("bench.toml")
            self.inspect(path / "bench.toml" if path.is_dir() else path)
        ok = all(check["status"] != "error" for check in self.checks)
        if as_json:
            print(json.dumps({"ok": ok, "checks": self.checks}))
        else:
            print("RolloutBench  /  Offline checks\n")
            for check in self.checks:
                print(f"  {check['status'].upper():5} {check['name']:14} {check['message']}")
            print("\nNo target calls or project code executed.")
        return 0 if ok else 1
