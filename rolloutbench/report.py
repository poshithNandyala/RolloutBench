"""A report doubles as an assertion for pytest and a portable CI artifact."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .model import State, clone


def passed(row: State) -> bool:
    return row["change"] != "uncovered" and row["candidate"]["status"] == "pass"


def reasons(row: State) -> list[str]:
    side = row["candidate"]
    reasons = []
    if row["change"] == "uncovered":
        for name in ("baseline", "candidate"):
            result = row[name]
            if result is None:
                continue
            if row["target"] and not result["fired"]:
                reasons.append(f"{name} missed the planned timeout")
            elif result["status"] == "uncovered":
                reasons.append(f"{name} had no successful write")
    if side["error"]:
        reasons.append(side["error"])
    reasons.extend(c["label"] for c in side["checks"] if not c["ok"])
    return reasons


@dataclass(frozen=True)
class Report:
    rows: list[State]
    repeat: int
    filtered: str | None

    @property
    def ok(self) -> bool:
        return bool(self.rows) and all(passed(row) for row in self.rows)

    @property
    def summary(self) -> State:
        counts = Counter(r["change"] for r in self.rows)
        fault_sides = [
            side
            for r in self.rows
            if r["target"]
            for side in (r["baseline"], r["candidate"])
            if side is not None
        ]
        unique = {r["id"] for r in self.rows}
        broken = {r["id"] for r in self.rows if not passed(r)}
        return {
            "total": len(self.rows),
            "passed": sum(passed(r) for r in self.rows),
            "regressions": counts["regression"],
            "fixed": counts["fixed"],
            "persistent": counts["persistent"],
            "uncovered": counts["uncovered"],
            "cases": len({r["case"] for r in self.rows}),
            "scenarios": len(unique),
            "always_passed": len(unique - broken),
            "faults_fired": sum(side["fired"] for side in fault_sides),
            "faults_planned": len(fault_sides),
        }

    def assert_passed(self) -> None:
        if not self.ok:
            failures = [
                f"{r['id']} (trial {r['trial']}): {', '.join(reasons(r))}"
                for r in self.rows
                if not passed(r)
            ]
            raise AssertionError("RolloutBench failed\n" + "\n".join(failures))

    def to_dict(self, *, include_values: bool = True) -> State:
        rows = clone(self.rows)
        if not include_values:
            for row in rows:
                for key in ("initial", "expected", "request"):
                    row.pop(key)
                for side in (row["baseline"], row["candidate"]):
                    if side is None:
                        continue
                    for key in ("output", "state"):
                        side.pop(key)
                    side["differences"] = [{"change": d["change"]} for d in side["differences"]]
                    for event in side["events"]:
                        for key in ("args", "kwargs", "response"):
                            event.pop(key, None)
                        event["changes"] = [{"change": d["change"]} for d in event["changes"]]
        return {
            "format": "rolloutbench/v1",
            "ok": self.ok,
            "summary": self.summary,
            "repeat": self.repeat,
            "filtered": self.filtered,
            "values": include_values,
            "rows": rows,
        }

    def write(
        self,
        directory: str | Path,
        *,
        include_values: bool = False,
        command: str = "rolloutbench check suite.py",
    ) -> Path:
        from .artifacts import write_report

        return write_report(self, Path(directory), include_values, command)
