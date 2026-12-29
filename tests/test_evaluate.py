"""Public release API tests using local files and disposable adapters only."""

import json
import sys

import pytest

from rolloutbench import SuiteError
from rolloutbench.release import ReleaseReport, compare_saved, evaluate

BASELINE = 'type = "replay"\npath = "old.jsonl"'
CANDIDATE = 'type = "replay"\npath = "new.jsonl"'
PYTHON = 'type = "python"\npath = "agent.py"'


def replay(path, *records):
    path.write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")


def project(root, *, baseline=BASELINE, candidate=CANDIDATE):
    data = [
        {"id": "sale", "input": {"events": []}, "tags": ["positive"], "expected": "sale"},
        {"id": "return", "input": {"events": []}, "tags": ["refund"], "expected": "return"},
    ]
    (root / "cases.json").write_text(json.dumps(data), encoding="utf-8")
    for name in ("old.jsonl", "new.jsonl"):
        # Deliberately reverse the dataset order. Pairing is by case ID.
        replay(root / name, {"id": "return", "output": "return"}, {"id": "sale", "output": "sale"})
    path = root / "release.toml"
    path.write_text(
        'project = "checkout"\ndataset = "cases.json"\n'
        f'[baseline]\nname = "v1"\n{baseline}\n'
        f'[candidate]\nname = "v2"\n{candidate}\n',
        encoding="utf-8",
    )
    return path


def test_report_from_outside_project_omits_values_and_is_independent(tmp_path, monkeypatch):
    root = tmp_path / "team project"
    root.mkdir()
    path = project(root)
    monkeypatch.chdir(tmp_path)
    replay(
        root / "new.jsonl",
        {"id": "sale", "output": "private-company-response"},
        {"id": "return", "output": "return"},
    )
    report = evaluate(str(path))
    assert isinstance(report, ReleaseReport)
    assert not report.ok
    assert report.summary["regressions"] == 1
    with pytest.raises(AssertionError, match="max_regressions"):
        report.assert_passed()
    public = report.to_dict()
    assert "private-company-response" not in json.dumps(public)
    for row in public["rows"]:
        assert not {"input", "expected"} & row.keys()
        assert all("output" not in row[side] for side in ("baseline", "candidate"))
    detailed = report.to_dict(include_values=True)
    assert detailed["rows"][0]["candidate"]["output"] == "private-company-response"
    detailed["rows"][0]["input"]["events"].append("touched")
    public["summary"]["regressions"] = 42
    assert report.data["rows"][0]["input"]["events"] == []
    assert report.summary["regressions"] == 1


def test_parallel_repeated_pairs_have_fresh_inputs_and_stable_order(tmp_path):
    path = project(tmp_path, candidate=PYTHON)
    (tmp_path / "agent.py").write_text(
        "from threading import Barrier\n"
        "barrier = Barrier(2, timeout=5)\n"
        "def run(value, *, case_id):\n"
        "    barrier.wait()\n"
        "    value['events'].append(case_id)\n"
        "    return case_id if len(value['events']) == 1 else 'shared input'\n",
        encoding="utf-8",
    )
    report = evaluate(path, jobs=2, repeat=2)
    report.assert_passed()
    assert report.ok
    assert report.summary["total"] == 4
    rows = report.to_dict(include_values=True)["rows"]
    assert [(row["id"], row["trial"]) for row in rows] == [
        ("sale", 1),
        ("sale", 2),
        ("return", 1),
        ("return", 2),
    ]
    assert all(r["input"]["events"] == [] for r in rows)
    assert all(r["baseline"]["output"] == r["candidate"]["output"] == r["id"] for r in rows)


def test_filters_take_intersection_and_validate_replay_coverage_for_selection(tmp_path):
    path = project(tmp_path)
    replay(tmp_path / "new.jsonl", {"id": "return", "output": "return"})
    subset = evaluate(path, tag="refund", only="return", repeat=3)
    assert subset.ok and subset.summary["cases"] == 1 and subset.summary["total"] == 3
    assert all(r["id"] == "return" and r["tags"] == ["refund"] for r in subset.data["rows"])
    assert subset.data["scope"]
    with pytest.raises(SuiteError):
        evaluate(path, tag="positive", only="return")
    with pytest.raises(SuiteError):
        evaluate(path)


@pytest.mark.parametrize(
    "options",
    [
        {"repeat": True},
        {"repeat": 0},
        {"repeat": 10001},
        {"jobs": False},
        {"jobs": 0},
        {"jobs": 65},
    ],
)
def test_bad_execution_settings_are_configuration_errors(tmp_path, options):
    with pytest.raises(SuiteError):
        evaluate(project(tmp_path), **options)


