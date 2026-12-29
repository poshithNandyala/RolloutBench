"""Release rubrics must fail closed before any customer data reaches a model."""

import json

import pytest

from rolloutbench import SuiteError
from rolloutbench.dataset import fingerprint, grade, load_cases


def example(**extra):
    return {"id": "receipt", "input": {"id": "private-order"}, **extra}


def write_json(tmp_path, *rows):
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def test_jsonl_and_array_have_equivalent_portable_fingerprints(tmp_path):
    a = example(expected=None, tags=["support"])
    b = {"id": "02", "input": None, "expected": True}
    source = tmp_path / "suite.jsonl"
    source.write_text(json.dumps(a) + "\n\n" + json.dumps(b), encoding="utf-8-sig")
    cases = load_cases(source)
    assert [case["id"] for case in cases] == ["receipt", "02"]
    assert cases[1]["tags"] == []
    assert grade(cases[0], None) == [
        {"name": "expected", "passed": True, "score": 1.0, "weight": 1.0}
    ]
    assert json.loads(json.dumps(cases)) == cases
    equivalent = load_cases(write_json(tmp_path, a, {**b, "tags": [], "checks": []}))
    assert fingerprint(cases) == fingerprint(equivalent)
    assert fingerprint(cases) != fingerprint(reversed(cases))
    equivalent[0]["expected"] = False
    assert fingerprint(cases) != fingerprint(equivalent)


def test_strict_json_and_partial_credit_are_separate_from_pass_threshold():
    checks: list[dict[str, object]] = [
        {"type": "token_f1", "value": "PAY pay card", "weight": 2.5, "threshold": 0.8},
        {"type": "contains", "value": "card"},
        {"type": "contains", "value": "CARD"},
        {"type": "not_contains", "value": "private-answer"},
        {"type": "regex", "value": r"^pay\b", "name": "verb"},
        {"type": "max_length", "value": 9},
        {"type": "min_length", "value": 10},
    ]
    result = grade(example(expected="pay card", checks=checks), "pay card!")
    assert [r["passed"] for r in result] == [False, True, True, False, True, True, True, False]
    assert result[1] == {"name": "token_f1", "score": 0.8, "passed": True, "weight": 2.5}
    assert len({r["name"] for r in result}) == len(result)
    assert "private" not in json.dumps(result)
    checks[0]["threshold"] = 0.81
    assert not grade(example(checks=checks), "pay card!")[0]["passed"]


@pytest.mark.parametrize("encoded", [False, True])
def test_pointer_escaping_nulls_types_and_distinct_raw_and_parsed_views(encoded):
    body = {"a/b": [{"~1": None, "value": True, "extra": 1}]}
    output = json.dumps(body) if encoded else body
    results = grade(
        example(
            expected=body,
            checks=[
                {"path": "/a~1b/0/~01", "type": "exact", "value": None},
                {"path": "/a~1b/0/missing", "type": "exact", "value": None},
                {"path": "/a~1b/0/value", "type": "one_of", "value": [1, 0]},
                {"path": "/a~1b/00/value", "type": "one_of", "value": [True]},
                {"path": "/a~1b/0/value", "type": "one_of", "value": [True]},
                {"type": "json_subset", "value": {"a/b": [{"~1": None}]}},
                {"type": "json_subset", "value": {"a/b": [{"value": 1}]}},
                {"path": "/a~1b/0", "type": "not_contains", "value": "anything"},
            ],
        ),
        output,
    )
    assert [r["passed"] for r in results] == [
        not encoded,
        True,
        False,
        False,
        False,
        True,
        True,
        False,
        False,
    ]
    assert not grade(example(expected={"ok": 1}), {"ok": True})[0]["passed"]
    assert not grade(example(expected=1), 1.0)[0]["passed"]


@pytest.mark.parametrize(
    "output",
    [
        "{",
        '{"a":"allowed","a":"no"}',
        '{"a":"allowed","b": NaN}',
        {"unrelated": "string"},
        object(),
        float("nan"),
        None,
        ["allowed"],
    ],
)
def test_invalid_or_missing_values_do_not_pass_negative_checks(output):
    case = example(checks=[{"type": "not_contains", "path": "/a", "value": "prohibited"}])
    assert grade(case, output)[0]["score"] == 0.0


