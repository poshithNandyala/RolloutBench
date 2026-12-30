"""Opt-in, bounded local capture of individual sync or async calls."""

from __future__ import annotations

import inspect
import json
import math
import os
import random
import re
import stat
import threading
import time
import warnings
from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import Any, TypeVar, cast

Record = dict[str, Any]
F = TypeVar("F", bound=Callable[..., Any])
SCHEMA = "rolloutbench/trace-v1"
MAX_FILE = 32 * 1024 * 1024
MAX_LINE = 64 * 1024
_MASK = "[redacted]"
_LOCK = threading.Lock()
_SAMPLE = random.Random()
_PRIVATE = re.compile(
    r"secret|password|passwd|passphrase|token|credential|authorization|cookie|apikey|privatekey|"
    r"session|signature|ssn|socialsecurity|creditcard|cardnumber|cvv|birthdate|dateofbirth|"
    r"address|email|phone|mobile|username|fullname|firstname|lastname|givenname|familyname|"
    r"customerid|userid|accountid|patientid|deviceid|ipaddress|^name$|^id$|^dob$|^headers$"
)
# Defense in depth for strings, never a guarantee of anonymity.
_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bhttps?://[^\s<>]+",
        r"\b(?:bearer|basic)\s+[^\s,;]+",
        r"\b(?:sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-)[a-z0-9._-]{6,}",
        r"\beyJ[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]+",
        r"\b(?:api[_ -]?key|secret|password|passwd|token|authorization|cookie)"
        r"""["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\r\n,;]+)""",
        r"[\w.+%-]{1,128}@[\w.-]+\.\w+",
        r"(?<!\w)(?:\+?\d[\d ().-]{6,}\d)(?!\w)",
    )
]


def scrub(value: Any) -> Any:
    """Copy JSON values, blocking excessive depth, large strings and unsafe keys."""
    budget = MAX_LINE

    def clean(obj: Any, depth: int) -> Any:
        nonlocal budget
        budget -= 8
        if depth > 12 or budget < 0:
            raise ValueError("Payload exceeds limits")
        if isinstance(obj, dict):
            result = {}
            for key, item in obj.items():
                if not isinstance(key, str) or len(key) > 128:
                    raise ValueError("Invalid field name")
                budget -= len(key)
                if budget < 0 or any(p.search(key) for p in _PATTERNS):
                    raise ValueError("Sensitive or oversized field name")
                field = re.sub("[^a-z0-9]", "", key.lower())
                result[key] = _MASK if _PRIVATE.search(field) else clean(item, depth + 1)
            return result
        if isinstance(obj, list):
            return [clean(item, depth + 1) for item in obj]
        if isinstance(obj, str):
            budget -= len(obj)
            if budget < 0 or len(obj) > 16_384:
                raise ValueError("Text exceeds limits")
            for regex in _PATTERNS:
                obj = regex.sub(_MASK, obj)
            return obj
        if obj is None or isinstance(obj, bool):
            return obj
        if type(obj) is int and obj.bit_length() <= 64:
            return _MASK if abs(obj) >= 1_000_000_000 else obj
        if type(obj) is float and math.isfinite(obj):
            return obj
        raise ValueError("Unsupported payload")

    return clean(value, 0)


def encode(row: Record) -> bytes:
    return (json.dumps(row, allow_nan=False, separators=(",", ":")) + "\n").encode("ascii")


def _append(path: Path, payload: bytes, max_file_bytes: int) -> None:
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    for option in ("O_NOFOLLOW", "O_BINARY", "O_NONBLOCK"):
        flags |= getattr(os, option, 0)
    with _LOCK:
        if path.is_symlink():
            raise OSError
        fd = os.open(path, flags, 0o600)
        try:
            status = os.fstat(fd)
            if not stat.S_ISREG(status.st_mode) or status.st_size + len(payload) > max_file_bytes:
                raise OSError
            if os.write(fd, payload) != len(payload):
                raise OSError
        finally:
            os.close(fd)


def capture(
    path: Path | str,
    *,
    include_values: bool = False,
    argument: str | None = None,
    sample_rate: float = 1.0,
    max_file_bytes: int = MAX_FILE,
) -> Callable[[F], F]:
    """Record local call timing and status. Enable sanitized input/output explicitly.

    Only one named argument is eligible for capture. Use a dedicated regular
    file per process in a private, existing directory. Storage failures never
    replace the wrapped function's return value or exception.
    """
    if type(include_values) is not bool:
        raise ValueError("include_values must be a bool")
    if type(sample_rate) not in (int, float) or not 0 <= sample_rate <= 1:
        raise ValueError("sample_rate must be between zero and one")
    if type(max_file_bytes) is not int or max_file_bytes <= 0:
        raise ValueError("max_file_bytes must be a positive integer")
    destination = Path(path).absolute()

    def decorate(fn: F) -> F:
        if inspect.isgeneratorfunction(fn) or inspect.isasyncgenfunction(fn):
            raise TypeError("Capture a completed response instead of a generator")
        signature = inspect.signature(fn)
        names = [
            key
            for key, p in signature.parameters.items()
            if key not in ("self", "cls") and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
        ]
        key = argument if argument is not None else next(iter(names), None)
        if (include_values or argument is not None) and key not in names:
            raise ValueError("Select a single named input argument")

        def begin(args: tuple, kwargs: dict) -> Record | None:
            if sample_rate < 1 and _SAMPLE.random() >= sample_rate:
                return None
            row: Record = {"schema": SCHEMA, "status": "error"}
            if include_values and key is not None:
                try:
                    bound = signature.bind(*args, **kwargs)
                    bound.apply_defaults()
                    row["input"] = scrub({key: bound.arguments[key]})[key]
                except Exception:
                    row["omitted"] = True
            return row

        def finish(row: Record | None, started: float, output: Any) -> None:
            if row is None:
                return
            try:
                row["latency_ms"] = round((time.perf_counter() - started) * 1000, 4)
                if row["status"] != "ok":
                    row.pop("input", None)
                if "input" in row:
                    try:
                        row["output"] = scrub(output)
                        if len(encode(row)) > MAX_LINE:
                            raise ValueError
                    except Exception:
                        row.pop("input", None)
                        row.pop("output", None)
                        row["omitted"] = True
                _append(destination, encode(row), max_file_bytes)
            except Exception:
                try:
                    warnings.warn(
                        "RolloutBench trace unavailable or full", RuntimeWarning, stacklevel=1
                    )
                except Exception:
                    pass  # Warnings-as-errors must not break the host application.

        @wraps(fn)
        def sync(*args: Any, **kwargs: Any) -> Any:
            row = begin(args, kwargs)
            started, output = time.perf_counter(), None
            try:
                output = fn(*args, **kwargs)
                if row is not None:
                    row["status"] = "ok"
                return output
            finally:
                finish(row, started, output)

        @wraps(fn)
        async def asynchronous(*args: Any, **kwargs: Any) -> Any:
            row = begin(args, kwargs)
            started, output = time.perf_counter(), None
            try:
                output = await fn(*args, **kwargs)
                if row is not None:
                    row["status"] = "ok"
                return output
            finally:
                finish(row, started, output)

        return cast(F, asynchronous if inspect.iscoroutinefunction(fn) else sync)

    return decorate
