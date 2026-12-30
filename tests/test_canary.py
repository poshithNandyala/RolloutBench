"""Drive the actual CLI with strictly local hooks and a disposable event log."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from rolloutbench import canary
from rolloutbench.cli import main
from rolloutbench.release import compare_saved, evaluate

_HOOK = r"""
import json, sys
from pathlib import Path

data = json.load(sys.stdin)
phase = data["phase"]
assert sys.argv[1:] == [phase, "literal & $HOME"]
with open("events.jsonl", "a", encoding="utf-8") as out:
    print(json.dumps(data), file=out)
print("private-stderr", file=sys.stderr)
mode = json.loads(Path("fixture.json").read_text(encoding="utf-8"))
if phase in mode.get("fail", []):
    print("private-stdout")
    sys.exit(5)
if phase != "measure":
    print("private-stdout")
    sys.exit(0)

metrics = {k: data[k] for k in ("revision", "attempt_id", "window")}
metrics.update(samples=100, errors=1, p95_ms=250, internal="private-stdout")
if data["window"] == mode.get("window", 1):
    if "raw" in mode:
        print(mode["raw"])
        sys.exit(0)
    metrics.update(mode.get("metrics", {}))
print(json.dumps(metrics))
"""


@pytest.fixture
def release(tmp_path):
    files = {
        "bench.toml": """
project = "Routing"
dataset = "cases.jsonl"
[baseline]
type = "python"
path = "agent.py"
[candidate]
type = "python"
path = "agent.py"
""",
        "cases.jsonl": (
            '{"id":"one","input":"one","expected":"one","tags":["simple"]}\n'
            '{"id":"two","input":"two","expected":"two"}\n'
        ),
        "agent.py": "def run(request): return request\n",
        "hook.py": _HOOK,
        "fixture.json": "{}",
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    report = evaluate(tmp_path / "bench.toml")
    result = report.write(tmp_path / "runs", html=False)
    plan = tmp_path / "plan.toml"
    commands = "\n".join(
        f"{phase} = " + json.dumps([sys.executable, "-B", "hook.py", phase, "literal & $HOME"])
        for phase in ("start", "measure", "rollback", "promote")
    )
    plan.write_text(
        f"""
