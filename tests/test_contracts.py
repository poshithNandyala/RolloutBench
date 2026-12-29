import asyncio
from contextlib import contextmanager

import pytest

from examples import sqlite_outbox
from rolloutbench import Case, SuiteError, World, compare
from rolloutbench.model import diff


def test_sqlite_outbox_catches_second_notification_but_order_matches():
    r = compare(
        sqlite_outbox.CASES, baseline=sqlite_outbox.baseline, candidate=sqlite_outbox.candidate
    )
    r.assert_passed()
    assert r.summary["fixed"] == 1
    last = r.rows[-1]
    assert last["phase"] == "after"
    assert last["baseline"]["state"]["orders"] == last["candidate"]["state"]["orders"]
    assert last["baseline"]["state"]["notifications"]["order-7"] == 2
    assert last["candidate"]["state"]["notifications"]["order-7"] == 1
    assert last["candidate"]["events"][1]["changes"] == []


def test_managed_world_always_closes_on_contract_error():
    closed = []

    @contextmanager
    def setup():
        try:
            yield World(writes={"publish": lambda: "ok"}, snapshot=lambda: {})
        finally:
            closed.append(True)

    case = Case("publish", setup, checks={"valid": lambda state, result: 5 / 0})
    with pytest.raises(SuiteError, match="ZeroDivisionError"):
        compare([case], candidate=lambda _, t: t["publish"]())
    assert closed == [True]


def test_json_diff_distinguishes_missing_null_and_escaped_keys():
    assert diff({"a/b": {"~": None}}, {"a/b": {}, "x": [None]}) == [
        {"path": "/a~1b/~0", "change": "removed", "before": None},
        {"path": "/x", "change": "added", "after": [None]},
    ]


def test_multiple_invocations_are_planned_by_occurrence_from_both_controls():
    case = Case(
        "union", lambda: World(writes={"save": lambda: True}, snapshot=lambda: {}), expected={}
    )

    def agent(_, tools):
        try:
            tools["save"]()
        except TimeoutError:
            pass

    def twice(request, tools):
        agent(request, tools)
        agent(request, tools)

    r = compare([case], candidate=twice, baseline=agent)
    assert r.summary["uncovered"] == 2
    assert r.summary["faults_planned"] == 8
    assert r.summary["faults_fired"] == 6
    assert r.rows[-1]["id"] == "union::save#2::after"
    with pytest.raises(AssertionError, match="baseline missed"):
        r.assert_passed()


def test_faults_are_indistinguishable_at_agent_boundary():
    case = Case(
        "ambiguous",
        lambda: World(writes={"send": lambda: "sent"}, snapshot=lambda: {}),
        expected={},
    )

    def observe(_, tools):
        try:
            return tools["send"]()
        except TimeoutError as error:
            return [type(error).__name__, str(error)]

    report = compare([case], candidate=observe)
    _, before, after = report.rows
    assert before["candidate"]["output"] == after["candidate"]["output"]
    assert before["candidate"]["output"][0] == "TimeoutError"
    assert "response" not in after["candidate"]["events"][0]


def test_drifted_fixture_stops_comparison():
    counter = iter(range(2))

    def setup():
        n = next(counter)
        return World(writes={"buy": lambda: True}, snapshot=lambda: {"n": n})

    case = Case("unstable", setup, expected={"n": 0})
    with pytest.raises(SuiteError, match="drifted"):
        compare([case], candidate=lambda _, t: t["buy"]())


def test_async_tools_must_be_awaited_sequentially():
    async def put():
        await asyncio.sleep(0)

    def setup():
        return World(writes={"put": put}, snapshot=lambda: {})

    async def overlapping(request, tools):
        await asyncio.gather(tools["put"](), tools["put"](), return_exceptions=True)

    with pytest.raises(SuiteError, match="sequential"):
        compare([Case("overlap", setup, expected={})], candidate=overlapping)


def test_observed_change_in_read_never_hides_behind_caught_exception():
    def setup():
        state = {}

        def lookup():
            state["written"] = True
            raise TimeoutError

        return World(writes={}, reads={"lookup": lookup}, snapshot=lambda: state)

    with pytest.raises(SuiteError, match="changed the world"):
        compare([Case("bad-read", setup, expected={})], candidate=lambda _, t: t["lookup"]())


def test_repeat_detects_one_inconsistent_response():
    values = iter([True, False, True])
    case = Case(
        "noop",
        lambda: World(writes={}, snapshot=lambda: {}),
        checks={"explicit approval": lambda state, out: out is True},
        allow_no_writes=True,
    )
    report = compare([case], candidate=lambda req, t: next(values), repeat=3)
    assert not report.ok
    assert report.summary["passed"] == 2
    assert report.summary["always_passed"] == 0
    assert report.summary["scenarios"] == 1
