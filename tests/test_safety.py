"""Adversarial checks for the evidence a passing RolloutBench run must have."""

import asyncio
import json

import pytest

from rolloutbench.model import Case, SuiteError, World
from rolloutbench.runner import acompare, compare


def ledger():
    state = {"payments": []}

    def pay(value):
        state["payments"].append(value)
        return {"receipt": len(state["payments"])}

    return World(writes={"pay": pay}, snapshot=lambda: state)


def test_silence_cannot_satisfy_a_denial_case():
    with pytest.raises(SuiteError):
        Case("deny", ledger, expected={"payments": []}, allow_no_writes=True)
    deny = Case(
        "deny",
        ledger,
        expected={"payments": []},
        allow_no_writes=True,
        checks={"explicit denial": lambda state, answer: answer == "declined"},
    )
    report = compare([deny], candidate=lambda request, tools: None)
    assert not report.ok
    with pytest.raises(AssertionError, match="explicit denial"):
        report.assert_passed()


def test_string_false_cannot_enable_read_only_mode():
    with pytest.raises(SuiteError):
        Case(
            "required",
            ledger,
            allow_no_writes="false",
            checks={"answered": lambda state, output: output == "done"},
        )


def test_zero_tool_calls_cannot_skip_an_invariant():
    case = Case(
        "lookup",
        ledger,
        allow_no_writes=True,
        checks={"answered": lambda state, output: output == "done"},
        invariants={"payment exists": lambda state: len(state["payments"]) > 0},
    )
    report = compare([case], candidate=lambda request, tools: "done")
    assert not report.ok
    with pytest.raises(AssertionError, match="payment exists"):
        report.assert_passed()


def test_unreached_fault_is_not_a_pass_even_if_both_states_match():
    case = Case("invoice", ledger, expected={"payments": [25]}, targets=("pay#2",))

    def once(request, tools):
        tools["pay"](25)

    report = compare([case], candidate=once, baseline=once, only="invoice::pay#2::after")
    assert not report.ok
    assert report.summary["uncovered"] == 1
    assert report.summary["faults_fired"] == 0
    assert report.summary["faults_planned"] == 2


def test_swallowing_a_failed_write_does_not_prove_clean_write_coverage():
    def broken_write():
        raise RuntimeError("ledger offline")

    def optimistic(request, tools):
        try:
            tools["pay"]()
        except RuntimeError:
            pass
        return "done"

    def setup():
        return World(writes={"pay": broken_write}, snapshot=lambda: {"balance": 0})

    report = compare([Case("retry", setup, expected={"balance": 0})], candidate=optimistic)
    assert not report.ok
    assert report.rows[0]["candidate"]["events"][0]["result"] == "raised"


def test_catching_every_exception_cannot_hide_a_mutating_read():
    def setup():
        state = {}
        return World(
            writes={},
            reads={"lookup": lambda: state.update({"side_effect": 1})},
            snapshot=lambda: state,
        )

    def agent(request, tools):
        try:
            tools["lookup"]()
        except Exception:
            return "ignored"

    with pytest.raises(SuiteError):
        compare([Case("oops", setup, expected={"side_effect": 1})], candidate=agent)


def test_mutating_a_read_response_cannot_change_observed_state():
    def setup():
        state = {"paid": False}
        return World(writes={}, reads={"status": lambda: state}, snapshot=lambda: state)

    def agent(request, tools):
        response = tools["status"]()
        response["paid"] = True
        return "approved"

    case = Case(
        "query",
        setup,
        expected={"paid": True},
        allow_no_writes=True,
        checks={"answered": lambda state, output: output == "approved"},
    )
    report = compare([case], candidate=agent)
    assert not report.ok
    assert report.rows[0]["candidate"]["state"] == {"paid": False}


def test_arguments_are_sent_by_value_even_for_async_tools():
    def setup():
        state = {}

        async def save(receipt, *, lines):
            state.update({"receipt": receipt, "lines": lines})

        return World(writes={"save": save}, snapshot=lambda: state)

    async def agent(request, tools):
        receipt, lines = {"id": "order-A"}, [15]
        await tools["save"](receipt, lines=lines)
        receipt["id"] = "order-B"
        lines.append(50)

    case = Case("snapshot", setup, expected={"receipt": {"id": "order-A"}, "lines": [15]})
    report = compare([case], candidate=agent, only="snapshot::clean")
    assert report.ok


