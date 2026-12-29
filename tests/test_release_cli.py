"""Exercise release commands, saved evidence and privacy at the public CLI boundary."""

import json
import os
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from rolloutbench import journal
from rolloutbench.cli import main

RUNS = Path(".runs/releases")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["new", "support"]) == 0
    return tmp_path / "support"


def _record(*args, status=0, directory=RUNS):
    """Each evaluation publishes exactly one new immutable report."""
    before = set(directory.glob("*/results.json"))
    assert main([*map(str, args), "--out", str(directory)]) == status
    (new,) = set(directory.glob("*/results.json")) - before
    data = json.loads(new.read_text(encoding="utf-8"))
    assert data["id"] == new.parent.name
    assert data["summary"]["ok"] is (status == 0)
    return data


def _embedded(path):
    html = path.read_text(encoding="utf-8")
    _, found, data = html.partition('<script type="application/json" id="releases">')
    assert found
    return json.loads(data.split("</script>", 1)[0])


def test_module_entrypoint_creates_starter_and_preserves_local_edits(tmp_path):
    def cli(*args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "rolloutbench", *args],
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    assert cli("new").returncode == 0
    config = tmp_path / "evaluation" / "bench.toml"
    config.write_bytes(config.read_bytes() + b"\n# Keep local edits\n")
    assert cli("new").returncode == 2
    assert b"Keep local edits" in config.read_bytes()
    process = cli("run", str(config))
    assert process.returncode == 1, process.stderr
    assert "11/12 -> 9/12" in process.stdout
    assert (tmp_path / RUNS / "dashboard.html").is_file()


def test_two_versions_preserve_each_run_and_expose_gate_results(project, capsys):
    bad = _record("run", project / "bench.toml", status=1)
    assert bad["summary"]["regressions"] == 3
    assert bad["summary"]["fixes"] == 1
    assert "pending-charge" in capsys.readouterr().out
    folder = RUNS / bad["id"]
    snapshots = {p: p.read_bytes() for p in folder.iterdir()}
    assert _embedded(folder / "report.html") == [bad]
    assert "9/12" in (folder / "summary.md").read_text(encoding="utf-8")
    xml = ET.parse(folder / "junit.xml").getroot()
    assert {
        node.get("name") for node in xml.findall("testcase") if node.find("failure") is not None
    } == {
        "min_pass_rate",
        "max_regressions",
    }

    fixed = _record("run", project / "fixed.toml")
    assert fixed["summary"]["candidate"]["passed"] == 12
    assert not ET.parse(RUNS / fixed["id"] / "junit.xml").findall("testcase/failure")
    assert _embedded(RUNS / fixed["id"] / "report.html") == [fixed]
    assert {r["id"] for r in _embedded(RUNS / "dashboard.html")} == {bad["id"], fixed["id"]}
    with pytest.raises(FileExistsError):
        journal.save(RUNS, bad)
    assert snapshots == {p: p.read_bytes() for p in folder.iterdir()}


def test_dry_run_binds_python_but_does_not_invoke_it(project):
    config = project / "bench.toml"
    config.write_text(
        'dataset = "cases.jsonl"\n'
        '[baseline]\ntype = "replay"\npath = "baseline.jsonl"\n'
        '[candidate]\ntype = "python"\npath = "agent.py"\n',
        encoding="utf-8",
    )
    (project / "agent.py").write_text(
        "from pathlib import Path\ndef run(data):\n    Path(__file__).with_suffix('.called').touch()\n",
        encoding="utf-8",
    )
    assert main(["run", str(config), "--dry-run"]) == 0
    assert not (project / "agent.called").exists()
    assert not RUNS.exists()


def test_filter_repeat_and_explicit_results_directory(project):
    out = Path("private runs")
    report = _record(
        "run",
        project / "bench.toml",
        "--only",
        "pending-charge",
        "--tag",
        "billing",
        "--jobs",
        "2",
        "--repeat",
        "2",
        directory=out,
        status=1,
    )
    assert [(r["id"], r["trial"]) for r in report["rows"]] == [
        ("pending-charge", 1),
        ("pending-charge", 2),
    ]
    assert "pending-charge" in report["scope"] and "billing" in report["scope"]
    assert report["summary"]["candidate"]["score"] == 0.5
    assert not RUNS.exists()
    assert (
        main(
            ["run", str(project / "fixed.toml"), "--baseline-run", report["id"], "--out", str(out)]
        )
        == 2
    )
    assert len(list(out.glob("*/results.json"))) == 1


