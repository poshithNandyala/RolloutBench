"""Load a release dataset, bind its trusted graders and score one output at a time."""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, TypeGuard

from .judge import Judge
from .model import SuiteError, canonical, clone, diff

Record = dict[str, Any]
_MISSING = object()
_TYPES = {
    "exact",
    "one_of",
    "contains",
    "not_contains",
    "json_subset",
    "regex",
    "max_length",
    "min_length",
    "token_f1",
    "python",
    "judge",
}


class _LoadedCase(dict[str, Any]):
    """Keep executable bindings out of JSON, equality and the process-wide import cache."""

    def __init__(self, fields: Record):
        super().__init__({"tags": [], "checks": [], **fields})
        self.graders: dict[tuple[str, str], Callable[..., Any]] = {}
        self.sources: dict[str, str] = {}
        self.judge: Judge | None = None


def _unique(pairs: list[tuple[str, Any]]) -> Record:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def _parse(text: str) -> Any:
    # clone also rejects NaN, Infinity and numbers that overflow float during parsing.
    return clone(json.loads(text, object_pairs_hook=_unique))


def _rows(path: Path) -> Iterable[tuple[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError, ValueError):
        raise SuiteError("Cannot read dataset as UTF-8") from None
    if path.suffix.lower() == ".json" or text.lstrip().startswith("["):
        try:
            rows = _parse(text)
        except (ValueError, RecursionError):
            raise SuiteError("Invalid JSON dataset") from None
        if not isinstance(rows, list):
            raise SuiteError("A JSON dataset must be an array of cases")
        for index, row in enumerate(rows, 1):
            yield f"Case {index}", row
    else:
        for index, line in enumerate(text.split("\n"), 1):
            if line.strip():
                try:
                    row = _parse(line)
                except (ValueError, RecursionError):
                    raise SuiteError(f"Invalid JSON on line {index}") from None
                yield f"Line {index}", row


def _label(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def _number(value: Any) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _tokens(text: str) -> Counter[str]:
    return Counter(re.findall(r"\w+", text.casefold()))


def _validate_rule(rule: Any) -> None:
    if not isinstance(rule, dict):
        raise SuiteError("Each check must be an object")
    kind = rule.get("type")
    if not isinstance(kind, str) or kind not in _TYPES:
        raise SuiteError("Unknown or missing check type")
    allowed = {"type", "path", "name", "weight"}
    allowed.update({"file", "function"} if kind == "python" else {"value"})
    if kind == "judge":
        allowed.remove("value")
        allowed.update({"rubric", "reference"})
    if kind in ("token_f1", "python", "judge"):
        allowed.add("threshold")
    if rule.keys() - allowed:
        raise SuiteError(f"Unexpected field on {kind} check")
    path = rule.get("path", "")
    if (
        not isinstance(path, str)
        or (path and not path.startswith("/"))
        or re.search(r"~(?![01])", path)
    ):
        raise SuiteError("Check path must be a JSON Pointer")
    if not _label(rule.get("name", kind)):
        raise SuiteError("Check name must be a printable, nonempty string")
    weight = rule.get("weight", 1)
    if not _number(weight) or weight <= 0:
        raise SuiteError("Check weight must be a positive finite number")
    threshold = rule.get("threshold", 1)
    if not _number(threshold) or not 0 < threshold <= 1:
        raise SuiteError("Check threshold must be in (0, 1]")
    if kind == "judge":
        rubric = rule.get("rubric")
        if not isinstance(rubric, str) or not rubric.strip():
            raise SuiteError("Judge requires a nonempty rubric")
        return
    if kind == "python":
        file, fn = rule.get("file"), rule.get("function")
        if not _label(file) or Path(file).anchor or Path(file).suffix != ".py":
            raise SuiteError("Python check requires a relative .py file")
        if not isinstance(fn, str) or not fn.isidentifier():
            raise SuiteError("Python check requires a function name")
        return
    if "value" not in rule:
        raise SuiteError(f"Missing value for {kind} check")
    val = rule["value"]
    if kind in ("contains", "not_contains", "regex", "token_f1"):
        if not isinstance(val, str) or not val:
            raise SuiteError(f"{kind} requires nonempty text")
        if kind == "token_f1" and not _tokens(val):
            raise SuiteError("token_f1 reference contains no words")
        if kind == "regex":
            try:
                re.compile(val)
            except (re.error, OverflowError, RecursionError):
                raise SuiteError("Invalid regular expression") from None
    if kind == "one_of" and (not isinstance(val, list) or not val):
        raise SuiteError("one_of requires a nonempty array")
    if kind == "json_subset" and (not isinstance(val, (dict, list)) or not val):
        raise SuiteError("json_subset requires a nonempty object or array")
    if kind in ("min_length", "max_length") and (type(val) is not int or val < 0):
        raise SuiteError(f"{kind} requires a nonnegative integer")


def _rules(case: Record) -> list[Record]:
    if not isinstance(case, dict) or set(case) - {"id", "input", "expected", "checks", "tags"}:
        raise SuiteError("Expected a case object with known fields only")
    if not _label(case.get("id")) or "input" not in case:
        raise SuiteError("Each case needs a printable, nonempty id and an input")
    tags = case.get("tags", [])
    if not isinstance(tags, list) or not all(map(_label, tags)) or len(tags) != len(set(tags)):
        raise SuiteError("Tags must be an array of distinct printable strings")
    checks = case.get("checks", [])
    if not isinstance(checks, list):
        raise SuiteError("Checks must be an array")
    result: list[Record] = []
    if "expected" in case:
        result.append({"type": "exact", "name": "expected", "value": case["expected"]})
    used = {r["name"] for r in result}
    counts: Counter[str] = Counter()
    for n, rule in enumerate(checks, 1):
        try:
            _validate_rule(rule)
        except SuiteError as exc:
            raise SuiteError(f"Check {n}: {exc}") from None
        kind = rule["type"]
        counts[kind] += 1
        name = rule.get("name", kind if counts[kind] == 1 else f"{kind} {counts[kind]}")
        if name in used:
            raise SuiteError(f"Check {n}: duplicate name")
        used.add(name)
        result.append({**rule, "name": name})
    if not result:
        raise SuiteError("Each case needs expected or at least one check")
    try:
        math.fsum(r.get("weight", 1.0) for r in result)
    except OverflowError:
        raise SuiteError("Combined weights exceed the finite range") from None
    return result


def _bind(case: _LoadedCase, base: Path, modules: dict[Path, tuple[str, Record]]) -> None:
    for rule in case["checks"]:
        if rule["type"] != "python":
            continue
        file, name = rule["file"], rule["function"]
        try:
            path = (base / file).resolve()
            if path not in modules:
                source = path.read_bytes()
                scope: Record = {"__name__": "__rolloutbench_grader__", "__file__": str(path)}
                # Bind the exact bytes fingerprinted below, even after a same-size file edit.
                exec(compile(source, str(path), "exec", dont_inherit=True), scope)
                modules[path] = (hashlib.sha256(source).hexdigest(), scope)
            digest, bindings = modules[path]
            fn = bindings[name]
            if inspect.iscoroutinefunction(fn) or inspect.isgeneratorfunction(fn):
                raise TypeError
            inspect.signature(fn).bind(None, None)
        except (Exception, SystemExit):
            raise SuiteError(
                "Cannot bind Python check. Verify file and function(output, case)"
            ) from None
        case.sources[file] = digest
        case.graders[(file, name)] = fn


def load_cases(path: Path) -> list[Record]:
    """Validate the complete file before loading any trusted Python graders."""
    path = Path(path)
    loaded: list[tuple[str, _LoadedCase]] = []
    ids: set[str] = set()
    for location, row in _rows(path):
        try:
            _rules(row)
            if row["id"] in ids:
                raise SuiteError("Duplicate case id")
        except SuiteError as exc:
            raise SuiteError(f"{location}: {exc}") from None
        ids.add(row["id"])
        loaded.append((location, _LoadedCase(row)))
    if not loaded:
        raise SuiteError("Empty dataset")
    modules: dict[Path, tuple[str, Record]] = {}
    for location, case in loaded:
        try:
            _bind(case, path.parent, modules)
        except SuiteError as exc:
            raise SuiteError(f"{location}: {exc}") from None
    return [case for _, case in loaded]


def fingerprint(cases: Iterable[Record]) -> str:
    """Hash case order, rubric data and bytes of directly referenced grader files."""
    records = []
    for case in cases:
        sources = case.sources if isinstance(case, _LoadedCase) else {}
        if any(r["type"] == "python" and r["file"] not in sources for r in _rules(case)):
            raise SuiteError("Use load_cases to bind Python checks before fingerprinting")
        records.append([case, sources])
    return hashlib.sha256(canonical(records).encode("utf-8")).hexdigest()


def _select(node: Any, path: str) -> Any:
    for part in path.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict):
            node = node.get(key, _MISSING)
        elif isinstance(node, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
            if len(key) > len(str(len(node))) or int(key) >= len(node):
                return _MISSING
            node = node[int(key)]
        else:
            return _MISSING
    return node


def _subset(want: Any, got: Any) -> bool:
    if type(want) is not type(got):
        return False
    if isinstance(want, dict):
        return all(k in got and _subset(v, got[k]) for k, v in want.items())
    if isinstance(want, list):
        return len(want) == len(got) and all(_subset(v, got[i]) for i, v in enumerate(want))
    return bool(want == got)


def _python_score(case: Record, rule: Record, value: Any) -> float:
    if not isinstance(case, _LoadedCase):
        raise SuiteError("Use load_cases to bind Python checks")
    try:
        fn = case.graders[(rule["file"], rule["function"])]
        result = fn(clone(value), clone(case))
    except (Exception, SystemExit):
        raise SuiteError("Python check failed during evaluation") from None
    if inspect.iscoroutine(result):
        result.close()
    if type(result) is bool or (_number(result) and 0 <= result <= 1):
        return float(result)
    raise SuiteError("Python checks must return a bool or finite score in [0, 1]")


def _score(case: Record, rule: Record, got: Any) -> float:
    kind = rule["type"]
    if got is _MISSING:
        return 0.0
    if kind == "python":
        return _python_score(case, rule, got)
    want = rule["value"]
    if kind == "exact":
        return float(not diff(want, got))
    if kind == "one_of":
        return float(any(not diff(option, got) for option in want))
    if kind == "json_subset":
        return float(_subset(want, got))
    if kind in ("max_length", "min_length"):
        if not isinstance(got, (str, list, dict)):
            return 0.0
        return float(len(got) <= want if kind == "max_length" else len(got) >= want)
    if not isinstance(got, str):
        return 0.0
    if kind == "regex":
        return float(re.search(want, got) is not None)
    if kind == "token_f1":
        expected, observed = _tokens(want), _tokens(got)
        return 2 * (expected & observed).total() / (expected.total() + observed.total())
    return float(want in got if kind == "contains" else want not in got)


def bind_judge(cases: list[Record], model: Judge) -> None:
    for case in cases:
        if any(rule["type"] == "judge" for rule in case["checks"]):
            if not isinstance(case, _LoadedCase):
                raise SuiteError("Use load_cases to bind a judge")
            case.judge = model
            case.sources["<judge>"] = model.digest


def grade_one(case: Record, output: Any, rule: Record, model: Judge | None = None) -> Record:
    path = rule.get("path", "")
    raw = output
    if isinstance(raw, str) and (path or rule["type"] == "json_subset"):
        try:
            raw = _parse(raw)
        except (ValueError, RecursionError):
            raw = _MISSING
    got = _select(raw, path)
    extra = {}
    if rule["type"] == "judge":
        if model is None:
            raise SuiteError("Configure a [judge] before grading judge checks")
        if got is _MISSING:
            score = 0.0
        else:
            extra = model.score(rule, case["input"], got)
            score = extra.pop("score")
    else:
        score = _score(case, rule, got)
    return {
        "name": rule["name"],
        "passed": score >= rule.get("threshold", 1.0),
        "score": score,
        "weight": float(rule.get("weight", 1.0)),
        **extra,
    }


def grade(case: Record, output: Any) -> list[Record]:
    """Grade independently. Missing fields and malformed outputs fail their checks."""
    rules = _rules(case)
    try:
        raw = clone(output)
    except SuiteError:
        raw = _MISSING
    model = case.judge if isinstance(case, _LoadedCase) else None
    return [grade_one(case, raw, rule, model) for rule in rules]