def test_invalid_unselected_row_still_blocks_preflight(tmp_path):
    path = project(tmp_path, candidate=PYTHON)
    # A module-level marker would reveal that the target was loaded too soon.
    (tmp_path / "agent.py").write_text(
        "from pathlib import Path\nPath(__file__).with_suffix('.called').touch()\n"
        "def run(value): return value\n",
        encoding="utf-8",
    )
    dataset = tmp_path / "cases.json"
    rows = json.loads(dataset.read_text(encoding="utf-8"))
    rows[1]["checks"] = [{"type": "contains", "value": ""}]
    dataset.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(SuiteError):
        evaluate(path, only="sale")
    assert not (tmp_path / "agent.called").exists()


@pytest.mark.parametrize(
    "bad",
    [
        '{"id":"sale","output":"wrong","output":"sale"}',
        '{"id":"sale","output":{"status":1,"status":2}}',
        '{"id":"sale","output":"sale"}\n{"id":"sale","output":"wrong"}',
        '{"id":"sale","output":"sale","latency_ms":-1}',
        '{"id":"sale","output":"sale","input_tokens":true}',
        '{"id":"sale","output":"sale","output_tokens":0.5}',
        '{"id":"sale","output":"sale","cost_usd":-1}',
        '{"id":"sale","output":"sale","cost_usd":1e999}',
        '{"id":"sale","output":"sale","cost":2}',
        '{"id":"sale"}',
        "[]",
        '{"id":"sale",',
    ],
)
def test_invalid_replay_never_invokes_other_side(tmp_path, bad):
    path = project(tmp_path, baseline=PYTHON)
    (tmp_path / "agent.py").write_text(
        "from pathlib import Path\n"
        "def run(value):\n"
        "    Path(__file__).with_suffix('.called').touch()\n"
        "    return 'sale'\n",
        encoding="utf-8",
    )
    (tmp_path / "new.jsonl").write_text(bad + "\n", encoding="utf-8")
    with pytest.raises(SuiteError):
        evaluate(path, only="sale")
    assert not (tmp_path / "agent.called").exists()


def test_target_failure_is_redacted_and_cannot_be_reused_as_a_baseline(tmp_path):
    path = project(tmp_path, candidate=PYTHON)
    (tmp_path / "agent.py").write_text(
        "def run(value, *, case_id):\n"
        "    if case_id == 'sale': raise RuntimeError('private-target-message')\n"
        "    return case_id\n",
        encoding="utf-8",
    )
    report = evaluate(path)
    assert not report.ok and report.summary["errors"] == 1
    assert [r["change"] for r in report.data["rows"]] == ["error", "stable"]
    assert "private-target-message" not in json.dumps(report.to_dict(include_values=True))
    with pytest.raises(SuiteError):
        evaluate(path, baseline_run=report.to_dict())
    with pytest.raises(SuiteError):
        compare_saved(report.to_dict(), report.to_dict())


def test_trusted_load_error_restores_sys_path_without_leaking_payload(tmp_path):
    path = project(tmp_path, candidate=PYTHON)
    (tmp_path / "agent.py").write_text(
        "raise SystemExit('sensitive import text')", encoding="utf-8"
    )
    original_path = list(sys.path)
    with pytest.raises(SuiteError) as caught:
        evaluate(path)
    assert sys.path == original_path
    assert "sensitive import text" not in str(caught.value)


def test_saved_candidate_becomes_baseline_without_loading_original_target(tmp_path):
    path = project(tmp_path)
    replay(
        tmp_path / "new.jsonl",
        {"id": "sale", "output": "wrong"},
        {"id": "return", "output": "return"},
    )
    saved = evaluate(path, repeat=2).to_dict()
    saved["rows"].reverse()
    # Reusing the redacted run should work even if v1 is gone.
    (tmp_path / "old.jsonl").unlink()
    replay(
        tmp_path / "new.jsonl",
        {"id": "sale", "output": "sale"},
        {"id": "return", "output": "return"},
    )
    repaired = evaluate(path, repeat=2, baseline_run=saved)
    assert repaired.ok
    assert repaired.data["baseline_run"] == saved["id"]
    assert repaired.data["baseline"] == saved["candidate"]
    assert repaired.data["candidate"]["revision"] != saved["candidate"]["revision"]
    assert [r["change"] for r in repaired.data["rows"]] == ["fix", "fix", "stable", "stable"]
    again = compare_saved(saved, repaired.to_dict())
    assert again.summary == repaired.summary
    assert again.data["candidate_run"] == repaired.data["id"]
    assert again.data["jobs"] == 0
    assert "output" not in again.data["rows"][0]["baseline"]


