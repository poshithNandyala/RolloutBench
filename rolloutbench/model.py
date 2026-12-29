"""Public contracts and JSON snapshots. Each setup must return a disposable world."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any

State = dict[str, Any]
Tool = Callable[..., Any]
Agent = Callable[[Any, Mapping[str, Tool]], Any]
NAME = r"[a-zA-Z][a-zA-Z0-9_.-]{0,79}"
TARGET = rf"({NAME})#([1-9][0-9]{{0,5}})"


class SuiteError(ValueError):
    """The experiment has a configuration or fixture problem."""


def clone(value: Any) -> Any:
    """Freeze observations at call time. Never coerce non-JSON object keys to strings."""

    def validate(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if not isinstance(k, str):
                    raise SuiteError("JSON object keys must be strings")
                validate(v)
        elif isinstance(obj, list):
            for v in obj:
                validate(v)
        elif obj is not None and not isinstance(obj, (bool, str, int, float)):
            raise SuiteError(f"Expected JSON data, received {type(obj).__name__}")

    try:
        validate(value)
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError, RecursionError) as exc:
        if isinstance(exc, SuiteError):
            raise
        raise SuiteError("Expected finite, acyclic JSON data") from exc


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _contains(container: Any, key: Any) -> bool:
    return key in container if isinstance(container, dict) else key < len(container)


def diff(before: Any, after: Any, path: str = "") -> list[State]:
    """Exact JSON differences with escaped JSON Pointer paths. Arrays are ordered."""
    if type(before) is type(after):
        if isinstance(before, (list, dict)):
            out = []
            keys = (
                sorted(before.keys() | after.keys())
                if isinstance(before, dict)
                else range(max(len(before), len(after)))
            )
            for key in keys:
                pointer = path + "/" + str(key).replace("~", "~0").replace("/", "~1")
                if not _contains(before, key):
                    out.append({"path": pointer, "change": "added", "after": after[key]})
                elif not _contains(after, key):
                    out.append({"path": pointer, "change": "removed", "before": before[key]})
                else:
                    out.extend(diff(before[key], after[key], pointer))
            return out
        if before == after:
            return []
    return [{"path": path, "change": "changed", "before": before, "after": after}]


@dataclass(frozen=True, kw_only=True)
class World:
    """A user's isolated tool implementations and a JSON view of all relevant effects."""

    writes: Mapping[str, Tool]
    snapshot: Callable[[], State]
    reads: Mapping[str, Tool] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.writes.keys() & self.reads.keys():
            raise SuiteError("A tool cannot be both a read and a write")
        for name, fn in [*self.writes.items(), *self.reads.items()]:
            if not re.fullmatch(NAME, name) or not callable(fn):
                raise SuiteError(f"Invalid tool {name!r}")
        if not callable(self.snapshot):
            raise SuiteError("snapshot must be callable")


@dataclass(frozen=True)
class Case:
    """One contract. Add explicit targets such as 'post#2' to pin expected coverage."""

    name: str
    setup: Callable[[], World | AbstractContextManager[World]]
    request: Any = field(default_factory=dict)
    expected: State | None = None
    checks: Mapping[str, Callable[[State, Any], bool]] = field(default_factory=dict)
    description: str = ""
    invariants: Mapping[str, Callable[[State], bool]] = field(default_factory=dict)
    targets: tuple[str, ...] = ()
    allow_no_writes: bool = False

    def __post_init__(self) -> None:
        if not re.fullmatch(NAME, self.name) or not callable(self.setup):
            raise SuiteError(f"Invalid case or setup {self.name!r}")
        if self.expected is None and not self.checks:
            raise SuiteError(f"{self.name}: provide expected state or a completion check")
        if type(self.allow_no_writes) is not bool:
            raise SuiteError("allow_no_writes must be a bool")
        if self.expected is not None and not isinstance(self.expected, dict):
            raise SuiteError("Expected state must be a JSON object")
        if self.allow_no_writes and not self.checks:
            raise SuiteError("A read-only case requires an explicit completion check")
        if not isinstance(self.description, str):
            raise SuiteError("Case descriptions must be strings")
        for label, fn in [*self.checks.items(), *self.invariants.items()]:
            if not isinstance(label, str) or not label.strip() or not callable(fn):
                raise SuiteError(f"Invalid contract {label!r}")
        if any(not re.fullmatch(TARGET, t) for t in self.targets):
            raise SuiteError("Use a tool and 1-based occurrence such as send#1")
        clone(self.request)
        clone(self.expected)
