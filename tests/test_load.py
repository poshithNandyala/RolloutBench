"""Staging profiles use only a private, local Python adapter in these tests."""

import json
from typing import Any

import pytest

from rolloutbench import SuiteError
from rolloutbench.approval import create_lock
from rolloutbench.cli import main
from rolloutbench.load import _Observation, _stats, _windows, profile
from rolloutbench.release import prepare


@pytest.fixture
def project(tmp_path):
    path = tmp_path / "bench.toml"
    path.write_text(
        """project = "support"
dataset = "cases.jsonl"
[baseline]
type = "replay"
path = "base.jsonl"
[candidate]
type = "python"
path = "agent.py"
""",
        encoding="utf-8",
    )
    (tmp_path / "cases.jsonl").write_text(
        '{"id":"one","input":["private request"],"expected":"private answer"}\n'
        '{"id":"two","input":[],"expected":"private answer"}\n',
        encoding="utf-8",
    )
    (tmp_path / "base.jsonl").write_text(
        '{"id":"one","output":"ok"}\n{"id":"two","output":"ok"}\n', encoding="utf-8"
    )
    (tmp_path / "agent.py").write_text(
        "from pathlib import Path\n"
        "Path(__file__).with_suffix('.loaded').touch()\n"
        "def run(request, *, case_id):\n"
        "    with Path(__file__).with_suffix('.calls').open('a') as f: f.write(case_id + ' ')\n"
        "    return {'output': 'private response', 'cost_usd': 0.01}\n",
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    "settings",
    [
        {"allow_live": False},
        {"allow_live": 1},
        {"requests": 0},
        {"requests": True},
        {"requests": 501},
        {"concurrency": 0},
        {"concurrency": 9},
        {"concurrency": False},
        {"max_rps": 0},
        {"max_rps": 21},
        {"max_seconds": 601},
        {"max_seconds": 0},
        {"max_error_rate": 1.01},
        {"min_success_rps": -1},
        {"max_p95_ms": float("nan")},
        {"max_cost_usd": -1},
    ],
)
def test_limits_are_enforced_before_importing_code(project, settings):
    options: dict[str, Any] = {"allow_live": True, "requests": 12, "concurrency": 1, **settings}
    with pytest.raises(SuiteError):
        profile(project, **options)
    assert not project.with_name("agent.loaded").exists()


def test_replay_is_never_reported_as_live_timing(project):
    text = (
        project.read_text(encoding="utf-8")
        .replace('"python"', '"replay"')
        .replace('"agent.py"', '"base.jsonl"')
    )
    project.write_text(text, encoding="utf-8")
    with pytest.raises(SuiteError, match="Replay"):
        profile(project, allow_live=True, requests=1, concurrency=1)


def test_candidate_only_cycles_inputs_and_never_exposes_answers(project):
    result = profile(project, requests=3, concurrency=1, allow_live=True, max_rps=20)
    stats = result["summary"]
    assert result["ok"] and stats["successes"] == 3 and stats["errors"] == 0
    assert stats["seconds"] >= 0.09  # Two paced intervals of 50 ms.
    assert stats["rps"] == stats["success_rps"] == 3 / stats["seconds"]
    assert stats["cost_usd"] == 0.03 and stats["cost_observations"] == 3
    assert project.with_name("agent.calls").read_text().split() == ["one", "two", "one"]
    assert "private" not in json.dumps(result)
    assert sum(window["completed"] for window in result["windows"]) == 3


def test_concurrent_workers_overlap_but_do_not_share_mutable_inputs(project):
    project.with_name("agent.py").write_text(
        "from threading import Barrier\n"
        "barrier = Barrier(2, timeout=5)\n"
        "def run(request):\n"
        "    barrier.wait()\n"
        "    assert 'changed' not in request\n"
        "    request.append('changed')\n"
        "    return 'done'\n",
        encoding="utf-8",
    )
    result = profile(project, requests=4, concurrency=2, allow_live=True, max_rps=20)
    assert result["ok"] and result["summary"]["successes"] == 4
    assert result["summary"]["seconds"] >= 0.14  # The pace is shared across workers.


