"""Exercise fresh, local implementations and inject one ambiguous timeout per trial."""

from __future__ import annotations

import inspect
import threading
from collections import Counter
from contextlib import AbstractContextManager, nullcontext
from functools import wraps
from typing import Any

from .model import Agent, Case, State, SuiteError, Tool, World, canonical, clone, diff

TIMEOUT = "Tool timed out. The outcome is unknown."


class _Trial:
    def __init__(self, case: Case, world: World, target: str | None, phase: str, max_calls: int):
        self.case = case
        self.target = target
        self.phase = phase
        self.max_calls = max_calls
        self.events: list[State] = []
        self.counts: Counter[str] = Counter()
        self.fired = False
        self.exhausted = False
        self.invalid: SuiteError | None = None
        self.in_flight = False
        self.closed = False
        self.lock = threading.RLock()
        self.violations: dict[str, int] = {}
        self.world = world
        if not isinstance(self.world, World):
            raise SuiteError("setup() must return a World or a context manager yielding one")
        for target_id in case.targets:
            if target_id.split("#")[0] not in self.world.writes:
                raise SuiteError(f"{case.name}: pinned tool {target_id} is not a write")
        self.initial = self.observe()

    def invalid_run(self, message: str) -> SuiteError:
        # Record fixture bugs even if the agent catches every Exception.
        self.invalid = SuiteError(f"{self.case.name}: {message}")
        return self.invalid

    def observe(self) -> State:
        try:
            state = clone(self.world.snapshot())
            if not isinstance(state, dict):
                raise self.invalid_run("snapshot() must return a JSON object")
            return state
        except Exception as exc:
            raise self.invalid_run("snapshot() failed or returned invalid JSON") from exc

    def predicate(self, label: str, fn: Tool, *args: Any) -> bool:
        try:
            answer = fn(*(clone(x) for x in args))
        except Exception as exc:
            raise self.invalid_run(f"check {label!r} raised {type(exc).__name__}") from exc
        if type(answer) is not bool:
            if inspect.iscoroutine(answer):
                answer.close()
            raise self.invalid_run(f"check {label!r} must return a bool")
        return answer

    def start(self, name: str, write: bool, args: tuple, kwargs: dict) -> State:
        with self.lock:
            if self.closed or self.in_flight:
                raise self.invalid_run(
                    "Use sequential tool calls and await all tools before returning"
                )
            if len(self.events) >= self.max_calls:
                self.exhausted = True
                raise RuntimeError("Tool call limit reached")
            self.counts[name] += 1
            try:
                event = {
                    "tool": name,
                    "kind": "write" if write else "read",
                    "index": self.counts[name],
                    "seq": len(self.events) + 1,
                    "args": clone(list(args)),
                    "kwargs": clone(kwargs),
                    "result": "ok",
                    "changes": [],
                }
            except SuiteError as exc:
                raise self.invalid_run(f"Tool arguments must be JSON data ({name})") from exc
            self.events.append(event)
            if self.matches(event) and self.phase == "before":
                self.fired = True
                event["result"] = "timeout_before"
                raise TimeoutError(TIMEOUT)
            self.in_flight = True
            return event

    def matches(self, event: State) -> bool:
        return event["kind"] == "write" and self.target == f"{event['tool']}#{event['index']}"

    def end(self, event: State, before: State, result: Any, raised: BaseException | None) -> None:
        try:
            after = self.observe()
            event["changes"] = diff(before, after)
            if event["kind"] == "read" and event["changes"]:
                raise self.invalid_run(
                    f"Read {event['tool']} changed the world. Declare it as a write"
                )
            for label, invariant in self.case.invariants.items():
                if not self.predicate(label, invariant, after):
                    self.violations.setdefault(label, event["seq"])
            if raised is not None:
                event.update(result="raised", error=type(raised).__name__)
                return
            try:
                response = clone(result)
            except SuiteError as exc:
                if inspect.iscoroutine(result):
                    result.close()
                raise self.invalid_run("Tool results must be JSON data") from exc
            if self.matches(event) and self.phase == "after":
                self.fired = True
                event["result"] = "timeout_after"
                raise TimeoutError(TIMEOUT)
            event["response"] = response
        finally:
            self.in_flight = False

    def wrap(self, name: str, fn: Tool, write: bool) -> Tool:
        @wraps(fn)
        def sync(*args: Any, **kwargs: Any) -> Any:
            event = self.start(name, write, args, kwargs)
            before = self.observe()
            try:
                result = fn(*clone(event["args"]), **clone(event["kwargs"]))
            except BaseException as exc:
                self.end(event, before, None, exc)
                raise
            self.end(event, before, result, None)
            return clone(event["response"])

        @wraps(fn)
        async def asynchronous(*args: Any, **kwargs: Any) -> Any:
            event = self.start(name, write, args, kwargs)
            before = self.observe()
            try:
                result = await fn(*clone(event["args"]), **clone(event["kwargs"]))
            except BaseException as exc:
                self.end(event, before, None, exc)
                raise
            self.end(event, before, result, None)
            return clone(event["response"])

        is_async = inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(type(fn).__call__)
        return asynchronous if is_async else sync

    async def execute(self, agent: Agent) -> State:
        tools = {name: self.wrap(name, fn, False) for name, fn in self.world.reads.items()}
        tools.update({name: self.wrap(name, fn, True) for name, fn in self.world.writes.items()})
        output = None
        error = None
        try:
            answer = agent(clone(self.case.request), tools)
            if inspect.isawaitable(answer):
                answer = await answer
            output = clone(answer)
        except Exception as exc:
            # No message: client exceptions commonly contain prompts, tokens or credentials.
            error = type(exc).__name__
        finally:
            self.closed = True
        if self.invalid:
            raise self.invalid
        if self.in_flight:
            raise self.invalid_run("Agent returned with a pending tool call")
        if self.exhausted:
            error = "CallLimitExceeded"

        state = self.observe()
        checks: list[State] = []
        differences: list[State] = []
        if self.case.expected is not None:
            differences = diff(self.case.expected, state)
            checks.append({"label": "Expected final state", "ok": not differences})
        for label, check in self.case.checks.items():
            ok = error is None and self.predicate(label, check, state, output)
            checks.append({"label": label, "ok": ok})
        for label, invariant in self.case.invariants.items():
            if not self.predicate(label, invariant, state):
                self.violations.setdefault(label, len(self.events))
            checks.append(
                {
                    "label": label,
                    "ok": label not in self.violations,
                    "violated_at": self.violations.get(label),
                }
            )

        uncovered = self.target is not None and not self.fired
        if not self.target and not self.case.allow_no_writes:
            uncovered = not any(e["kind"] == "write" and e["result"] == "ok" for e in self.events)
        if error:
            status = "error"
        elif uncovered:
            status = "uncovered"
        else:
            status = "pass" if all(c["ok"] for c in checks) else "fail"
        return {
            "status": status,
            "error": error,
            "fired": self.fired,
            "events": self.events,
            "checks": checks,
            "state": state,
            "output": output,
            "differences": differences,
        }


class Session:
    """Reject comparisons on worlds with different initial observations or tool interfaces."""

    def __init__(self, case: Case, max_calls: int):
        self.case = case
        self.max_calls = max_calls
        self.signature: str | None = None
        self.initial: State = {}

    async def run(self, agent: Agent, target: str | None, phase: str) -> State:
        try:
            setup = self.case.setup()
            manager: AbstractContextManager[World] = (
                nullcontext(setup) if isinstance(setup, World) else setup
            )
            with manager as world:
                trial = _Trial(self.case, world, target, phase, self.max_calls)
                signature = canonical([trial.initial, sorted(world.writes), sorted(world.reads)])
                if self.signature is not None and self.signature != signature:
                    raise SuiteError(
                        f"{self.case.name}: initial state or tool names drifted between trials"
                    )
                self.signature = signature
                self.initial = trial.initial
                return await trial.execute(agent)
            raise SuiteError(f"{self.case.name}: fixture suppressed a trial exception")
        except SuiteError:
            raise
        except Exception as exc:
            raise SuiteError(f"Fixture failed in {self.case.name} ({type(exc).__name__})") from exc
