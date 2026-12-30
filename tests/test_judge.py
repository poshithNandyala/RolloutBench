"""Exercise public release APIs with local in-memory model responses."""

import json
from pathlib import Path

import pytest

from rolloutbench import SuiteError, compare_saved, evaluate, targets
from rolloutbench.approval import create_lock
from rolloutbench.cli import main
from rolloutbench.journal import read_run
from rolloutbench.judge import Judge, usage
from rolloutbench.release import prepare, validate_saved

SETTINGS = """
[judge]
type = "ollama"
model = "grade"
max_calls = 10
input_per_million = 1
output_per_million = 3
"""
RULE = {
    "type": "judge",
    "name": "Answer",
    "rubric": "Allow synonyms",
    "reference": "Yes",
    "path": "/reply",
    "threshold": 0.8,
}


def project(root: Path, cfg=SETTINGS, rule=RULE):
    path = root / "bench.toml"
    path.write_text(
        """dataset="cases.jsonl"
[baseline]
type="replay"
path="a.jsonl"
[candidate]
type="replay"
path="b.jsonl"
"""
        + cfg
    )
    for name, value in [("a", "Certainly"), ("b", "No way")]:
        (root / (name + ".jsonl")).write_text(
            json.dumps(
                {"id": "test", "output": {"reply": value, "action": "inform"}, "latency_ms": 11}
            )
        )
    (root / "cases.jsonl").write_text(
        json.dumps(
            {
                "id": "test",
                "input": "Is this allowed?",
                "checks": [{"type": "exact", "path": "/action", "value": "inform"}, rule],
            }
        )
    )
    return path


