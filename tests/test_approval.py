"""Approved evaluation inputs stay fixed while candidate releases can change."""

import json
from dataclasses import replace

import pytest

from rolloutbench import SuiteError
from rolloutbench.approval import check_lock, create_lock
from rolloutbench.release import prepare


@pytest.fixture
def project(tmp_path):
    (tmp_path / "suite.jsonl").write_text(
        '{"id":"route","input":"private message","expected":"private answer","tags":["billing"]}',
        encoding="utf-8",
    )
    (tmp_path / "baseline.txt").write_text("private baseline prompt", encoding="utf-8")
    path = tmp_path / "bench.toml"
    path.write_text(
        """project = "support"
dataset = "suite.jsonl"
[baseline]
type = "ollama"
model = "stable"
prompt_file = "baseline.txt"
[candidate]
type = "ollama"
model = "experimental"
prompt = "private candidate prompt"
""",
        encoding="utf-8",
    )
    return path


def test_lock_is_reproducible_private_and_exclusive(project, tmp_path):
    plan = prepare(project)
    lock = tmp_path / "release.lock"
    create_lock(plan, lock)
    original = lock.read_bytes()
    assert b"private" not in original and b"experimental" not in original
    assert plan.baseline is not None
    assert json.loads(original)["baseline"] == plan.baseline.info
    second = tmp_path / "second.lock"
    create_lock(prepare(project, jobs=2), second)
    assert second.read_bytes() == original
    with pytest.raises(SuiteError, match="already exists"):
        create_lock(replace(plan, repeat=4), lock)
    assert lock.read_bytes() == original


def test_candidate_can_change_without_changing_transport(project, tmp_path):
    lock = tmp_path / "release.lock"
    create_lock(prepare(project), lock)
    text = project.read_text(encoding="utf-8").replace("experimental", "new-model")
    project.write_text(text.replace("private candidate prompt", "updated"), encoding="utf-8")
    check_lock(prepare(project, jobs=2), lock)

    # Replacing an actual evaluation with a canned answer must require a new review.
    (tmp_path / "fixture.jsonl").write_text('{"id":"route","output":"yes"}', encoding="utf-8")
    project.write_text(
        text.split("[candidate]")[0] + '[candidate]\ntype="replay"\npath="fixture.jsonl"',
        encoding="utf-8",
    )
    with pytest.raises(SuiteError, match="candidate_type"):
        check_lock(prepare(project), lock)


def test_prompt_rubric_and_slice_edits_require_new_approval(project, tmp_path):
    lock = tmp_path / "release.lock"
    plan = prepare(project)
    plan.thresholds["slices"] = {"billing": {"min_pass_rate": 1.0}}
    create_lock(plan, lock)
    check_lock(plan, lock)
    plan.thresholds["slices"]["billing"]["min_pass_rate"] = 0.9
    with pytest.raises(SuiteError, match="thresholds"):
        check_lock(plan, lock)

    (tmp_path / "baseline.txt").write_text("updated", encoding="utf-8")
    with pytest.raises(SuiteError, match="baseline"):
        check_lock(prepare(project), lock)
    dataset = tmp_path / "suite.jsonl"
    dataset.write_text(
        dataset.read_text(encoding="utf-8").replace("answer", "new"), encoding="utf-8"
    )
    with pytest.raises(SuiteError, match="dataset_hash"):
        check_lock(prepare(project), lock)


def test_lock_cannot_cover_a_subset_or_reused_baseline(project, tmp_path):
    plan = prepare(project)
    lock = tmp_path / "release.lock"
    create_lock(plan, lock)
    # Each filter still happens to select all cases, so a hash comparison alone would pass.
    for invalid in (
        prepare(project, only="route"),
        prepare(project, tag="billing"),
        replace(plan, baseline=None),
        replace(plan, saved={"id": "prior"}),
    ):
        with pytest.raises(SuiteError):
            check_lock(invalid, lock)
        with pytest.raises(SuiteError):
            create_lock(invalid, tmp_path / "invalid.lock")
        assert not (tmp_path / "invalid.lock").exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("project", "different"),
        ("schema", "different"),
        ("case_count", True),
        ("repeat", True),
        ("repeat", 2),
        ("baseline", {}),
        ("candidate_type", "replay"),
    ],
)
def test_exact_lock_matching_includes_json_types(project, tmp_path, field, value):
    plan = prepare(project)
    path = tmp_path / "release.lock"
    create_lock(plan, path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload[field] = value
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(SuiteError, match=field):
        check_lock(plan, path)


@pytest.mark.parametrize("contents", [None, b"\xff", b"[]", b'{"private":1,"private":2}', b"{}"])
def test_unreadable_or_invalid_lock_never_becomes_approval(project, tmp_path, contents):
    path = tmp_path / "release.lock"
    if contents is not None:
        path.write_bytes(contents)
    with pytest.raises(SuiteError) as error:
        check_lock(prepare(project), path)
    assert "private" not in str(error.value)