def test_comparison_joins_trials_by_id_not_list_position_and_uses_current_gates(tmp_path):
    path = project(tmp_path, candidate=PYTHON)
    source = tmp_path / "agent.py"
    source.write_text(
        "calls = 0\n"
        "def run(value, *, case_id):\n"
        "    global calls\n"
        "    calls += 1\n"
        "    return case_id if calls % 2 == 1 else 'wrong'\n",
        encoding="utf-8",
    )
    old = evaluate(path, repeat=2).to_dict()
    old["rows"].reverse()
    source.write_text("def run(value): return 'wrong'\n", encoding="utf-8")
    with path.open("a", encoding="utf-8") as file:
        file.write("\n[gates]\nmax_regressions = 2\nmin_pass_rate = 0.0\n")
    new = evaluate(path, repeat=2).to_dict()
    assert not new["summary"]["ok"]  # Original baseline was correct on all four trials.
    source.unlink()
    diff = compare_saved(old, new)
    assert diff.ok
    assert [r["change"] for r in diff.data["rows"]] == [
        "regression",
        "persistent",
        "regression",
        "persistent",
    ]
    assert new["summary"]["regressions"] == 4  # The comparison left its inputs intact.


@pytest.mark.parametrize(
    "field,value",
    [
        ("project", "another"),
        ("dataset_hash", "other"),
        ("schema", "unrecognized"),
        ("repeat", 2),
        ("repeat", True),
    ],
)
def test_incompatible_runs_are_rejected_on_either_side(tmp_path, field, value):
    path = project(tmp_path)
    run = evaluate(path).to_dict()
    malformed = {**run, field: value}
    with pytest.raises(SuiteError):
        compare_saved(run, malformed)
    with pytest.raises(SuiteError):
        compare_saved(malformed, run)
    with pytest.raises(SuiteError):
        evaluate(path, baseline_run=malformed)


def test_boolean_trial_cannot_impersonate_trial_one(tmp_path):
    path = project(tmp_path)
    saved = evaluate(path).to_dict()
    saved["rows"][0]["trial"] = True
    with pytest.raises(SuiteError):
        evaluate(path, baseline_run=saved)


@pytest.mark.parametrize("damage", ["duplicate", "missing", "unknown"])
def test_incomplete_saved_pairs_cannot_silently_shrink_the_denominator(tmp_path, damage):
    path = project(tmp_path)
    report = evaluate(path, repeat=2)
    good, broken = report.to_dict(), report.to_dict()
    rows = broken["rows"]
    if damage == "duplicate":
        rows[1] = rows[0]
    elif damage == "missing":
        rows.pop()
    else:
        rows[0]["id"] = "stale-case"
    with pytest.raises(SuiteError):
        compare_saved(broken, good)
    with pytest.raises(SuiteError):
        compare_saved(good, broken)
    with pytest.raises(SuiteError):
        evaluate(path, repeat=2, baseline_run=broken)


def test_grader_changes_invalidate_prior_baseline_even_with_identical_dataset_bytes(tmp_path):
    path = project(tmp_path)
    case = {
        "id": "sale",
        "input": "sale",
        "checks": [{"type": "python", "file": "grade.py", "function": "judge"}],
    }
    (tmp_path / "cases.json").write_text(json.dumps([case]), encoding="utf-8")
    grader = tmp_path / "grade.py"
    grader.write_text("def judge(output, case): return output == case['input']", encoding="utf-8")
    saved = evaluate(path).to_dict()
    assert saved["summary"]["ok"]
    grader.write_text("def judge(output, case): return output != case['input']", encoding="utf-8")
    with pytest.raises(SuiteError):
        evaluate(path, baseline_run=saved)
    with pytest.raises(SuiteError):
        compare_saved(saved, evaluate(path).to_dict())


def test_reuse_requires_same_selection_and_same_rubric(tmp_path):
    path = project(tmp_path)
    previous = evaluate(path).to_dict()
    with pytest.raises(SuiteError):
        evaluate(path, tag="refund", baseline_run=previous)
    dataset = tmp_path / "cases.json"
    rows = json.loads(dataset.read_text(encoding="utf-8"))
    rows[0]["expected"] = "different label"
    dataset.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(SuiteError):
        evaluate(path, baseline_run=previous)