project = "Routing"
revision = "{report.data["candidate"]["revision"]}"
dataset_hash = "{report.data["dataset_hash"]}"
[policy]
windows = 2
interval_seconds = 0
timeout_seconds = 15
max_error_rate = 0.01
max_p95_ms = 250
min_samples = 100
[hooks]
{commands}
""",
        encoding="utf-8",
    )
    return plan, result


def _run(release, *, apply=True, **fixture):
    plan, result = release
    (plan.parent / "fixture.json").write_text(json.dumps(fixture), encoding="utf-8")
    argv = ["canary", str(plan), "--report", str(result)]
    return main([*argv, "--apply"] if apply else argv)


def _events(tmp_path):
    return [
        json.loads(line)
        for line in (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def _phases(tmp_path):
    return [e["phase"] for e in _events(tmp_path)]


def test_plan_is_inert_and_success_measures_every_window(release, tmp_path, capsys):
    plan, result = release
    original = result.read_bytes()
    assert _run((plan, result.parent), apply=False) == 0
    assert "No hooks ran" in capsys.readouterr().out
    assert not (tmp_path / "events.jsonl").exists()
    assert _run(release) == 0
    output = capsys.readouterr()
    assert "Promotion hook succeeded" in output.out
    assert "private-" not in output.out + output.err
    assert _phases(tmp_path) == ["start", "measure", "measure", "promote"]
    events = _events(tmp_path)
    assert [e["window"] for e in events] == [0, 1, 2, 0]
    assert len({e["attempt_id"] for e in events}) == 1
    for event in events:
        assert event["run_id"] == result.parent.name
        assert event["revision"] == json.loads(original)["candidate"]["revision"]
        assert "rows" not in event
    assert original == result.read_bytes()


def test_apply_must_be_explicit(release, tmp_path):
    plan, result = release
    with pytest.raises(SystemExit) as exc:
        main(["canary", str(plan), "--report", str(result), "--a"])
    assert exc.value.code == 2
    assert not (tmp_path / "events.jsonl").exists()


@pytest.mark.parametrize(
    ("fixture", "reason"),
    [
        ({"metrics": {"samples": 99}}, "insufficient samples"),
        ({"metrics": {"errors": 2}}, "error rate"),
        ({"metrics": {"p95_ms": 250.1}}, "latency"),
        ({"metrics": {"errors": True}}, "invalid"),
        ({"metrics": {"p95_ms": None}}, "invalid"),
        ({"metrics": {"window": True}}, "does not match"),
        ({"metrics": {"revision": "wrong"}}, "does not match"),
        ({"metrics": {"attempt_id": "old"}}, "does not match"),
        ({"raw": "private-stdout"}, "invalid measurement"),
        ({"raw": '{"samples":10,"samples":11}'}, "invalid measurement"),
        ({"raw": "x" * 65537}, "exceeded"),
        ({"fail": ["measure"]}, "measure returned a failure"),
    ],
    ids=[
        "small",
        "errors",
        "slow",
        "boolean",
        "missing",
        "bad-window",
        "wrong-revision",
        "stale",
        "not-json",
        "duplicate-key",
        "oversized",
        "command-failed",
    ],
)
def test_bad_measurement_stops_immediately(release, tmp_path, capsys, fixture, reason):
    assert _run(release, **fixture) == 1
    assert _phases(tmp_path) == ["start", "measure", "rollback"]
    output = capsys.readouterr()
    assert reason in output.err and "Rollback hook succeeded" in output.err
    assert "private-" not in output.err + output.out


def test_second_window_cannot_reuse_first_measurement(release, tmp_path):
    assert _run(release, window=2, metrics={"window": 1}) == 1
    assert _phases(tmp_path) == ["start", "measure", "measure", "rollback"]


@pytest.mark.parametrize("phase", ["start", "promote"])
def test_ambiguous_mutation_rolls_back(release, tmp_path, phase):
    assert _run(release, fail=[phase]) == 1
    assert _phases(tmp_path)[-2:] == [phase, "rollback"]


def test_failed_rollback_requires_manual_recovery(release, tmp_path, capsys):
    assert _run(release, fail=["start", "rollback"]) == 3
    assert _phases(tmp_path) == ["start", "rollback"]
    output = capsys.readouterr()
    assert "ROLLBACK FAILED" in output.err
    assert "private-" not in output.out + output.err


@pytest.mark.parametrize("failure", ["timeout", "interrupt"])
def test_timeout_and_interrupt_always_trigger_rollback(release, tmp_path, monkeypatch, failure):
    run = subprocess.run

    def stop_measurement(argv, **options):
        assert options["timeout"] == 15 and options["shell"] is False
        if "measure" in argv:
            if failure == "timeout":
                raise subprocess.TimeoutExpired("private-command", 15)
            raise KeyboardInterrupt
        return run(argv, **options)

    monkeypatch.setattr(canary.subprocess, "run", stop_measurement)
    assert _run(release) == 1
    assert _phases(tmp_path) == ["start", "rollback"]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("windows = 2", "windows = 0"),
        ("min_samples = 100", "min_samples = true"),
        ("timeout_seconds = 15", "timeout_seconds = inf"),
        ("max_error_rate = 0.01", "max_error_rate = 1.1"),
        ("max_p95_ms = 250", "max_p95_ms = nan"),
        ("interval_seconds = 0", "interval_seconds = -1"),
        ("rollback = ", "unknown = "),
        ('revision = "', 'revision = "wrong'),
        ('project = "Routing"', 'project = "other"'),
        ('dataset_hash = "', 'dataset_hash = "wrong'),
        (json.dumps(sys.executable), '"./does-not-exist-private-secret"'),
    ],
)
def test_invalid_plan_never_calls_hooks(release, tmp_path, before, after, capsys):
    plan, _ = release
    text = plan.read_text(encoding="utf-8")
    assert before in text
    plan.write_text(text.replace(before, after), encoding="utf-8")
    assert _run(release) == 2
    assert not (tmp_path / "events.jsonl").exists()
    assert "private-secret" not in capsys.readouterr().err


@pytest.mark.parametrize("kind", ["failed", "filtered", "diff", "broken", "replay"])
def test_requires_full_passing_live_release(release, tmp_path, kind):
    plan, result = release
    suite = tmp_path / "bench.toml"
    if kind == "broken":
        result.write_text("{}", encoding="utf-8")
    else:
        if kind == "failed":
            (tmp_path / "agent.py").write_text("def run(request): return 0\n", encoding="utf-8")
            report = evaluate(suite)
        elif kind == "filtered":
            report = evaluate(suite, tag="simple")
        elif kind == "diff":
            base = evaluate(suite).data
            report = compare_saved(base, base)
        else:
            report = evaluate(
                Path(__file__).parents[1] / "rolloutbench" / "assets" / "starter" / "fixed.toml"
            )
        data = json.loads(result.read_bytes())
        text = plan.read_text(encoding="utf-8").replace(data["project"], report.data["project"])
        for old, new in (
            (data["candidate"]["revision"], report.data["candidate"]["revision"]),
            (data["dataset_hash"], report.data["dataset_hash"]),
        ):
            text = text.replace(old, new)
        plan.write_text(text, encoding="utf-8")
        result = report.write(tmp_path / "runs", html=False)
    assert _run((plan, result)) == 2
    assert not (tmp_path / "events.jsonl").exists()