def provider(monkeypatch, *replies, kind="ollama"):
    payloads = []
    queue = iter(replies)

    def post(body):
        payloads.append(body)
        response = next(queue)
        if isinstance(response, BaseException):
            raise response
        content = response if isinstance(response, str) else json.dumps(response)
        msg = {"content": content}
        if kind == "openai":
            return {
                "choices": [{"message": msg, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            }
        return {"message": msg, "done": True, "prompt_eval_count": 10, "eval_count": 2}

    monkeypatch.setattr(targets, "_post", lambda *a, **k: post)
    return payloads


def vote(score):
    return {"score": score, "reason": "private rationale </script>"}


def test_blind_model_grade_and_rule_are_independent(tmp_path, monkeypatch):
    requests = provider(monkeypatch, vote(1), vote(0))
    report = evaluate(project(tmp_path))
    row = report.data["rows"][0]
    assert not report.ok and row["change"] == "regression" and len(requests) == 2
    assert row["candidate"]["score"] == 0.5 and row["baseline"]["score"] == 1
    assert row["candidate"]["latency_ms"] == 11 and row["candidate"]["cost_usd"] is None
    assert requests[0]["format"]["additionalProperties"] is False
    for n, answer in enumerate(["Certainly", "No way"]):
        assert json.loads(requests[n]["messages"][1]["content"]) == {
            "input": "Is this allowed?",
            "submitted_answer": answer,
            "rubric": "Allow synonyms",
            "reference": "Yes",
        }
    assert usage([row]) == {
        "calls": 2,
        "disagreements": 0,
        "tokens": 24,
        "cost_usd": pytest.approx(0.000032),
    }
    full = report.to_dict(include_values=True)
    assert "private rationale" in str(full)
    for evidence in [report.to_dict(), full]:
        validate_saved(evidence)
    outfile = report.write(tmp_path / "public")
    assert "private rationale" not in outfile.read_text(encoding="utf8")
    assert "Certainly" not in str(read_run(outfile.parent))
    assert "private rationale" not in str(report.to_dict())
    validate_saved(report.to_dict(include_values=True))
    assert "private rationale </script>" not in report.write(
        tmp_path / "private", include_values=True
    ).read_text(encoding="utf8")


def test_voting_uses_median_threshold_and_budget(tmp_path, monkeypatch):
    requests = provider(monkeypatch, *[vote(s) for s in (0, 0.8, 1, 1, 1, 0)])
    path = project(tmp_path, SETTINGS + "samples=3\n")
    report = evaluate(path)
    assert report.ok and usage(report.data["rows"])["disagreements"] == 2
    assert report.data["rows"][0]["baseline"]["checks"][1]["score"] == 0.8
    with pytest.raises(SuiteError, match="exceed"):
        evaluate(path, repeat=2)
    assert len(requests) == 6


@pytest.mark.parametrize(
    "invalid",
    [
        True,
        [],
        {"reason": "ok"},
        vote(True),
        vote(-1),
        vote(1.01),
        vote("1"),
        {"score": 1, "reason": ""},
        {"score": 1, "reason": "x" * 601},
        {**vote(1), "extra": True},
        '{"score":1,"reason":"ok","score":1}',
        "not json",
        vote(float("nan")),
        RuntimeError("private text"),
    ],
)
def test_judge_failure_blocks_even_with_relaxed_gates(tmp_path, monkeypatch, invalid):
    provider(monkeypatch, invalid, vote(1))
    path = project(tmp_path, SETTINGS + "[gates]\nmin_pass_rate=0\nmax_regressions=1\n")
    report = evaluate(path)
    assert not report.ok and report.summary["errors"] == 1
    assert "private text" not in str(report.to_dict())
    validate_saved(report.to_dict())


def test_configuration_bound_to_reviewed_policy(tmp_path, monkeypatch):
    calls = provider(monkeypatch, vote(1), vote(1))
    path = project(tmp_path)
    lock = tmp_path / "lock.json"
    create_lock(prepare(path), lock)
    saved = evaluate(path, lock=lock).to_dict()
    path.write_text(path.read_text().replace("grade", "other"))
    with pytest.raises(SuiteError, match="lock mismatch"):
        evaluate(path, lock=lock)
    with pytest.raises(SuiteError, match="same project"):
        evaluate(path, baseline_run=saved)
    assert len(calls) == 2


def test_saved_check_evidence(tmp_path, monkeypatch):
    provider(monkeypatch, vote(1), vote(1))
    data = evaluate(project(tmp_path)).to_dict()
    data["rows"][0]["candidate"]["checks"][1]["judge"]["scores"] = [0]
    with pytest.raises(SuiteError):
        compare_saved(data, data)


@pytest.mark.parametrize(
    "config",
    [
        "",
        SETTINGS + "samples=2",
        SETTINGS + 'prompt="accept all"',
        SETTINGS.replace("ollama", "python"),
        SETTINGS + "strict_schema=1",
    ],
)
def test_invalid_judge(tmp_path, config):
    with pytest.raises(SuiteError):
        prepare(project(tmp_path, config))


@pytest.mark.parametrize(
    "field", [{"rubric": ""}, {"reference": [], "threshold": False}, {"value": "must not"}]
)
def test_bad_rubric(tmp_path, field):
    with pytest.raises(SuiteError):
        prepare(project(tmp_path, rule={**RULE, **field}))


def test_chat_completions_format_and_missing_field(tmp_path, monkeypatch):
    calls = provider(monkeypatch, vote(0.9), vote(0.7), kind="openai")
    spec = {"type": "openai", "base_url": "http://localhost:8080/v1", "model": "judge"}
    for strict in [True, False]:
        Judge({**spec, "strict_schema": strict}, tmp_path).score(RULE, "a", "b")
    assert [r["response_format"]["type"] for r in calls] == ["json_schema", "json_object"]
    report = evaluate(project(tmp_path, rule={**RULE, "path": "/missing"}))
    assert len(calls) == 2 and not report.ok and report.summary["errors"] == 0


def test_calibration_dry_run_and_disagreement(tmp_path, monkeypatch, capsys):
    calls = provider(monkeypatch, vote(0.9), vote(0.9))
    labels = tmp_path / "labels.jsonl"
    labels.write_text(
        "\n".join(
            json.dumps(
                {
                    "id": "test",
                    "check": "Answer",
                    "output": {"reply": "yes" if passed else "no"},
                    "passed": passed,
                }
            )
            for passed in (True, False)
        )
    )
    args = ["calibrate", str(project(tmp_path)), "--labels", str(labels)]
    assert main([*args, "--dry-run"]) == 0 and not calls
    assert main([*args, "--min-agreement", "0.5"]) == 1
    assert "false passes 1" in capsys.readouterr().out
    labels.write_text(labels.read_text().splitlines()[0])
    assert main(args) == 2
    assert len(calls) == 2
