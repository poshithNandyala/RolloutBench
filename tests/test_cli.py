"""Exercise the public CLI and the self-contained evidence it produces."""

import json
import runpy
import sys
from html.parser import HTMLParser
from xml.etree import ElementTree

import pytest

from rolloutbench import __version__
from rolloutbench.cli import main


def results(directory):
    return json.loads((directory / "results.json").read_text(encoding="utf-8"))


def test_module_entrypoint_prints_version(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["rolloutbench", "--version"])
    with pytest.raises(SystemExit) as exited:
        runpy.run_module("rolloutbench", run_name="__main__")
    assert exited.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_init_produces_runnable_python_and_preserves_edits(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    suite = tmp_path / "suite.py"
    edited = suite.read_bytes() + b"\n# Local changes\n"
    suite.write_bytes(edited)
    assert main(["init"]) == 2
    assert suite.read_bytes() == edited
    assert main(["init", "wrong.txt"]) == 2
    assert not (tmp_path / "wrong.txt").exists()
    assert main(["check", str(suite), "--out", "first results"]) == 1
    assert results(tmp_path / "first results")["summary"]["regressions"] > 0


@pytest.mark.parametrize(
    "path, source",
    [
        ("missing.py", None),
        ("suite.txt", "CASES = []"),
        ("suite.py", "def invalid(:"),
        ("suite.py", "CASES = []"),
        ("suite.py", "CASES = []\ncandidate = lambda request, tools: None"),
        ("suite.py", "raise SystemExit(0)"),
    ],
)
def test_invalid_suites_return_configuration_error(path, source, tmp_path, capsys):
    suite = tmp_path / path
    if source is not None:
        suite.write_text(source, encoding="utf-8")
    output = tmp_path / "out"
    original = list(sys.path)
    assert main(["check", str(suite), "--out", str(output)]) == 2
    assert capsys.readouterr().err.strip()
    assert sys.path == original
    assert not (output / "results.json").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["--repeat", "0"],
        ["--max-calls", "-1"],
        ["--only", "missing"],
        ["--only", "single-parcel::buy_label#0::after"],
    ],
)
def test_invalid_run_settings_do_not_write_artifacts(tmp_path, args):
    directory = tmp_path / "artifacts"
    assert main(["demo", "--out", str(directory), *args]) == 2
    assert not directory.exists()


def test_report_failure_does_not_overwrite_unrelated_file(tmp_path, capsys):
    destination = tmp_path / "directory"
    destination.write_bytes(b"user content")
    assert main(["demo", "--fixed", "--out", str(destination)]) == 2
    assert capsys.readouterr().err.strip()
    assert destination.read_bytes() == b"user content"


def test_agent_error_fails_evaluation_without_printing_exception_message(tmp_path, capsys):
    suite = tmp_path / "suite.py"
    suite.write_text(
        "from rolloutbench.quickstart import CASES\n"
        "def candidate(request, tools):\n"
        "    raise RuntimeError('private-client-message')\n",
        encoding="utf-8",
    )
    directory = tmp_path / "out"
    assert main(["check", str(suite), "--out", str(directory)]) == 1
    execution = results(directory)["rows"][0]["candidate"]
    assert execution["status"] == "error" and execution["error"] == "RuntimeError"
    captured = capsys.readouterr()
    assert "private-client-message" not in captured.out + captured.err
    for path in directory.iterdir():
        assert "private-client-message" not in path.read_text(encoding="utf-8")


def test_demo_and_repair_exit_codes_match_artifacts(tmp_path):
    directory = tmp_path / "CI results"
    assert main(["demo", "--out", str(directory)]) == 1
    comparison = results(directory)
    assert not comparison["ok"]
    assert comparison["summary"]["regressions"] > 0
    suite = ElementTree.parse(directory / "junit.xml").getroot()
    assert len(suite.findall("testcase")) == comparison["summary"]["total"]
    assert len(suite.findall("testcase/failure")) == int(suite.attrib["failures"]) > 0

    # A developer rerunning in the same folder must not publish stale failures.
    assert main(["demo", "--fixed", "--out", str(directory)]) == 0
    assert results(directory)["ok"]
    assert not ElementTree.parse(directory / "junit.xml").findall("testcase/failure")


def test_exact_rerun_preserves_full_report_and_marks_filter(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["demo"]) == 1
    original = tmp_path / ".runs" / "demo" / "results.json"
    full = original.read_bytes()
    selected = "single-parcel::buy_label#1::after"
    assert main(["demo", "--only", selected, "--repeat", "2"]) == 1
    assert selected in capsys.readouterr().out
    assert original.read_bytes() == full
    focus = tmp_path / ".runs" / "demo-focus"
    payload = results(focus)
    assert payload["filtered"] == selected
    assert [(r["id"], r["trial"]) for r in payload["rows"]] == [(selected, 1), (selected, 2)]
    assert selected in (focus / "summary.md").read_text(encoding="utf-8")
    tests = ElementTree.parse(focus / "junit.xml").findall("testcase")
    assert len({case.attrib["name"] for case in tests}) == 2


class EvidenceReader(HTMLParser):
    """Read the embedded JSON as a browser would, including the script end boundary."""

    def __init__(self):
        super().__init__()
        self.recording = False
        self.data = ""

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script":
            assert "src" not in attributes
            self.recording = attributes.get("type") == "application/json"
        if tag == "link":
            assert attributes.get("rel") != "stylesheet"

    def handle_data(self, data):
        if self.recording:
            self.data += data

    def handle_endtag(self, tag):
        if tag == "script":
            self.recording = False


def test_values_are_opt_in_and_html_and_junit_preserve_evidence(tmp_path, capsys):
    value = "synthetic-customer-029 </script><p>unexpected markup</p>"
    suite = tmp_path / "local case.py"
    suite.write_text(
        f"""from rolloutbench import Case, World
value = {value!r}

def setup():
    state = {{}}
    def write(label):
        state[label] = True
        return label
    return World(writes={{"save": write}}, snapshot=lambda: state)

def candidate(request, tools):
    return tools["save"](label=request)

CASES = [Case("receipt", setup, request=value, expected={{value: False}},
              checks={{"One < two & more\\x01": lambda state, output: False}})]
""",
        encoding="utf-8",
    )
    directory = tmp_path / "evidence"
    args = ["check", str(suite), "--out", str(directory), "--only", "receipt::clean"]
    assert main(args) == 1
    assert results(directory)["values"] is False
    for path in directory.iterdir():
        assert "synthetic-customer-029" not in path.read_text(encoding="utf-8")
    assert main([*args, "--include-values"]) == 1
    assert "synthetic-customer-029" not in capsys.readouterr().out
    full = results(directory)
    assert full["values"] is True and full["rows"][0]["candidate"]["output"] == value
    html = (directory / "report.html").read_text(encoding="utf-8")
    assert "<p>unexpected markup</p>" not in html
    reader = EvidenceReader()
    reader.feed(html)
    reader.close()
    assert json.loads(reader.data) == full
    failure = ElementTree.parse(directory / "junit.xml").find("testcase/failure")
    assert failure is not None and "One < two & more" in failure.attrib["message"]
