"""A reproducibility lock for review in version control. No live targets are invoked."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from .dataset import _parse, fingerprint
from .model import State, SuiteError, canonical

if TYPE_CHECKING:
    from .release import Plan


def _manifest(plan: Plan) -> State:
    if plan.scope:
        raise SuiteError("Release locks require the full dataset. Remove case and tag filters.")
    if plan.baseline is None or plan.saved is not None:
        raise SuiteError("Release locks require a configured baseline. Remove --baseline-run.")
    if fingerprint(plan.cases) != plan.dataset_hash:
        raise SuiteError("Dataset changed after preflight. Prepare the project again.")
    info = plan.baseline.info
    baseline = {key: info[key] for key in ("name", "type", "revision", "model") if key in info}
    return {
        "schema": "rolloutbench/lock-v1",
        "project": plan.project,
        "dataset_hash": plan.dataset_hash,
        "case_count": len(plan.cases),
        "repeat": plan.repeat,
        "thresholds": plan.thresholds,
        "baseline": baseline,
        "candidate_type": plan.candidate.info["type"],
    }


def create_lock(plan: Plan, path: Path) -> None:
    """Write a new lock exclusively. Updating one requires a separate, explicit decision."""
    content = json.dumps(_manifest(plan), indent=2, sort_keys=True, allow_nan=False)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(content + "\n")
    except FileExistsError:
        raise SuiteError("Release lock already exists. Refusing to overwrite it.") from None
    except OSError:
        raise SuiteError(
            "Could not create release lock. Check the destination directory."
        ) from None


def check_lock(plan: Plan, path: Path) -> None:
    """Match every pinned field, including its JSON type, before running either target."""
    expected = _manifest(plan)
    try:
        saved = _parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        raise SuiteError("Cannot read release lock. Expected a UTF-8 JSON file.") from None
    if not isinstance(saved, dict) or saved.keys() != expected.keys():
        raise SuiteError("Invalid release lock fields.")
    changed = [key for key in expected if canonical(expected[key]) != canonical(saved[key])]
    if changed:
        raise SuiteError("Release lock mismatch in " + ", ".join(changed))
