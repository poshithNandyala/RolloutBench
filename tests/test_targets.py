"""No provider, key, network or extra runtime is required to test the adapters."""

import asyncio
import json
import sys
from unittest.mock import Mock

import pytest

from rolloutbench import SuiteError, targets
from rolloutbench.targets import TargetError, make_target


@pytest.fixture
def connection(monkeypatch):
    client = Mock()
    monkeypatch.setattr(targets, "HTTPConnection", client)
    monkeypatch.setattr(targets, "HTTPSConnection", client)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    response = client.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = b'{"answer":true}'
    return client


def response(connection, payload):
    connection.return_value.getresponse.return_value.read.return_value = json.dumps(
        payload
    ).encode()


def request(connection):
    method, path, raw, headers = connection.return_value.request.call_args.args
    assert method == "POST"
    assert headers["Content-Type"] == "application/json"
    return path, json.loads(raw), headers


def test_openai_prompt_file_structured_output_and_price(tmp_path, connection, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-value")
    (tmp_path / "new.txt").write_text("Return a JSON object.", encoding="utf-8")
    call = make_target(
        {
            "type": "openai",
            "name": "A precise model",
            "model": "example",
            "prompt_file": "new.txt",
            "parse_json": True,
            "temperature": 0,
            "input_per_million": 0.25,
            "output_per_million": 0.50,
        },
        tmp_path,
    )
    response(
        connection,
        {
            "choices": [{"message": {"content": '{"output":"fine","items":[1]}'}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        },
    )
    assert call("order", {"id": 2}) == {
        "output": {"output": "fine", "items": [1]},
        "input_tokens": 20,
        "output_tokens": 10,
        "cost_usd": 0.00001,
    }
    connection.assert_called_once_with("api.openai.com", None, timeout=120)
    path, body, headers = request(connection)
    assert path == "/v1/chat/completions"
    assert body == {
        "model": "example",
        "temperature": 0,
        "stream": False,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "Return a JSON object."},
            {"role": "user", "content": '{"id":2}'},
        ],
    }
    assert headers["Authorization"] == "Bearer test-value"
    assert "test-value" not in json.dumps(body)


def test_openai_compatible_does_not_inherit_key_and_keeps_partial_usage(
    tmp_path, connection, monkeypatch
):
    monkeypatch.setenv("OPENAI_API_KEY", "never-forward")
    call = make_target(
        {
            "type": "openai",
            "base_url": "https://example.invalid/compatible/v1/",
            "model": "test",
            "input_per_million": 1,
            "output_per_million": 1,
        },
        tmp_path,
    )
    response(
        connection, {"choices": [{"message": {"content": "hello"}}], "usage": {"prompt_tokens": 4}}
    )
    assert call("greet", "Hi") == {"output": "hello", "input_tokens": 4}
    path, body, headers = request(connection)
    assert path == "/compatible/v1/chat/completions"
    assert "Authorization" not in headers
    assert body["messages"] == [{"role": "user", "content": "Hi"}]
    assert "temperature" not in body


def test_ollama_generates_local_request_without_inventing_prices(tmp_path, connection):
    call = make_target(
        {
            "type": "ollama",
            "base_url": "http://localhost:11579",
            "model": "local",
            "prompt": "Select a queue.",
            "parse_json": True,
            "num_predict": 32,
            "num_ctx": 1024,
            "num_gpu": 0,
            "temperature": 0,
            "seed": 7,
        },
        tmp_path,
    )
    response(
        connection,
        {
            "done": True,
            "message": {"content": '{"queue":"billing"}'},
            "prompt_eval_count": 22,
            "eval_count": 7,
        },
    )
    assert call("a", "missing invoice") == {
        "output": {"queue": "billing"},
        "input_tokens": 22,
        "output_tokens": 7,
    }
    connection.assert_called_once_with("127.0.0.1", 11579, timeout=120)
    path, body, _ = request(connection)
    assert path == "/api/chat"
    assert body["format"] == "json"
    assert body["options"] == {
        "num_predict": 32,
        "num_ctx": 1024,
        "num_gpu": 0,
        "temperature": 0,
        "seed": 7,
    }
    assert body["messages"][1]["content"] == "missing invoice"


def test_http_preserves_reported_cost_and_custom_auth(tmp_path, connection, monkeypatch):
    monkeypatch.setenv("APP_TOKEN", "synthetic-secret")
    target = make_target(
        {
            "type": "http",
            "url": "https://example.invalid/check",
            "api_key_env": "APP_TOKEN",
            "input_per_million": 1,
            "output_per_million": 3,
            "timeout": 2.5,
        },
        tmp_path,
    )
    result = {"output": [None, 2], "cost_usd": 0, "input_tokens": 5, "output_tokens": 6}
    response(connection, result)
    assert target("id", {"item": 7}) == result
    connection.assert_called_once_with("example.invalid", None, timeout=2.5)
    path, body, headers = request(connection)
    assert path == "/check"
    assert headers["Authorization"] == "Bearer synthetic-secret"
    assert body == {"case_id": "id", "input": {"item": 7}, "prompt": ""}


@pytest.mark.parametrize("code", [302, 307, 401, 429, 503])
def test_no_redirect_or_retry_and_no_raw_error_body(code, connection, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_BEARER", "private-key")
    target = make_target(
        {
            "type": "http",
            "url": "https://example.invalid/private",
            "api_key_env": "TEST_BEARER",
        },
        tmp_path,
    )
    reply = connection.return_value.getresponse.return_value
    reply.status = code
    reply.read.return_value = b"private-body"
    with pytest.raises(TargetError) as err:
        target("id", "private-input")
    assert str(err.value) == f"Target returned HTTP {code}"
    reply.read.assert_not_called()
    connection.return_value.request.assert_called_once()
    connection.return_value.close.assert_called_once()


def test_python_async_target_and_isolated_inputs(tmp_path):
    (tmp_path / "agent.py").write_text(
        "async def predict(data, *, case_id, prompt):\n"
        "    data['case'] = case_id\n"
        "    return {'output': [data, prompt], 'input_tokens': 12}\n",
        encoding="utf-8",
    )
    call = make_target(
        {
            "type": "python",
            "path": "agent.py",
            "function": "predict",
            "prompt": "hello",
        },
        tmp_path,
    )
    original = {"value": 1}
    expected = {"output": [{"value": 1, "case": "x"}, "hello"], "input_tokens": 12}
    assert call("x", original) == expected

    async def inside_running_loop():
        assert call("x", original) == expected

    asyncio.run(inside_running_loop())
    assert original == {"value": 1}


def test_python_single_argument_and_bad_prompt_contract(tmp_path):
    (tmp_path / "agent.py").write_text("def run(data): return {'value': data}", encoding="utf-8")
    spec = {"type": "python", "path": "agent.py"}
    assert make_target(spec, tmp_path)("a", 42) == {"output": {"value": 42}}
    with pytest.raises(SuiteError, match="accepting prompt"):
        make_target({**spec, "prompt": "would be ignored"}, tmp_path)


def test_python_exceptions_are_not_exposed(tmp_path):
    (tmp_path / "agent.py").write_text("def run(data): raise RuntimeError(data)", encoding="utf-8")
    call = make_target({"type": "python", "path": "agent.py"}, tmp_path)
    with pytest.raises(TargetError, match="^Python target failed$"):
        call("id", "private-input")


def test_command_sends_one_json_line_and_argv_as_data(tmp_path):
    (tmp_path / "worker.py").write_text(
        "import sys, json\n"
        "record=json.loads(sys.stdin.buffer.readline())\n"
        "assert sys.stdin.buffer.read() == b''\n"
        "print(json.dumps([record, sys.argv[1]]))\n",
        encoding="utf-8",
    )
    call = make_target(
        {
            "type": "command",
            "argv": [sys.executable, "worker.py", "a & b"],
            "prompt": "classify",
        },
        tmp_path,
    )
    assert call("z", "café\nreview") == {
        "output": [{"case_id": "z", "input": "café\nreview", "prompt": "classify"}, "a & b"]
    }


@pytest.mark.parametrize(
    ("program", "error"),
    [
        ("import sys; sys.exit('private error')", "exited with code"),
        ("print('private invalid response')", "Expected one JSON"),
        ("import time; time.sleep(10)", "timed out"),
    ],
)
def test_command_errors_suppress_output(program, error, tmp_path):
    call = make_target(
        {
            "type": "command",
            "argv": [sys.executable, "-c", program],
            "timeout": 0.1 if "sleep" in program else 10,
        },
        tmp_path,
    )
    with pytest.raises(TargetError, match=error) as err:
        call("id", "")
    assert "private" not in str(err.value)


@pytest.mark.parametrize(
    "spec",
    [
        {"type": "unrecognized"},
        {"type": "openai", "model": "test", "api_key": "private"},
        {"type": "openai", "model": "test", "api_key_env": "BAD NAME"},
        {"type": "openai", "model": "test"},
        {"type": "ollama", "model": "test:cloud"},
        {"type": "ollama", "model": "test", "base_url": "https://example.invalid"},
        {"type": "ollama", "model": "test", "temperature": True},
        {"type": "ollama", "model": "test", "seed": -1},
        {"type": "http", "url": "http://example.invalid"},
        {"type": "http", "url": "https://user:private@example.invalid"},
        {"type": "http", "url": "https://example.invalid?k=private"},
        {"type": "http", "url": "http://localhost", "timeout": float("nan")},
        {"type": "command", "argv": "echo private"},
        {"type": "command", "argv": []},
        {"type": "command", "argv": ["x"], "input_per_million": 1},
        {"type": "command", "argv": ["x"], "prompt": "x", "prompt_file": "x"},
        {"type": "command", "argv": ["x"], "prompt_file": "absent"},
        {"type": "python", "path": "absent.py"},
    ],
)
def test_config_validation_is_eager_and_redacted(tmp_path, spec, connection):
    with pytest.raises(SuiteError) as err:
        make_target(spec, tmp_path)
    assert "private" not in str(err.value)
    connection.assert_not_called()


@pytest.mark.parametrize(
    "meta",
    [
        {"input_tokens": -1},
        {"output_tokens": 2.5},
        {"cost_usd": False},
        {"cost_usd": float("inf")},
        {"unexpected": "private"},
    ],
)
def test_reject_malformed_usage(connection, tmp_path, meta):
    response(connection, {"output": "ok", **meta})
    call = make_target({"type": "http", "url": "http://127.0.0.1"}, tmp_path)
    with pytest.raises(TargetError):
        call("x", None)


@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("ollama", {"done": False, "message": {"content": "partial"}}),
        ("ollama", {"done": True, "done_reason": "length", "message": {"content": "cut"}}),
        ("openai", {"choices": [{"finish_reason": "length", "message": {"content": "cut"}}]}),
        ("openai", {"choices": []}),
        ("openai", {"choices": [{"message": {"content": None}}]}),
    ],
)
def test_reject_incomplete_chat_responses(connection, tmp_path, kind, body):
    response(connection, body)
    spec = {"type": kind, "base_url": "http://localhost:5000", "model": "stub"}
    with pytest.raises(TargetError):
        make_target(spec, tmp_path)("id", "input")


@pytest.mark.parametrize("text", ["not JSON", '{"answer": "no", "answer": "yes"}'])
def test_reject_ambiguous_or_invalid_model_json(connection, tmp_path, text):
    response(connection, {"done": True, "message": {"content": text}})
    call = make_target({"type": "ollama", "model": "stub", "parse_json": True}, tmp_path)
    with pytest.raises(TargetError, match="JSON response"):
        call("id", "input")


def test_no_automatic_http_retry_after_socket_timeout(connection, tmp_path):
    connection.return_value.getresponse.side_effect = TimeoutError("sensitive detail")
    call = make_target({"type": "http", "url": "http://localhost"}, tmp_path)
    with pytest.raises(TargetError, match="^HTTP target timed out$"):
        call("id", "input")
    connection.return_value.request.assert_called_once()
    connection.return_value.close.assert_called_once()
