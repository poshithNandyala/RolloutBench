"""Smoke-test every generated starter with no keys or external services."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tomllib
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from types import SimpleNamespace

import pytest

from rolloutbench import _doctor, targets
from rolloutbench._starters import STARTERS
from rolloutbench.cli import main
from rolloutbench.release import evaluate, prepare


def create(tmp_path: Path, template: str, *flags: str) -> Path:
    root = tmp_path / "trial project"
    assert main(["create", str(root), "-t", template, *flags]) == 0
    return root


@pytest.mark.parametrize("slug", STARTERS)
def test_every_starter_has_a_working_offline_first_run(slug, tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("Setup or offline preview attempted a network call")

    monkeypatch.setattr(targets, "HTTPConnection", no_network)
    monkeypatch.setattr(targets, "HTTPSConnection", no_network)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    root = create(tmp_path, slug)
    assert (root / "README.md").is_file()
    assert ".runs/" in (root / ".gitignore").read_text()
    for path in root.glob("*.py"):
        compile(path.read_bytes(), str(path), "exec")
    sample = root / ("bench.toml" if slug == "replay" else "smoke.toml")
    report = evaluate(sample)
    assert report.ok
    assert report.summary["fixes"] >= 1
    if slug == "replay":
        assert not evaluate(root / "regression.toml").ok
    elif slug == "python":
        assert evaluate(root / "bench.toml").ok
    elif STARTERS[slug].package:
        assert (root / "requirements.txt").read_text().strip() == STARTERS[slug].package
    else:
        monkeypatch.setenv("OPENAI_API_KEY", "fake-never-transmitted")
        plan = prepare(root / "bench.toml")
        assert plan.judge_calls == (4 if slug == "judge" else 0)


def test_choose_hosted_judge_without_collecting_a_secret(tmp_path, monkeypatch, capsys):
    answers = iter(["review", "judge", "2", "custom-model", "https://model.example/v1"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.delenv("REVIEW_API_KEY", raising=False)
    assert main(["create"]) == 0
    assert "REVIEW_API_KEY" in capsys.readouterr().out
    project = tmp_path / "review" / "bench.toml"
    spec = tomllib.loads(project.read_text())["judge"]
    assert spec == dict(
        type="openai",
        model="custom-model",
        base_url="https://model.example/v1",
        api_key_env="REVIEW_API_KEY",
        max_calls=8,
    )
    assert main(["doctor", "review"]) == 1
    monkeypatch.setenv("REVIEW_API_KEY", "test-key")
    assert main(["doctor", "review"]) == 0
    assert prepare(project).judge_calls == 4
    assert "test-key" not in project.read_text()


def test_scripted_judge_provider(tmp_path):
    root = create(tmp_path, "judge", "--judge-provider", "openai", "--model", "test")
    assert (
        tomllib.loads((root / "bench.toml").read_text())["judge"]["base_url"]
        == "https://api.openai.com/v1"
    )
    assert (
        main(["create", str(tmp_path / "another"), "-t", "http", "--judge-provider", "openai"]) == 2
    )


def test_interactive_menu_retries_and_accepts_defaults(tmp_path, monkeypatch, capsys):
    answers = iter(["", "invalid", "2"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert main(["create"]) == 0
    assert (tmp_path / "evaluation" / "router.py").is_file()
    message = capsys.readouterr().out
    assert "Choose 1 through" in message
    assert "rolloutbench run smoke.toml" in message


def test_noninteractive_and_preview_modes_never_prompt(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected prompt"))
    assert main(["create", "--list"]) == 0
    listing = capsys.readouterr().out
    assert all(slug in listing for slug in STARTERS)
    assert main(["create", "--template", "n8n", "--dry-run"]) == 0
    assert "workflow.json" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())
    assert main(["create", "-y"]) == 0
    assert (tmp_path / "evaluation" / "regression.toml").is_file()


def test_interactive_cancel_does_not_create_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def stop(_):
        raise EOFError

    monkeypatch.setattr("builtins.input", stop)
    assert main(["create"]) == 130
    assert not list(tmp_path.iterdir())


def test_empty_directory_accepted_existing_files_preserved(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    assert main(["create", str(project), "--yes"]) == 0
    original = {p.name: p.read_bytes() for p in project.iterdir()}
    assert main(["create", str(project), "-t", "python"]) == 2
    assert {p.name: p.read_bytes() for p in project.iterdir()} == original


@pytest.mark.parametrize(
    ("slug", "option", "value"),
    [
        ("http", "--url", "https://user:SECRET@example.invalid/check"),
        ("n8n", "--url", "http://localhost:5678/webhook/test?token=SECRET"),
        ("ollama", "--url", "https://SECRET.example.invalid"),
        ("openai-agents", "--model", "sk-SECRET"),
        ("openai", "--model", "abc\nSECRET"),
        ("python", "--url", "SECRET"),
        ("command", "--model", "SECRET"),
    ],
)
def test_no_secrets_written_or_printed_on_invalid_options(tmp_path, capsys, slug, option, value):
    assert main(["create", str(tmp_path), "-t", slug, option, value]) == 2
    console = capsys.readouterr()
    assert "SECRET" not in console.out + console.err
    assert not list(tmp_path.iterdir())


def test_override_model_and_loopback_origin(tmp_path):
    root = create(tmp_path, "ollama", "--model", "test:1b", "--url", "http://127.0.0.1:11579")
    target = tomllib.loads((root / "bench.toml").read_text())["candidate"]
    assert target["model"] == "test:1b"
    assert target["base_url"] == "http://127.0.0.1:11579"


def test_judge_includes_positive_and_negative_calibration_labels(tmp_path, capsys, monkeypatch):
    root = create(tmp_path, "judge")
    monkeypatch.setattr(targets, "HTTPConnection", lambda *a, **kw: pytest.fail("HTTP request"))
    assert main(["doctor", str(root)]) == 0
    assert (
        main(
            [
                "calibrate",
                str(root / "bench.toml"),
                "--labels",
                str(root / "labels.jsonl"),
                "--dry-run",
            ]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "4 model calls" in output
    assert "4 labels" in output


def test_doctor_never_echoes_malformed_fields(tmp_path, capsys):
    root = create(tmp_path, "judge")
    cfg = root / "bench.toml"
    cfg.write_text('repeat = "SECRET"\n' + cfg.read_text(), encoding="utf-8")
    capsys.readouterr()
    assert main(["doctor", str(cfg), "--json"]) == 1
    output = capsys.readouterr().out
    assert not json.loads(output)["ok"]
    assert "SECRET" not in output


def test_doctor_does_not_execute_targets_or_custom_graders(tmp_path, capsys):
    root = create(tmp_path, "python")
    dangerous = "raise SystemExit('SECRET')\n"
    (root / "router.py").write_text(dangerous, encoding="utf-8")
    (root / "grader.py").write_text(dangerous, encoding="utf-8")
    row = {
        "id": "login",
        "input": "SECRET",
        "checks": [{"type": "python", "function": "grade", "file": "grader.py"}],
    }
    (root / "cases.jsonl").write_text(json.dumps(row), encoding="utf-8")
    capsys.readouterr()
    assert main(["doctor", str(root), "--json"]) == 0
    output = capsys.readouterr().out
    assert json.loads(output)["ok"]
    assert "SECRET" not in output


def test_doctor_reports_missing_sdk_without_installing_it(tmp_path, capsys, monkeypatch):
    root = create(tmp_path, "langgraph")

    def missing(_):
        raise PackageNotFoundError

    monkeypatch.setattr(_doctor, "version", missing)
    assert main(["doctor", str(root / "bench.toml")]) == 1
    assert "python -m pip install langgraph" in capsys.readouterr().out


def test_doctor_redacts_credentials_and_never_contacts_provider(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(targets, "HTTPSConnection", lambda *a, **kw: pytest.fail("HTTP request"))
    root = create(tmp_path, "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert main(["doctor", str(root)]) == 1
    assert "OPENAI_API_KEY" in capsys.readouterr().out
    monkeypatch.setenv("OPENAI_API_KEY", "SECRET")
    assert main(["doctor", str(root)]) == 0
    assert "SECRET" not in capsys.readouterr().out


def test_sdk_adapter_uses_final_output_and_token_counts(tmp_path, monkeypatch):
    root = create(tmp_path, "openai-agents", "--model", "unit-model")

    class Client:
        async def __aenter__(self):
            self.active = True
            return self

        async def __aexit__(self, *exc):
            self.active = False
            clients.append(self)

    clients = []

    async def mocked_run(agent, ticket, *, max_turns, run_config):
        assert agent.model.model == "unit-model" and agent.model.openai_client.active
        assert run_config.tracing_disabled and max_turns == 2
        assert "billing" in agent.instructions
        usage = SimpleNamespace(input_tokens=12, output_tokens=1)
        return SimpleNamespace(final_output="billing", context_wrapper=SimpleNamespace(usage=usage))

    stub = SimpleNamespace(
        OpenAIResponsesModel=SimpleNamespace,
        Agent=SimpleNamespace,
        RunConfig=SimpleNamespace,
        Runner=SimpleNamespace(run=mocked_run),
    )
    monkeypatch.setitem(sys.modules, "agents", stub)
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=Client))
    report = evaluate(root / "bench.toml", only="invoice", repeat=2)
    assert report.ok
    assert report.summary["candidate"]["tokens"] == 26
    assert len(set(clients)) == 2 and all(not c.active for c in clients)


def test_graph_adapter_routes_via_compiled_node(tmp_path, monkeypatch):
    root = create(tmp_path, "langgraph")

    class Graph:
        def __init__(self, schema):
            self.steps = {}
            self.edges = []

        def add_node(self, name, function):
            self.steps[name] = function

        def add_edge(self, source, destination):
            self.edges.append((source, destination))

        def compile(self):
            assert self.edges == [("start", "classify"), ("classify", "end")]
            return SimpleNamespace(invoke=self.steps["classify"])

    graph = SimpleNamespace(StateGraph=Graph, START="start", END="end")
    monkeypatch.setitem(sys.modules, "langgraph", SimpleNamespace(graph=graph))
    monkeypatch.setitem(sys.modules, "langgraph.graph", graph)
    assert evaluate(root / "bench.toml").ok


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node.js")
def test_command_and_n8n_route_the_real_requests(tmp_path):
    root = create(tmp_path, "command")
    assert evaluate(root / "bench.toml").ok
    workflow = create(tmp_path / "next", "n8n")
    data = json.loads((workflow / "workflow.json").read_text())
    assert data["active"] is False
    trigger, action = data["nodes"]
    assert trigger["parameters"]["httpMethod"] == "POST"
    assert trigger["parameters"]["responseMode"] == "lastNode"
    assert trigger["parameters"]["responseData"] == "firstEntryJson"
    assert data["connections"][trigger["name"]]["main"][0][0]["node"] == action["name"]
    # Substitute the Code node's one n8n binding and execute its actual JavaScript.
    program = (
        "const { readFileSync } = require('node:fs');\n"
        "const cases = JSON.parse(readFileSync(0, 'utf8'));\n"
        "function execute($input) {\n" + action["parameters"]["jsCode"] + "\n}\n"
        "for (const {input,expected} of cases) {\n"
        "const item = execute({first: () => ({json: {body: {input}}})});\n"
        "if (item[0].json.output !== expected) process.exit(1);\n}\n"
    )
    cases = [json.loads(row) for row in (workflow / "cases.jsonl").read_text().splitlines()]
    subprocess.run(
        ["node", "-e", program], input=json.dumps(cases), text=True, timeout=10, check=True
    )
