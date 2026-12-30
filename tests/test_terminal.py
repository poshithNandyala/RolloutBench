"""Exercise the first-use walkthrough, scriptable output and path shortcuts."""

import json
import sys
from pathlib import Path

import pytest

from rolloutbench._starters import STARTERS
from rolloutbench.cli import main


@pytest.fixture(autouse=True)
def workspace(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)


@pytest.mark.parametrize("slug", list(STARTERS))
def test_one_command_starters_only_open_recorded_examples(slug, monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(
        "rolloutbench.targets._post", lambda *args, **kw: pytest.fail("HTTP setup unexpected")
    )
    monkeypatch.setattr(
        "rolloutbench.targets._python", lambda *args, **kw: pytest.fail("Python adapter unexpected")
    )
    assert main(["create", "sample", "-t", slug, "--open"]) == 0
    root = Path("sample/.runs/samples")
    [result] = root.glob("*/results.json")
    data = json.loads(result.read_text(encoding="utf-8"))
    assert data["candidate"]["type"] == data["baseline"]["type"] == "replay"
    assert data["summary"]["ok"] and opened == [result.with_name("report.html").resolve().as_uri()]
    assert not Path("sample/.runs/releases").exists()


def test_open_and_preview_are_mutually_exclusive():
    assert main(["create", "sample", "--dry-run", "--open"]) == 2
    assert not Path("sample").exists()


def test_walkthrough_isolated_across_repeated_starts(monkeypatch, capsys):
    Path("bench.toml").write_text("unrelated invalid file")
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    assert main(["start", "--no-open"]) == 0
    assert not opened and not Path(".runs/releases").exists()
    out = capsys.readouterr().out
    assert "BLOCK" in out and "PASS" in out and "pending-charge" in out
    assert main(["start", "--open"]) == 0
    files = list(Path(".runs/start").glob("*/index.html"))
    assert (
        len(files) == 2 and len(opened) == 1 and opened[0] in [p.resolve().as_uri() for p in files]
    )
    html = files[0].read_text(encoding="utf-8")
    runs = json.loads(html.split('id="releases">', 1)[1].split("</script>", 1)[0])
    assert [run["summary"]["regressions"] for run in runs] == [3, 0]
    assert [run["summary"]["candidate"]["passed"] for run in runs] == [9, 12]
    assert Path("bench.toml").read_text() == "unrelated invalid file"


def test_grouped_help_and_typo(capsys):
    with pytest.raises(SystemExit) as exit:
        main(["--help"])
    assert exit.value.code == 0
    text = capsys.readouterr().out
    assert "rolloutbench start" in text and "calibrate" in text and "canary" in text
    assert main(["craete"]) == 2
    assert "rolloutbench create" in capsys.readouterr().err
    assert main(["run"]) == 2
    assert "rolloutbench start" in capsys.readouterr().err


def test_json_from_project_directory_obeys_redaction_and_exit_codes(capsys):
    assert main(["new", "my agent"]) == 0
    assert main(["lock", "my agent"]) == 0
    capsys.readouterr()
    lock = "my agent/bench.lock.json"
    assert Path(lock).is_file()
    assert main(["run", "my agent", "--lock", lock, "--json"]) == 1
    blocked = json.loads(capsys.readouterr().out)
    assert blocked["summary"]["regressions"] == 3
    assert "input" not in blocked["rows"][0]
    assert "output" not in blocked["rows"][0]["candidate"]
    assert main(["run", "my agent/fixed.toml", "--json", "--include-values", "--no-html"]) == 0
    passed = json.loads(capsys.readouterr().out)
    assert "input" in passed["rows"][0]
    assert main(["diff", blocked["id"], passed["id"], "--json"]) == 0
    comparison = json.loads(capsys.readouterr().out)
    assert comparison["summary"]["fixes"] == 3
    assert "input" not in comparison["rows"][0]


def test_json_dry_run_no_target_and_no_extra_stdout(capsys):
    assert main(["create", "project", "-t", "python"]) == 0
    capsys.readouterr()
    adapter = Path("project/router.py")
    adapter.write_text(
        adapter.read_text(encoding="utf8") + "\nprint('extra console output')\n", encoding="utf8"
    )
    assert main(["run", "project", "--json", "--dry-run"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["dry_run"] and result["pairs"] == 3
    assert not Path(".runs").exists()
    assert main(["run", "project", "--json", "--open"]) == 2
    assert not capsys.readouterr().out


def test_real_completed_pairs_and_plain_output(monkeypatch, capsys):
    main(["create", "example", "-t", "replay"])
    capsys.readouterr()
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setenv("NO_COLOR", "1")
    assert main(["run", "example", "--jobs", "2"]) == 0
    captured = capsys.readouterr()
    assert "3/3 pairs" in captured.err
    assert "unknown" not in captured.out and "\033" not in captured.out
    assert main(["run", "example/regression.toml"]) == 1
    text = capsys.readouterr().out
    assert "66.67%" in text and "--only" in text and "0.6666666" not in text
