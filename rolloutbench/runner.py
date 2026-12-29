"""Plan paired, single-fault experiments from the union of clean write traces."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from itertools import zip_longest

from .engine import Session
from .model import NAME, TARGET, Agent, Case, State, SuiteError, canonical, clone
from .report import Report


def _divergence(left: State, right: State) -> int | None:
    for i, (a, b) in enumerate(zip_longest(left["events"], right["events"]), 1):
        if canonical(a) != canonical(b):
            return i
    return None


def _change(before: State | None, after: State, is_fault: bool) -> str:
    for side in (before, after):
        if side and (side["status"] == "uncovered" or (is_fault and not side["fired"])):
            return "uncovered"
    if not before:
        return "stable" if after["status"] == "pass" else "failed"
    old, new = before["status"] == "pass", after["status"] == "pass"
    if old == new:
        return "stable" if old else "persistent"
    return "regression" if old else "fixed"


async def acompare(
    cases: Iterable[Case],
    *,
    candidate: Agent,
    baseline: Agent | None = None,
    repeat: int = 1,
    only: str | None = None,
    max_calls: int = 64,
) -> Report:
    """Run serially in fresh worlds. The optional filter accepts a case name or exact row ID."""
    suite = list(cases)
    if not suite or not all(isinstance(c, Case) for c in suite):
        raise SuiteError("Supply a non-empty list of Case objects")
    if len({c.name for c in suite}) != len(suite):
        raise SuiteError("Case names must be unique")
    if not callable(candidate) or (baseline is not None and not callable(baseline)):
        raise SuiteError("Agents must be callable")
    for field, value in (("repeat", repeat), ("max_calls", max_calls)):
        if type(value) is not int or value < 1:
            raise SuiteError(f"{field} must be a positive integer")
    if only is not None:
        if not re.fullmatch(rf"{NAME}(?:::(?:clean|{TARGET}::(?:before|after)))?", only):
            raise SuiteError("Use a case name or row ID, for example 'order::buy#1::after'")
        suite = [c for c in suite if c.name == only.split("::")[0]]
        if not suite:
            raise SuiteError(f"Unknown case: {only}")

    rows: list[State] = []
    for case in suite:
        session = Session(case, max_calls)

        async def pair(
            phase: str,
            target: str | None,
            trial: int,
            *,
            case: Case = case,
            session: Session = session,
        ) -> State:
            key = f"{case.name}::{target}::{phase}" if target else f"{case.name}::clean"
            before = await session.run(baseline, target, phase) if baseline is not None else None
            after = await session.run(candidate, target, phase)
            return {
                "id": key,
                "case": case.name,
                "trial": trial,
                "description": case.description,
                "phase": phase,
                "target": target,
                "initial": session.initial,
                "expected": clone(case.expected),
                "request": clone(case.request),
                "baseline": before,
                "candidate": after,
                "change": _change(before, after, target is not None),
                "divergence": _divergence(before, after) if before else None,
            }

        if only and "::" in only:
            # Do not burn a second set of model calls on discovery for an exact rerun.
            parts = only.split("::")
            for n in range(1, repeat + 1):
                rows.append(await pair(parts[-1], parts[1] if len(parts) == 3 else None, n))
            continue

        targets: dict[str, None] = dict.fromkeys(case.targets)
        for n in range(1, repeat + 1):
            control = await pair("clean", None, n)
            rows.append(control)
            for side in (control["baseline"], control["candidate"]):
                if side is not None:
                    for event in side["events"]:
                        if event["kind"] == "write" and event["result"] == "ok":
                            targets[f"{event['tool']}#{event['index']}"] = None
        for target in targets:
            for phase in ("before", "after"):
                for n in range(1, repeat + 1):
                    rows.append(await pair(phase, target, n))

    return Report(rows=rows, repeat=repeat, filtered=only)


def compare(
    cases: Iterable[Case],
    *,
    candidate: Agent,
    baseline: Agent | None = None,
    repeat: int = 1,
    only: str | None = None,
    max_calls: int = 64,
) -> Report:
    """Compare agents or check a single candidate. Use await acompare inside an event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise SuiteError("Inside an event loop, use await acompare(...)")
    return asyncio.run(
        acompare(
            cases,
            candidate=candidate,
            baseline=baseline,
            repeat=repeat,
            only=only,
            max_calls=max_calls,
        )
    )