def test_over_budget_cannot_pass_on_a_partial_sample(project):
    result = profile(
        project, requests=5, concurrency=1, allow_live=True, max_cost_usd=0.02, max_rps=20
    )
    assert not result["ok"]
    assert result["summary"]["completed"] == 2
    assert result["summary"]["cost_usd"] == 0.02
    assert any(g["name"] == "min_completed" and not g["passed"] for g in result["gates"])


def test_missing_cost_fails_closed_without_more_admissions(project):
    project.with_name("agent.py").write_text("def run(request): return True", encoding="utf-8")
    result = profile(project, requests=5, concurrency=1, allow_live=True, max_cost_usd=0.5)
    assert not result["ok"]
    assert result["summary"]["completed"] == 1
    assert result["summary"]["cost_usd"] is None
    assert any(g["name"] == "max_cost_usd" and not g["passed"] for g in result["gates"])


def test_deadline_blocks_new_starts_without_waiting_for_the_next_slot(project):
    result = profile(
        project, requests=4, concurrency=2, max_seconds=3, allow_live=True, max_rps=0.2
    )
    assert not result["ok"]
    assert result["summary"]["completed"] == 1


def test_errors_get_no_automatic_retry_and_no_payload_in_report(project):
    project.with_name("agent.py").write_text(
        "def run(value, *, case_id):\n"
        "    if case_id == 'two': raise RuntimeError('private details')\n"
        "    return 'ok'\n",
        encoding="utf-8",
    )
    report = profile(project, requests=2, concurrency=1, allow_live=True, max_rps=20)
    assert not report["ok"]
    assert report["summary"]["error_rate"] == 0.5
    assert report["summary"]["rps"] == 2 * report["summary"]["success_rps"]
    assert "private" not in json.dumps(report)


def test_windows_and_nearest_rank_include_slow_errors():
    observations = [
        _Observation(0.0, 0.125, True, None),
        _Observation(0.0, 0.25, True, None),
        _Observation(0.25, 0.5, True, None),
        _Observation(0.5, 2.5, False, None),
    ]
    summary = _stats(observations, 2.5)
    assert summary["p50_ms"] == 250 and summary["p95_ms"] == summary["p99_ms"] == 2000
    first, last = _windows(observations, 2.5)
    assert first["offset_s"] == 0 and first["successes"] == 3
    assert last["offset_s"] == 2 and last["seconds"] == 0.5 and last["error_rate"] == 1


def test_lock_rejection_precedes_candidate_requests(project, tmp_path):
    lock = tmp_path / "approved.lock"
    create_lock(prepare(project), lock)
    with project.open("a", encoding="utf-8") as f:
        f.write("\n[gates]\nmax_regressions = 5\n")
    with pytest.raises(SuiteError, match="thresholds"):
        profile(project, requests=1, concurrency=1, allow_live=True, lock=lock)
    assert not project.with_name("agent.calls").exists()


def test_reject_abbreviated_live_opt_in():
    with pytest.raises(SystemExit) as stop:
        main(["load", "--requests", "1", "--concurrency", "1", "--allow"])
    assert stop.value.code == 2


def test_cli_budget_exit_codes_and_new_file_only(project, tmp_path):
    args = ["load", str(project), "--requests", "1", "--concurrency", "1"]
    assert main(args) == 2
    assert main([*args, "--allow-live"]) == 0
    output = tmp_path / "perf.json"
    assert main([*args, "--allow-live", "--min-success-rps", "1e50", "--out", str(output)]) == 1
    data = output.read_bytes()
    assert not json.loads(data)["ok"]
    assert main([*args, "--allow-live", "--out", str(output)]) == 2
    assert output.read_bytes() == data
    assert project.with_name("agent.calls").read_text().split() == ["one", "one"]
