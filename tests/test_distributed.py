"""Distributed correctness at the artifact boundary, using only local fixtures."""

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from rolloutbench import SuiteError, evaluate
from rolloutbench.approval import create_lock
from rolloutbench.distributed import main, merge_shards, register, run_shard
from rolloutbench.model import canonical
from rolloutbench.release import prepare, validate_saved


@pytest.fixture
def project(tmp_path):
    def write_lines(name, records):
        (tmp_path / name).write_text(
            "\n".join(json.dumps(record) for record in records), encoding="utf-8"
        )

    ids = ["order", "refund", "shipping", "other"]
    write_lines(
        "cases.jsonl",
        [
            {
                "id": key,
                "input": "private-request",
                "expected": "private-answer",
                "tags": ["billing"] if i < 2 else [],
            }
            for i, key in enumerate(ids)
        ],
    )
    old = [
        {"id": key, "output": "private-answer", "cost_usd": 0.02, "latency_ms": i + 1}
        for i, key in enumerate(ids)
    ]
    write_lines("base.jsonl", old)
    write_lines("new.jsonl", [*old[:1], {**old[1], "output": "private-mistake"}, *old[2:]])
    path = tmp_path / "bench.toml"
    path.write_text(
        """project = "store"
dataset = "cases.jsonl"
repeat = 2
[baseline]
type = "replay"
path = "base.jsonl"
[candidate]
type = "replay"
path = "new.jsonl"
[gates]
min_cases = 4
min_pass_rate = 0.75
max_regressions = 2
[gates.slices.billing]
min_cases = 2
min_pass_rate = 0.5
""",
        encoding="utf-8",
    )
    return path


def test_parallel_workers_have_no_verdict_and_recreate_the_serial_release(project, tmp_path):
    options: dict[str, Any] = {"run_id": "ci42", "total": 3}
    parts = tmp_path / "parts"
    # Deliberately finish out of order, with uneven partition sizes.
    for index in (1, 2, 0):
        path = run_shard(project, index=index, jobs=2, out=parts, **options)
        raw = path.read_text(encoding="utf-8")
        assert "private-" not in raw
        assert "summary" not in json.loads(raw)
    report = merge_shards(project, parts=parts, **options)
    serial = evaluate(project)
    assert report.ok and report.summary["regressions"] == 2
    assert report.summary == serial.summary
    assert report.data["rows"] == serial.to_dict()["rows"]
    validate_saved(report.to_dict())
    # The merged evidence is usable as a saved baseline, just like a local run.
    assert evaluate(project, baseline_run=report.to_dict()).summary["regressions"] == 0


def test_hmac_requires_identical_mode_and_key_on_every_worker(project, tmp_path, monkeypatch):
    options: dict[str, Any] = {"run_id": "nightly", "total": 1}
    parts = tmp_path / "parts"
    key = "RB_TEST_KEY"
    monkeypatch.delenv(key, raising=False)
    with pytest.raises(SuiteError):
        run_shard(project, index=0, key_env=key, out=parts, **options)
    monkeypatch.setenv(key, "a" * 32)
    file = run_shard(project, index=0, key_env=key, out=parts, **options)
    assert "a" * 32 not in file.read_text(encoding="utf-8")
    assert merge_shards(project, parts=parts, key_env=key, **options).ok
    with pytest.raises(SuiteError):
        merge_shards(project, parts=parts, **options)
    monkeypatch.setenv(key, "b" * 32)
    with pytest.raises(SuiteError):
        merge_shards(project, parts=parts, key_env=key, **options)
    plain = tmp_path / "plain"
    run_shard(project, index=0, out=plain, **options)
    with pytest.raises(SuiteError):
        merge_shards(project, parts=plain, key_env=key, **options)


def test_lock_and_worker_identity_are_both_enforced(project, tmp_path):
    lock = tmp_path / "approved.lock"
    create_lock(prepare(project), lock)
    parts = tmp_path / "parts"
    options: dict[str, Any] = {"run_id": "batch", "total": 1}
    run_shard(project, index=0, out=parts, lock=lock, **options)
    assert merge_shards(project, parts=parts, lock=lock, **options).ok
    with pytest.raises(SuiteError):
        merge_shards(project, parts=parts, **options)
    with pytest.raises(SuiteError):
        merge_shards(project, parts=parts, lock=lock, total=1, run_id="later")
    # A lock allows candidate updates, but one distributed batch cannot mix revisions.
    with (tmp_path / "new.jsonl").open("a", encoding="utf-8") as f:
        f.write("\n")
    with pytest.raises(SuiteError, match="Invalid shard"):
        merge_shards(project, parts=parts, lock=lock, **options)
    with pytest.raises(SuiteError, match="repeat"):
        run_shard(project, index=0, out=tmp_path / "other", repeat=3, lock=lock, **options)


def test_complete_and_unique_file_set_required(project, tmp_path):
    parts = tmp_path / "parts"
    options: dict[str, Any] = {"run_id": "matrix", "total": 2}
    first = run_shard(project, index=0, out=parts, **options)
    with pytest.raises(SuiteError):
        merge_shards(project, parts=parts, **options)
    second = run_shard(project, index=1, out=parts, **options)
    second.write_bytes(first.read_bytes())
    with pytest.raises(SuiteError):
        merge_shards(project, parts=parts, **options)
    (parts / "extra.json").write_bytes(first.read_bytes())
    with pytest.raises(SuiteError, match="exactly"):
        merge_shards(project, parts=parts, **options)


