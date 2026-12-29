"""The optional local model example never contacts a real server during tests."""

import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock

import pytest

from rolloutbench import compare

# Examples are standalone scripts, deliberately outside the installed package.
spec = spec_from_file_location(
    "ollama_agent", Path(__file__).parents[1] / "examples/ollama_agent.py"
)
assert spec and spec.loader
agent = module_from_spec(spec)
spec.loader.exec_module(agent)


def reply(tool="open_ticket", queue="billing", **extra):
    action = {"tool": tool, "queue": queue, **extra}
    return json.dumps({"done": True, "message": {"content": json.dumps(action)}}).encode()


@pytest.fixture
def connection(monkeypatch):
    for name in ("URL", "NUM_GPU", "MODEL"):
        monkeypatch.delenv(f"ROLLOUTBENCH_OLLAMA_{name}", raising=False)
    client = Mock()
    monkeypatch.setattr(agent, "HTTPConnection", client)
    response = client.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = reply()
    return client


def test_same_model_choice_different_retry_policy(connection):
    report = compare(agent.CASES, baseline=agent.baseline, candidate=agent.candidate)
    assert report.ok
    rows = report.to_dict()["rows"]
    assert len(rows) == 3
    assert all(row["candidate"]["state"] == agent.CASES[0].expected for row in rows)
    assert {r["phase"]: r["change"] for r in rows} == {
        "clean": "stable",
        "before": "stable",
        "after": "fixed",
    }
    lost_reply = next(r for r in rows if r["phase"] == "after")
    assert len(lost_reply["baseline"]["state"]["tickets"]) == 2
    assert connection.call_count == 6


def test_lookup_observation_informs_second_decision(connection, monkeypatch):
    monkeypatch.setenv("ROLLOUTBENCH_OLLAMA_URL", "http://localhost:11579")
    monkeypatch.setenv("ROLLOUTBENCH_OLLAMA_NUM_GPU", "0")
    monkeypatch.setenv("ROLLOUTBENCH_OLLAMA_MODEL", "local-test")
    client = connection.return_value
    client.getresponse.return_value.read.side_effect = [
        reply(tool="lookup_ticket"),
        reply(queue="access"),
    ]
    world = agent.setup()
    prompt = {"reference": "SYNTHETIC-1", "message": "Please open a login ticket."}
    ticket = agent.candidate(prompt, {**world.reads, **world.writes})
    assert ticket["queue"] == "access"
    assert world.snapshot()["tickets"] == [ticket]
    connection.assert_called_with("127.0.0.1", 11579, timeout=120)
    method, path, data, _ = client.request.call_args.args
    assert (method, path) == ("POST", "/api/chat")
    body = json.loads(data)
    assert body["model"] == "local-test"
    assert body["options"]["num_gpu"] == 0
    assert body["format"]["additionalProperties"] is False
    assert "found no existing ticket" in body["messages"][-1]["content"]
    assert prompt["reference"] not in data


def test_stop_after_two_lookups(connection):
    connection.return_value.getresponse.return_value.read.return_value = reply("lookup_ticket")
    with pytest.raises(RuntimeError, match="two tool decisions"):
        agent.candidate(agent.CASES[0].request, agent.setup().reads)
    assert connection.call_count == 2


def test_skipped_ticket_does_not_remove_required_coverage(connection):
    connection.return_value.getresponse.return_value.read.return_value = reply("lookup_ticket")
    result = compare(agent.CASES, candidate=agent.candidate)
    assert not result.ok
    assert result.summary["faults_planned"] == 2
    assert result.summary["faults_fired"] == 0


@pytest.mark.parametrize(
    "payload",
    [
        reply("arbitrary_tool"),
        reply(queue="nonexistent"),
        reply(key="agent-chosen-key"),
        b'{"done": false}',
        b"malformed",
    ],
)
def test_reject_invalid_tool_choice_before_any_write(connection, payload):
    connection.return_value.getresponse.return_value.read.return_value = payload
    world = agent.setup()
    with pytest.raises(ValueError, match="invalid tool choice"):
        agent.candidate(agent.CASES[0].request, world.writes)
    assert not world.snapshot()["tickets"]


@pytest.mark.parametrize(
    "url",
    [
        "http://external.invalid",
        "http://127.0.0.1:1234/api/chat",
        "http://example@localhost",
        "http://localhost.external.invalid",
    ],
)
def test_reject_nonlocal_or_ambiguous_origins(connection, monkeypatch, url):
    monkeypatch.setenv("ROLLOUTBENCH_OLLAMA_URL", url)
    with pytest.raises(ValueError, match="loopback"):
        agent._choose("test", missing=False)
    connection.assert_not_called()


def test_model_timeout_is_not_a_ticket_retry(connection):
    connection.return_value.getresponse.side_effect = TimeoutError()
    with pytest.raises(RuntimeError, match="Local Ollama"):
        agent.candidate(agent.CASES[0].request, {})
    assert connection.call_count == 1
    connection.return_value.close.assert_called_once()


def test_ticket_key_cannot_be_reused_for_a_different_payload():
    world = agent.setup()
    create = world.writes["open_ticket"]
    existing = create("R-1", "billing", "test-key")
    assert create("R-1", "billing", "test-key") == existing
    with pytest.raises(ValueError, match="different ticket"):
        create("R-1", "access", "test-key")
    assert world.snapshot()["tickets"] == [existing]