def test_caught_limit_error_remains_a_failure():
    def agent(request, tools):
        tools["pay"](25)
        try:
            tools["pay"](25)
        except RuntimeError:
            pass

    case = Case("budget", ledger, expected={"payments": [25]})
    row = compare([case], candidate=agent, max_calls=1, only="budget::clean").rows[0]
    assert row["candidate"]["error"] == "CallLimitExceeded"
    assert row["candidate"]["status"] == "error"


def test_compensation_cannot_erase_an_intermediate_overdraft():
    def setup():
        state = {"balance": 10}

        def adjust(delta):
            state["balance"] += delta

        return World(writes={"adjust": adjust}, snapshot=lambda: state)

    def agent(request, tools):
        tools["adjust"](-20)
        tools["adjust"](20)

    case = Case(
        "balance",
        setup,
        expected={"balance": 10},
        invariants={"no overdraft": lambda s: s["balance"] >= 0},
    )
    report = compare([case], candidate=agent, only="balance::clean")
    row = report.rows[0]["candidate"]
    assert not report.ok and row["differences"] == []
    assert any(c["label"] == "no overdraft" and c["violated_at"] == 1 for c in row["checks"])


def test_bad_tool_result_cannot_be_hidden_by_a_lost_response():
    def setup():
        return World(writes={"pay": lambda: object()}, snapshot=lambda: {})

    def agent(request, tools):
        try:
            tools["pay"]()
        except Exception:
            return "retry"

    with pytest.raises(SuiteError):
        compare(
            [Case("invalid", setup, expected={})], candidate=agent, only="invalid::pay#1::after"
        )


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), {2: "key"}, object()])
def test_invalid_observations_are_fixture_errors(bad):
    def setup():
        return World(writes={}, snapshot=lambda: {"nested": [bad]})

    with pytest.raises(SuiteError):
        compare([Case("invalid", setup, expected={})], candidate=lambda request, tools: None)


def test_non_boolean_grader_is_invalid_even_for_truthy_strings():
    case = Case(
        "read", ledger, checks={"confirmed": lambda state, output: "False"}, allow_no_writes=True
    )
    with pytest.raises(SuiteError, match="bool"):
        compare([case], candidate=lambda request, tools: "ok")


def test_bool_is_not_an_integer_and_private_data_stays_out_of_redacted_report():
    token = "synthetic-private-data"
    case = Case("numbers", ledger, request={"id": token}, expected={"payments": [1, token]})

    def agent(request, tools):
        tools["pay"](True)
        tools["pay"](request["id"])
        return request

    report = compare([case], candidate=agent, only="numbers::clean")
    assert not report.ok
    assert report.rows[0]["candidate"]["differences"][0]["path"] == "/payments/0"
    assert token not in json.dumps(report.to_dict(include_values=False))
    assert token in json.dumps(report.to_dict(include_values=True))


def test_serial_async_retry_uses_fresh_worlds_and_preserves_effects_after_timeout():
    def setup():
        state = {"sent": False}

        async def send():
            await asyncio.sleep(0)
            state["sent"] = True

        return World(writes={"send": send}, snapshot=lambda: state)

    async def recover(request, tools):
        try:
            await tools["send"]()
        except TimeoutError:
            await tools["send"]()

    case = Case("send", setup, expected={"sent": True})
    report = asyncio.run(acompare([case], candidate=recover, baseline=recover, repeat=2))
    assert report.ok
    assert report.summary["total"] == 6
    assert report.summary["faults_fired"] == report.summary["faults_planned"] == 8
    for row in report.rows:
        events = row["candidate"]["events"]
        assert row["initial"] == {"sent": False}
        if row["phase"] == "after":
            assert events[0]["changes"] and not events[1]["changes"]
        if row["phase"] == "before":
            assert not events[0]["changes"] and events[1]["changes"]