@pytest.mark.parametrize(
    "damage",
    [
        "case id",
        "boolean trial",
        "dropped trial",
        "duplicate trial",
        "score",
        "changed weight",
        "invented check",
        "partial binary credit",
        "raw field",
        "policy",
        "checksum",
    ],
)
def test_malformed_parts_fail_even_when_reencoded(project, tmp_path, damage):
    parts = tmp_path / "parts"
    options: dict[str, Any] = {"run_id": "matrix", "total": 1}
    file = run_shard(project, index=0, out=parts, **options)
    data = json.loads(file.read_text(encoding="utf-8"))
    del data["checksum"]
    row = data["rows"][0]
    side = row["candidate"]
    if damage == "case id":
        row["id"] = "different"
    elif damage == "boolean trial":
        row["trial"] = True
    elif damage == "dropped trial":
        data["rows"].pop()
    elif damage == "duplicate trial":
        data["rows"][1] = row
    elif damage == "score":
        side["score"] = 0.3
    elif damage == "changed weight":
        side["checks"][0]["weight"] = 5.0
    elif damage == "invented check":
        side["checks"][0]["name"] = "unrecognized"
    elif damage == "partial binary credit":
        side["passed"] = side["checks"][0]["passed"] = False
        side["score"] = side["checks"][0]["score"] = 0.3
    elif damage == "raw field":
        side["output"] = "private"
    elif damage == "policy":
        data["identity"]["thresholds"]["min_cases"] = 1
    data["checksum"] = "sha256:" + hashlib.sha256(canonical(data).encode()).hexdigest()
    if damage == "checksum":
        data["jobs"] += 1
    file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SuiteError):
        merge_shards(project, parts=parts, **options)
    with pytest.raises(SuiteError):
        run_shard(project, index=0, out=parts, resume=True, **options)


def test_resume_and_merge_never_rerun_a_target_or_discard_its_errors(project, tmp_path):
    text = project.read_text(encoding="utf-8").replace(
        'type = "replay"\npath = "new.jsonl"', 'type = "python"\npath = "agent.py"'
    )
    project.write_text(text, encoding="utf-8")
    (tmp_path / "agent.py").write_text(
        "from pathlib import Path\n"
        "def run(value, *, case_id):\n"
        "    with Path(__file__).with_suffix('.log').open('a') as f: f.write('x')\n"
        "    if case_id == 'other': raise RuntimeError('private target details')\n"
        "    return 'private-answer'\n",
        encoding="utf-8",
    )
    parts = tmp_path / "parts"
    opts: dict[str, Any] = {"run_id": "batch42", "total": 1}
    file = run_shard(project, index=0, out=parts, **opts)
    assert "private" not in file.read_text(encoding="utf-8")
    with pytest.raises(SuiteError, match="exists"):
        run_shard(project, index=0, out=parts, **opts)
    assert run_shard(project, index=0, out=parts, resume=True, **opts) == file
    report = merge_shards(project, parts=parts, **opts)
    assert not report.ok and report.summary["errors"] == 2
    assert (tmp_path / "agent.log").read_bytes() == b"x" * 8


@pytest.mark.parametrize("index,total", [(-1, 2), (2, 2), (False, 1), (0, False), (0, 9)])
def test_zero_based_partitions_are_nonempty_and_disjoint(project, tmp_path, index, total):
    with pytest.raises(SuiteError):
        run_shard(project, index=index, total=total, out=tmp_path / "parts", run_id="batch")
    assert not (tmp_path / "parts").exists()


def test_judge_metadata_survives_without_private_reasons_or_repeated_calls(
    project, tmp_path, monkeypatch
):
    calls = []

    def fake_target(*args, **kwargs):
        def grade(case_id, payload):
            calls.append(case_id)
            return {"output": {"score": 0.9, "reason": "private grading notes"}}

        return grade

    monkeypatch.setattr("rolloutbench.judge.make_target", fake_target)
    with project.open("a", encoding="utf-8") as f:
        f.write('\n[judge]\ntype="ollama"\nmodel="test"\nsamples=3\n')
    dataset = tmp_path / "cases.jsonl"
    records = [json.loads(line) for line in dataset.read_text(encoding="utf-8").splitlines()]
    records[0]["checks"] = [{"type": "judge", "threshold": 0.8, "rubric": "private rubric"}]
    dataset.write_text("\n".join(json.dumps(row) for row in records), encoding="utf-8")
    parts = tmp_path / "parts"
    for i in range(2):
        file = run_shard(project, index=i, total=2, run_id="trial", out=parts)
        assert "private" not in file.read_text(encoding="utf-8")
    merged = merge_shards(project, total=2, run_id="trial", parts=parts)
    assert len(calls) == 12
    check = merged.data["rows"][0]["candidate"]["checks"][1]
    assert check["judge"]["scores"] == [0.9] * 3 and "reason" not in check
    validate_saved(merged.data)


def test_cli_only_merge_can_emit_a_release_verdict(project: Path, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    parser = argparse.ArgumentParser()
    register(parser.add_subparsers(dest="command"))
    args = [str(project), "--run-id", "demo-ci", "--total", "2"]

    def cli(*argv: str) -> int:
        return main(parser.parse_args(list(argv)))

    project.write_text(
        project.read_text(encoding="utf-8").replace("max_regressions = 2", "max_regressions = 0"),
        encoding="utf-8",
    )
    assert cli("shard", *args, "--index", "0") == 0
    assert cli("merge", *args, "--no-html") == 2
    assert cli("shard", *args, "--index", "1") == 0
    assert not (tmp_path / ".runs/releases").exists()
    assert "PASS" not in capsys.readouterr().out
    assert cli("merge", *args, "--no-html") == 1
    assert "BLOCK" in capsys.readouterr().out
    assert len(list((tmp_path / ".runs/releases").glob("*/results.json"))) == 1
