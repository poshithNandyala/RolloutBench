"""Read bounded JSON traces and extract single-turn OpenTelemetry GenAI messages."""

from __future__ import annotations

import math
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ._trace_capture import MAX_FILE, SCHEMA, Record
from .dataset import _parse
from .model import SuiteError

MAX_BATCH = 4 * 1024 * 1024
MEASUREMENTS = {"latency_ms", "input_tokens", "output_tokens", "cost_usd"}


def _decode(data: bytes, index: int) -> Any:
    try:
        return _parse(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise SuiteError(f"Invalid JSON in record {index}") from None


def records(path: Path) -> Iterator[Record]:
    """Read an array or object from .json, otherwise consume one object per line."""
    if not path.is_file() or path.stat().st_size > MAX_FILE:
        raise SuiteError("Expected a local file of at most 32 MiB")
    with path.open("rb") as source:
        total = 0
        index = 0
        document = path.suffix.lower() == ".json"
        while True:
            data = source.read(MAX_BATCH + 1) if document else source.readline(MAX_BATCH + 1)
            if not data:
                return
            index += 1
            total += len(data)
            if len(data) > MAX_BATCH or total > MAX_FILE:
                raise SuiteError(
                    "Limit exceeded. Use JSONL batches up to 4 MiB per line, 32 MiB total"
                )
            if data.strip():
                obj = _decode(data, index)
                for item in obj if document and isinstance(obj, list) else [obj]:
                    if not isinstance(item, dict):
                        raise SuiteError(f"Expected an object in record {index}")
                    yield item
            if document:
                return


def _children(item: Record, key: str) -> list[Record]:
    rows = item.get(key)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise SuiteError("Invalid OTLP span container")
    return rows


def _spans(record: Record) -> Iterator[Record]:
    if "resourceSpans" in record:
        for resource in _children(record, "resourceSpans"):
            for scope in _children(resource, "scopeSpans"):
                yield from _children(scope, "spans")
    elif "spans" in record:
        yield from _children(record, "spans")
    else:
        yield record


def _attributes(items: Any) -> Record:
    if isinstance(items, dict):
        return items
    result: Record = {}
    if not isinstance(items, list):
        raise ValueError
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            raise ValueError
        name = item["key"]
        if name in result:
            raise ValueError
        result[name] = _value(item.get("value"))
    return result


def _value(item: Any) -> Any:
    if not isinstance(item, dict):
        return item
    if "kvlistValue" in item:
        return _attributes(item["kvlistValue"]["values"])
    if "arrayValue" in item:
        return [_value(x) for x in item["arrayValue"]["values"]]
    for key in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if key in item:
            return item[key]
    return None


def _message(messages: Any, role: str) -> str | None:
    if isinstance(messages, str):
        messages = _parse(messages)
    if not isinstance(messages, list) or not all(isinstance(x, dict) for x in messages):
        return None
    # Do not silently turn a multi-turn or multimodal exchange into a different task.
    entries = [x for x in messages if x.get("role") != "system"]
    if len(entries) != 1 or entries[0].get("role") != role:
        return None
    entry = entries[0]
    if entry.get("tool_calls"):
        return None
    parts = entry.get("parts", entry.get("content"))
    if isinstance(parts, list) and len(parts) == 1:
        part = parts[0]
        if isinstance(part, dict) and part.get("type") == "text":
            parts = part.get("content", part.get("text"))
    return parts if isinstance(parts, str) and parts.strip() else None


def _integer(value: Any) -> int:
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 <= value < 2**64:
        raise ValueError
    return value


def _otel(span: Record) -> Record | None:
    status = span.get("status") or {}
    if not isinstance(status, dict) or status.get("code") in (2, "2", "STATUS_CODE_ERROR", "ERROR"):
        return None
    attrs = _attributes(span.get("attributes", {}))
    if "error.type" in attrs:
        return None
    question = _message(attrs.get("gen_ai.input.messages"), "user")
    answer = _message(attrs.get("gen_ai.output.messages"), "assistant")
    if question is None or answer is None:
        return None
    record: Record = {"input": question, "output": answer}
    for name in ("input_tokens", "output_tokens"):
        key = f"gen_ai.usage.{name}"
        if key in attrs:
            record[name] = _integer(attrs[key])
    if "startTimeUnixNano" in span and "endTimeUnixNano" in span:
        delta = _integer(span["endTimeUnixNano"]) - _integer(span["startTimeUnixNano"])
        record["latency_ms"] = delta / 1_000_000
    return record


def measurements(row: Record) -> Record:
    values = {}
    for key in sorted(MEASUREMENTS & row.keys()):
        value = row[key]
        if key.endswith("_tokens"):
            _integer(value)
            if type(value) is not int:
                raise ValueError
        elif type(value) not in (float, int) or not 0 <= value <= 1e100 or not math.isfinite(value):
            raise ValueError
        values[key] = value
    return values


def observations(path: Path) -> Iterator[Record | None]:
    """Yield None for records without a complete, successful supported turn."""
    for entry in records(path):
        for row in _spans(entry):
            try:
                if "attributes" in row:
                    row = _otel(row) or {}
                if (
                    row.get("schema", SCHEMA) != SCHEMA
                    or row.get("status", "ok") != "ok"
                    or row.get("error")
                    or not {"input", "output"} <= row.keys()
                ):
                    yield None
                else:
                    yield {"input": row["input"], "observed": row["output"], **measurements(row)}
            except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
                yield None
