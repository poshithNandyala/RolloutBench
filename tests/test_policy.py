"""Release checks against quiet test shrinkage, missing segments and noisy agents."""

import json
from xml.etree import ElementTree as ET

import pytest

from rolloutbench import SuiteError, evaluate
from rolloutbench.cli import main
from rolloutbench.journal import read_run
from rolloutbench.metrics import summarize, validate_gates


@pytest.fixture
def starter(tmp_path):
    path = tmp_path / "desk"
    assert main(["new", str(path)]) == 0
    return path


def test_approved_full_suite_cannot_be_replaced_by_passing_subset(starter):
    config = starter / "bench.toml"
    assert evaluate(config, only="return-day-30").ok
    assert not evaluate(config).ok
    assert main(["lock", str(config)]) == 0
    lock = starter / "bench.lock.json"
    assert main(["lock", str(config)]) == 2
    assert main(["run", str(config), "--only", "return-day-30", "--lock", str(lock)]) == 2
    with pytest.raises(SuiteError):
        evaluate(config, only="return-day-30", lock=lock)
    assert not evaluate(config, lock=lock).ok
    assert evaluate(starter / "fixed.toml", lock=lock).ok
    out = starter / "ci"
    assert main(["run", str(config), "--lock", str(lock), "--no-html", "--out", str(out)]) == 1
    assert not list(out.rglob("*.html"))
    assert not read_run(next(out.rglob("results.json")))["summary"]["ok"]
    with config.open("a", encoding="utf8") as f:
        f.write("\nmin_cases = 1\n")
    assert main(["run", str(config), "--lock", str(lock), "--dry-run"]) == 2
    assert main(["run", str(config), "--open", "--no-html"]) == 2


def test_critical_section_blocks_a_globally_tolerated_release(starter):
    project = starter / "bench.toml"
    base = project.read_text(encoding="utf8").split("[gates]")[0]
    base += "[gates]\nmax_regressions=3\nmin_pass_rate=0.75\n"
    project.write_text(base, encoding="utf8")
    assert evaluate(project).ok
    project.write_text(base + "[gates.slices.permissions]\nmin_pass_rate=1.0\n", encoding="utf8")
    report = evaluate(project)
    assert not report.ok
    with pytest.raises(AssertionError, match="permissions"):
        report.assert_passed()
    html = report.write(starter / "archive")
    assert "permissions / min_pass_rate" in html.with_name("summary.md").read_text(encoding="utf8")
    failure = ET.parse(html.with_name("junit.xml")).find(".//failure")
    assert "guest-email" in failure.text and "pending-charge" not in failure.text
    assert not read_run(html.parent)["summary"]["ok"]
    data = json.loads(html.with_name("results.json").read_text(encoding="utf8"))
    # Of the two permission cases, lost-device passes and guest-email fails.
    assert data["summary"]["gates"][-1]["actual"] == 0.5


def test_missing_slice_and_repeat_count_cannot_inflate_coverage(starter):
    project = starter / "fixed.toml"
    with project.open("a", encoding="utf8") as file:
        file.write("\nmin_cases=13\n[gates.slices.unknown]\nmax_regressions=0\n")
    report = evaluate(project, repeat=2)
    assert report.summary["total"] == 24
    assert [g["actual"] for g in report.summary["gates"] if not g["passed"]] == [12, None]


def test_loss_of_a_second_check_in_an_already_failing_case():
    def side(passed):
        return {
            "passed": False,
            "score": 0.5 if passed else 0.0,
            "checks": [{"name": "amount", "passed": passed}],
            "latency_ms": 0.0,
            "cost_usd": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }

    rows = [
        {
            "id": "a",
            "change": "persistent",
            "tags": ["payment"],
            "baseline": side(True),
            "candidate": side(False),
        }
    ]
    s = summarize(
        rows,
        validate_gates({"min_pass_rate": 0, "slices": {"payment": {"max_new_check_failures": 0}}}),
    )
    assert s["regressions"] == 0
    assert s["gates"][-1]["actual"] == 1 and not s["ok"]


def test_min_consistency_counts_cases_not_trials(starter):
    rows = evaluate(starter / "fixed.toml", repeat=2).data["rows"]
    rows[0]["candidate"]["passed"] = False
    rows[0]["change"] = "regression"
    s = summarize(
        rows, validate_gates({"min_pass_rate": 0.95, "max_regressions": 1, "min_consistency": 0.95})
    )
    assert [g["name"] for g in s["gates"] if not g["passed"]] == ["min_consistency"]


@pytest.mark.parametrize(
    "cfg",
    [
        {"min_cases": 0},
        {"slices": {}},
        {"slices": {"": {}}},
        {"slices": {"tag": {"max_typo": 5}}},
        {"max_new_check_failures": 0.5},
    ],
)
def test_invalid_policies(cfg):
    with pytest.raises(SuiteError):
        validate_gates(cfg)
