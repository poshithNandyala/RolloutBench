"""Trusted local targets and direct JSON HTTP clients for paired evaluations."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import runpy
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .metrics import number
from .model import SuiteError, canonical, clone

Object = dict[str, Any]
Target = Callable[[str, Any], Object]
Adapter = Callable[[Object], Any]
_COMMON = {"type", "name", "prompt", "prompt_file", "input_per_million", "output_per_million"}
_HTTP = {"timeout", "api_key_env"}
_CHAT = _HTTP | {"model", "base_url", "temperature", "parse_json"}
_OLLAMA_OPTIONS = {"seed", "num_gpu", "num_ctx", "num_predict"}
_FIELDS = {
    "openai": _CHAT,
    "ollama": _CHAT | _OLLAMA_OPTIONS,
    "command": {"argv", "timeout"},
    "python": {"path", "function"},
    "http": _HTTP | {"url"},
}
_OPENAI = "https://api.openai.com/v1"
_OLLAMA = "http://127.0.0.1:11434"
_MAX_HTTP_BYTES = 8 * 1024 * 1024


class TargetError(RuntimeError):
    """A target could not return a valid result. Never include input, output or secrets."""


def _text(spec: Object, name: str, default: str | None = None) -> str:
    value = spec.get(name, default)
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise SuiteError(f"Expected a non-empty string for {name}")
    return value


def _prompt(spec: Object, root: Path) -> str:
    if "prompt_file" in spec:
        if "prompt" in spec:
            raise SuiteError("Choose either prompt or prompt_file")
        try:
            return (root / _text(spec, "prompt_file")).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            raise SuiteError("Cannot read prompt_file as UTF-8") from None
    value = spec.get("prompt", "")
    if not isinstance(value, str):
        raise SuiteError("prompt must be a string")
    return value


def _normalize(raw: Any, rates: tuple[Decimal, Decimal] | None) -> Object:
    result = raw if isinstance(raw, dict) and "output" in raw else {"output": raw}
    if result.keys() - {"output", "input_tokens", "output_tokens", "cost_usd"}:
        raise TargetError("Unexpected result metadata. Wrap structured output in 'output'.")
    for key in ("input_tokens", "output_tokens"):
        if key in result and (type(result[key]) is not int or not number(result[key])):
            raise TargetError("Token counts must be nonnegative integers")
    try:
        result = clone(result)
    except SuiteError:
        raise TargetError("Target result must be finite JSON") from None
    if "cost_usd" not in result and rates and {"input_tokens", "output_tokens"} <= result.keys():
        cost = result["input_tokens"] * rates[0] + result["output_tokens"] * rates[1]
        result["cost_usd"] = float(cost / 1_000_000)
    if "cost_usd" in result and not number(result["cost_usd"]):
        raise TargetError("cost_usd must be a finite nonnegative number")
    return result


def _decode(data: bytes | str) -> Any:
    def unique_fields(pairs: list[tuple[str, Any]]) -> Object:
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate JSON object key")
        return obj

    try:
        return json.loads(data, object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise TargetError("Expected one JSON response") from None


def _command(spec: Object, root: Path, timeout: float) -> Adapter:
    argv = spec.get("argv")
    if (
        not isinstance(argv, list)
        or not argv
        or any(not isinstance(arg, str) or "\0" in arg for arg in argv)
        or not argv[0].strip()
    ):
        raise SuiteError("argv must be an array of strings starting with an executable")
    if os.name == "nt" and Path(argv[0]).suffix.lower() in {".bat", ".cmd"}:
        raise SuiteError("Use an executable directly instead of a Windows batch file")
    args = tuple(argv)

    def run(payload: Object) -> Any:
        try:
            completed = subprocess.run(
                args,
                input=(canonical(payload) + "\n").encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=root,
                timeout=timeout,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise TargetError("Command timed out") from None
        except (OSError, ValueError):
            raise TargetError("Could not start command") from None
        if completed.returncode:
            raise TargetError(f"Command exited with code {completed.returncode}")
        return _decode(completed.stdout)

    return run


async def _resolve(result: Any) -> Any:
    return await result


def _run_async(result: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_resolve(result))
    # Synchronous evaluators can also be called from a notebook's active event loop.
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, _resolve(result)).result()


def _python(spec: Object, root: Path) -> Adapter:
    path = root / _text(spec, "path")
    name = _text(spec, "function", "run")
    if path.suffix != ".py" or not path.is_file():
        raise SuiteError("path must name a trusted Python file")
    old_path = sys.path[:]
    try:
        sys.path.insert(0, str(path.resolve().parent))
        fn = runpy.run_path(str(path.resolve())).get(name)
    except (Exception, SystemExit):
        raise SuiteError("Could not load Python target") from None
    finally:
        sys.path[:] = old_path
    if not callable(fn):
        raise SuiteError("Python target function was not found")
    try:
        signature = inspect.signature(fn)
        positional = signature.bind_partial(None).arguments
        keywords = any(p.kind == p.VAR_KEYWORD for p in signature.parameters.values())
        extras = [
            k
            for k in ("case_id", "prompt")
            if k not in positional and (k in signature.parameters or keywords)
        ]
        signature.bind(None, **dict.fromkeys(extras))
    except (ValueError, TypeError):
        raise SuiteError(
            "Expected function(input, *, case_id, prompt) with optional extras"
        ) from None
    if {"prompt", "prompt_file"} & spec.keys() and "prompt" not in extras:
        raise SuiteError("Configured prompt requires a Python target accepting prompt=")

    def run(payload: Object) -> Any:
        try:
            result = fn(payload["input"], **{k: payload[k] for k in extras})
            if inspect.isawaitable(result):
                return _run_async(result)
            return result
        except (Exception, SystemExit):
            raise TargetError("Python target failed") from None

    return run


def _post(spec: Object, url: str, timeout: float) -> Adapter:
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise SuiteError("Invalid target URL") from None
    local = host in {"127.0.0.1", "localhost", "::1"}
    if (
        not host
        or port == 0
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or any(not 32 < ord(c) < 127 for c in url)
        or "\\" in url
        or (parsed.scheme != "https" and not (parsed.scheme == "http" and local))
    ):
        raise SuiteError(
            "Use an HTTPS URL or loopback HTTP URL without credentials, query or fragment"
        )
    if spec["type"] == "ollama" and not local:
        raise SuiteError("Ollama targets require a loopback address")
    address = "127.0.0.1" if host == "localhost" else host
    client = HTTPSConnection if parsed.scheme == "https" else HTTPConnection
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if "api_key_env" in spec or (spec["type"] == "openai" and url == _OPENAI + "/chat/completions"):
        env = _text(spec, "api_key_env", "OPENAI_API_KEY")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env):
            raise SuiteError("api_key_env must name an environment variable")
        token = os.environ.get(env, "")
        if not re.fullmatch(r"[!-~]+", token):
            raise SuiteError("The target API key environment variable is missing or invalid")
        headers["Authorization"] = f"Bearer {token}"

    def post(body: Object) -> Any:
        # Direct request only. No redirects, automatic retries, ambient proxies or netrc.
        connection = client(address, port, timeout=timeout)
        try:
            connection.request("POST", parsed.path or "/", canonical(body).encode(), headers)
            response = connection.getresponse()
            if not 200 <= response.status < 300:
                raise TargetError(f"Target returned HTTP {response.status}")
            raw = response.read(_MAX_HTTP_BYTES + 1)
        except TimeoutError:
            raise TargetError("HTTP target timed out") from None
        except (HTTPException, OSError, ValueError):
            raise TargetError("HTTP request failed") from None
        finally:
            connection.close()
        if len(raw) > _MAX_HTTP_BYTES:
            raise TargetError("HTTP response exceeded 8 MiB")
        return _decode(raw)

    return post


def _chat(spec: Object, timeout: float, schema: Object | None = None) -> Adapter:
    local = spec["type"] == "ollama"
    model = _text(spec, "model")
    if local and model.lower().endswith((":cloud", "-cloud")):
        raise SuiteError("Choose an installed local Ollama model")
    base = _text(spec, "base_url", _OLLAMA if local else _OPENAI).rstrip("/")
    post = _post(spec, base + ("/api/chat" if local else "/chat/completions"), timeout)
    options = {}
    if "temperature" in spec:
        value = spec["temperature"]
        if not number(value) or value > 2:
            raise SuiteError("temperature must be between 0 and 2")
        options["temperature"] = value
    for key in _OLLAMA_OPTIONS & spec.keys():
        value = spec[key]
        if type(value) is not int or value < (0 if key in {"num_gpu", "seed"} else 1):
            raise SuiteError(f"Invalid Ollama {key}")
        options[key] = value
    parse_json = spec.get("parse_json", False)
    if type(parse_json) is not bool:
        raise SuiteError("parse_json must be a boolean")
    settings: Object = {"model": model, "stream": False}
    if local:
        settings["options"] = options
        if parse_json:
            settings["format"] = schema or "json"
    else:
        settings.update(options)
        if parse_json:
            settings["response_format"] = (
                {
                    "type": "json_schema",
                    "json_schema": {"name": "assessment", "strict": True, "schema": schema},
                }
                if schema
                else {"type": "json_object"}
            )

    def chat(payload: Object) -> Object:
        content = payload["input"]
        messages = []
        if payload["prompt"]:
            messages.append({"role": "system", "content": payload["prompt"]})
        messages.append(
            {"role": "user", "content": content if isinstance(content, str) else canonical(content)}
        )
        response = post({**settings, "messages": messages})
        try:
            if local:
                if (
                    response.get("done") is False
                    or response.get("done_reason") == "length"
                    or "error" in response
                ):
                    raise TargetError("Ollama did not complete the response")
                message = response["message"]
                usage = response
                keys = ("prompt_eval_count", "eval_count")
            else:
                choice = response["choices"][0]
                if choice.get("finish_reason") not in (None, "stop"):
                    raise TargetError("Chat target did not return a complete answer")
                message = choice["message"]
                usage = response.get("usage")
                if usage is None:
                    usage = {}
                keys = ("prompt_tokens", "completion_tokens")
            if message.get("refusal"):
                raise TargetError("Model refused the request")
            text = message["content"]
            if not isinstance(text, str) or not isinstance(usage, dict):
                raise TypeError
        except (AttributeError, KeyError, TypeError, IndexError):
            raise TargetError("Expected a chat response with text content") from None
        result: Object = {"output": _decode(text) if parse_json else text}
        for source, key in zip(keys, ("input_tokens", "output_tokens"), strict=True):
            if usage.get(source) is not None:
                result[key] = usage[source]
        return result

    return chat


def make_target(spec: Object, root: Path, *, schema: Object | None = None) -> Target:
    """Compile a trusted target table relative to the suite's directory."""
    if not isinstance(spec, dict):
        raise SuiteError("Expected a target table")
    kind = _text(spec, "type")
    if kind not in _FIELDS:
        raise SuiteError("Expected an openai, ollama, python, command or http target")
    if spec.keys() - (_COMMON | _FIELDS[kind]):
        raise SuiteError("Unknown target field. Check the fields for this target type.")
    if "name" in spec:
        _text(spec, "name")
    prompt = _prompt(spec, root)
    timeout = spec.get("timeout", 120)
    if not number(timeout) or not timeout:
        raise SuiteError("timeout must be a positive number of seconds")
    rates = None
    if {"input_per_million", "output_per_million"} & spec.keys():
        prices = spec.get("input_per_million"), spec.get("output_per_million")
        if not all(number(p) for p in prices):
            raise SuiteError("Provide both nonnegative input_per_million and output_per_million")
        rates = Decimal(str(prices[0])), Decimal(str(prices[1]))

    if kind == "python":
        adapter = _python(spec, root)
    elif kind == "command":
        adapter = _command(spec, root, timeout)
    elif kind == "http":
        adapter = _post(spec, _text(spec, "url"), timeout)
    else:
        adapter = _chat(spec, timeout, schema)

    def invoke(case_id: str, value: Any) -> Object:
        raw = adapter({"case_id": case_id, "input": clone(value), "prompt": prompt})
        return _normalize(raw, rates)

    return invoke