def test_saved_comparisons_use_candidates_and_skip_original_files(project):
    first = _record("run", project / "bench.toml", "--include-values", status=1)
    (project / "baseline.jsonl").write_text("invalid", encoding="utf-8")
    second = _record(
        "run", project / "fixed.toml", "--baseline-run", first["id"], "--include-values"
    )
    assert second["baseline"] == first["candidate"]
    assert second["summary"]["fixes"] == 3
    (project / "cases.jsonl").write_text("invalid", encoding="utf-8")
    result = _record("diff", first["id"], RUNS / second["id"] / "results.json")
    assert result["baseline_run"] == first["id"]
    assert result["candidate_run"] == second["id"]
    assert result["summary"] == second["summary"]
    assert all(
        "output" not in r["baseline"] and "output" not in r["candidate"] for r in result["rows"]
    )
    reverse = _record("diff", second["id"], first["id"], status=1)
    assert reverse["summary"]["regressions"] == 3


def test_dashboard_history_filters_and_open_are_opt_in(project, capsys, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    assert main(["history"]) == 0
    assert main(["dashboard", "--open"]) == 2
    first = _record("run", project / "fixed.toml")
    config = project / "fixed.toml"
    config.write_text(
        config.read_text(encoding="utf-8").replace("Support desk", "Other project"),
        encoding="utf-8",
    )
    second = _record("run", config)
    assert not opened
    capsys.readouterr()
    assert main(["history", "--project", "Support desk", "--limit", "1"]) == 0
    captured = capsys.readouterr().out
    assert first["id"] in captured and second["id"] not in captured
    assert main(["dashboard", "--project", "Other project", "--open"]) == 0
    dashboard = RUNS / "dashboard.html"
    assert opened == [dashboard.resolve().as_uri()]
    assert _embedded(dashboard) == [second]
    assert main(["history", "--limit", "0"]) == 2


def test_history_limit_uses_creation_time_even_for_runs_in_the_same_second(project):
    sample = _record("run", project / "fixed.toml")
    archive = Path("archive")
    # Simulate copying the older run last. The suffix and filesystem time disagree
    # with the actual creation order.
    for suffix, micros, timestamp in [("0", "250000", 1600000000), ("f", "100000", 1700000000)]:
        sample["id"] = "20240101T120000Z-" + suffix * 10
        sample["created"] = f"2024-01-01T12:00:00.{micros}+00:00"
        path = archive / sample["id"] / "results.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(sample), encoding="utf-8")
        os.utime(path, (timestamp, timestamp))
    (latest,) = journal.history(archive, limit=1)
    assert latest["created"] == "2024-01-01T12:00:00.250000+00:00"


def test_corrupt_sibling_cannot_poison_history_or_be_used_as_a_baseline(project):
    damaged = _record("run", project / "fixed.toml")
    del damaged["created"]
    file = RUNS / damaged["id"] / "results.json"
    file.write_text(json.dumps(damaged), encoding="utf-8")
    clean = _record("run", project / "fixed.toml")
    assert _embedded(RUNS / "dashboard.html") == [clean]
    assert main(["diff", damaged["id"], clean["id"]]) == 2
    assert main(["run", str(project / "bench.toml"), "--baseline-run", damaged["id"]]) == 2


def test_values_are_opt_in_and_embedded_json_cannot_end_a_script(project, capsys):
    message = "private-case-marker </script><p>hidden input</p>"
    answer = "private-output-marker & <b>text</b>"
    case = {"id": "sample", "input": message, "expected": answer}
    (project / "cases.jsonl").write_text(json.dumps(case), encoding="utf-8")
    for file in ("baseline.jsonl", "candidate.jsonl"):
        (project / file).write_text(
            json.dumps({"id": "sample", "output": answer}), encoding="utf-8"
        )
    redacted = _record("run", project / "bench.toml")
    for path in RUNS.rglob("*"):
        if path.is_file():
            assert b"private-case-marker" not in path.read_bytes()
            assert b"private-output-marker" not in path.read_bytes()
    full = _record("run", project / "bench.toml", "--include-values")
    assert full["rows"][0]["input"] == message
    assert full["rows"][0]["expected"] == answer
    assert full["rows"][0]["candidate"]["output"] == answer
    assert _embedded(RUNS / full["id"] / "report.html") == [full]
    captured = capsys.readouterr()
    assert "private-case-marker" not in captured.out + captured.err
    assert "private-output-marker" not in captured.out + captured.err
    assert _embedded(RUNS / redacted["id"] / "report.html") == [redacted]


def test_cost_threshold_blocks_an_otherwise_perfect_candidate(project):
    config = project / "fixed.toml"
    with config.open("a", encoding="utf-8") as file:
        file.write("\nmax_cost_usd = 0.01\n")
    data = _record("run", config, status=1)
    assert data["summary"]["candidate"]["passed"] == 12
    failed = [g["name"] for g in data["summary"]["gates"] if not g["passed"]]
    assert failed == ["max_cost_usd"]


def test_target_error_blocks_release_without_disclosing_exception(project, capsys):
    config = project / "error.toml"
    config.write_text(
        'dataset = "cases.jsonl"\n'
        '[baseline]\ntype = "replay"\npath = "baseline.jsonl"\n'
        '[candidate]\ntype = "python"\npath = "agent.py"\n'
        "[gates]\nmin_pass_rate = 0.0\nmax_regressions = 1\n",
        encoding="utf-8",
    )
    (project / "agent.py").write_text(
        "def run(data):\n    raise RuntimeError('synthetic-client-message')\n",
        encoding="utf-8",
    )
    data = _record("run", config, "--only", "pending-charge", status=1)
    assert data["summary"]["errors"] == 1
    failed = [g["name"] for g in data["summary"]["gates"] if not g["passed"]]
    assert failed == ["max_errors"]
    captured = capsys.readouterr()
    assert "synthetic-client-message" not in captured.out + captured.err
    for file in RUNS.rglob("*"):
        if file.is_file():
            assert b"synthetic-client-message" not in file.read_bytes()


@pytest.mark.parametrize(
    "options",
    [
        ["--repeat", "0"],
        ["--jobs", "0"],
        ["--tag", "unknown"],
        ["--only", "unknown"],
        ["--baseline-run", "missing.json"],
    ],
)
def test_invalid_run_options_leave_no_history(project, options, capsys):
    assert main(["run", str(project / "bench.toml"), *options]) == 2
    assert capsys.readouterr().err.strip()
    assert not RUNS.exists()


@pytest.mark.parametrize(
    "file, text",
    [
        ("bench.toml", "[invalid"),
        ("bench.toml", 'dataset = "cases.jsonl"\n[gates]\nmin_pass_rate = 5'),
        ("candidate.jsonl", '{"id":"unknown","output":0}'),
        ("candidate.jsonl", '{"id":"x","output":1}\n{"id":"x","output":2}'),
    ],
)
def test_invalid_configs_and_replays_are_rejected_before_running(project, file, text):
    (project / file).write_text(text, encoding="utf-8")
    assert main(["run", str(project / "bench.toml"), "--dry-run"]) == 2
    assert not RUNS.exists()


def test_tampered_summary_and_incompatible_selection_cannot_be_diffed(project):
    good = _record("run", project / "fixed.toml")
    small = _record("run", project / "fixed.toml", "--only", "pending-charge")
    assert main(["diff", good["id"], small["id"]]) == 2
    tampered = project / "edited.json"
    good["summary"]["regressions"] = 100
    tampered.write_text(json.dumps(good), encoding="utf-8")
    assert main(["diff", str(tampered), good["id"]]) == 2
    assert len(list(RUNS.glob("*/results.json"))) == 2