@pytest.mark.parametrize(
    "record",
    [
        {},
        example(),
        example(expected="yes", typo=True),
        example(id=" "),
        example(id="bad\nid"),
        example(expected=None, tags=["same", "same"]),
        example(expected=1, checks=None),
        example(expected=0, tags=[None]),
        example(checks=[{"type": "one_of", "value": []}]),
        example(checks=[{"type": "not_contains", "value": ""}]),
        example(checks=[{"type": "json_subset", "value": {}}]),
        example(checks=[{"type": "max_length", "value": False}]),
        example(checks=[{"type": "exact"}]),
        example(checks=[{"type": "exact", "value": 1, "path": "relative"}]),
        example(checks=[{"type": "exact", "value": 1, "path": "/bad~2"}]),
        example(checks=[{"type": "exact", "value": 1, "weight": False}]),
        example(checks=[{"type": "exact", "value": 1, "weight": 0}]),
        example(checks=[{"type": "exact", "value": 1, "threshhold": 0.5}]),
        example(checks=[{"type": "exact", "value": 1, "name": "line\nbreak"}]),
        example(checks=[{"type": "regex", "value": "["}]),
        example(checks=[{"type": "token_f1", "value": "!?"}]),
        example(checks=[{"type": "token_f1", "value": "yes", "threshold": 2}]),
        example(checks=[{"type": "python", "file": "missing.py", "function": "score"}]),
        example(checks=[{"type": "unsupported", "value": True}]),
    ],
)
def test_bad_records_never_leak_inputs(record, tmp_path):
    path = write_json(tmp_path, record)
    with pytest.raises(SuiteError) as caught:
        load_cases(path)
    assert "private-order" not in str(caught.value)


def test_preflight_rejects_duplicate_rows_and_malformed_data(tmp_path):
    record = example(expected=1)
    with pytest.raises(SuiteError, match="Duplicate case"):
        load_cases(write_json(tmp_path, record, record))
    path = tmp_path / "cases.jsonl"
    for broken in ["", "\n ", '{"id":1,"id":2}', '{"n":1e9999}', "truth", '{"n":NaN}']:
        path.write_text(broken, encoding="utf-8")
        with pytest.raises(SuiteError):
            load_cases(path)
    path.write_bytes(b"\xff")
    with pytest.raises(SuiteError):
        load_cases(path)
    with pytest.raises(SuiteError):
        load_cases(tmp_path / "absent")


def python_case():
    return example(
        checks=[
            {
                "type": "python",
                "file": "grader.py",
                "function": "test_result",
                "path": "/text",
                "threshold": 0.7,
            },
            {"type": "exact", "value": "done", "path": "/text"},
        ]
    )


def test_python_binding_is_local_immutable_and_part_of_the_fingerprint(tmp_path):
    source = tmp_path / "grader.py"
    path = write_json(tmp_path, python_case())
    original = (
        "def test_result(output, case):\n"
        "    case['input'].clear()\n"
        "    return 0.8 if output == 'done' else 0\n"
    )
    source.write_text(original, encoding="utf-8")
    old = load_cases(path)
    source.write_text(original.replace("0.8", "0.1"), encoding="utf-8")
    new = load_cases(path)
    assert old == new == json.loads(json.dumps(old))
    assert fingerprint(old) != fingerprint(new)
    assert grade(old[0], {"text": "done"})[0]["passed"]
    assert not grade(new[0], {"text": "done"})[0]["passed"]
    assert old[0]["input"] == {"id": "private-order"}
    assert grade(old[0], {})[0]["score"] == 0.0
    with pytest.raises(SuiteError):
        grade(dict(old[0]), {"text": "done"})


def test_preflight_checks_every_row_before_executing_custom_code(tmp_path):
    source = tmp_path / "grader.py"
    source.write_text("raise RuntimeError('private')", encoding="utf-8")
    with pytest.raises(SuiteError, match="Case 2"):
        load_cases(write_json(tmp_path, python_case(), example(id="next")))
    source.write_text("def test_result(only_one_argument): return True", encoding="utf-8")
    with pytest.raises(SuiteError, match="Python"):
        load_cases(write_json(tmp_path, python_case()))


@pytest.mark.parametrize(
    "body",
    [
        "return 'yes'",
        "return 2",
        "return float('nan')",
        "raise RuntimeError('private')",
        "raise SystemExit(0)",
    ],
)
def test_custom_grader_failure_is_not_a_model_score(tmp_path, body):
    source = tmp_path / "grader.py"
    source.write_text(f"def test_result(value, case): {body}", encoding="utf-8")
    [case] = load_cases(write_json(tmp_path, python_case()))
    with pytest.raises(SuiteError) as caught:
        grade(case, {"text": "done"})
    assert "private" not in str(caught.value)
