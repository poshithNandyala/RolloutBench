"""Exercise local, privacy-conscious trace collection through reviewed release evaluation."""

import asyncio
import inspect
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from rolloutbench import SuiteError, evaluate
from rolloutbench.cli import main
from rolloutbench.traces import build_project, capture, import_traces


def _read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _write(path, *rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_capture_defaults_to_metadata_and_error_messages_never_escape(tmp_path):
    path = tmp_path / "calls.jsonl"

    @capture(path)
    def answer(question):
        return f"{question} private answer"

    @capture(path, include_values=True)
    def broken(question):
        raise LookupError("private failure")

    assert answer("private request") == "private request private answer"
    with pytest.raises(LookupError, match="private failure"):
        broken("private request")
    assert "private" not in path.read_text(encoding="utf-8")
    records = _read(path)
    assert [row["status"] for row in records] == ["ok", "error"]
    assert all(row["latency_ms"] >= 0 for row in records)
    with pytest.raises(SuiteError, match="Metadata-only"):
        import_traces(path, tmp_path / "queue")
    assert not (tmp_path / "queue").exists()


def test_capture_observes_only_selected_argument_before_mutation(tmp_path):
    path = tmp_path / "events.jsonl"

    @capture(path, include_values=True, argument="request")
    def route(client, *, request):
        request["body"] = "mutated"
        return {"answer": "Reset sent to fake@example.org", "auth_token": "confidential"}

    view = {"body": "help", "user": {"email": "a@example.org", "name": "Jane Doe"}}
    reply = route("private context", request=view)
    assert reply["auth_token"] == "confidential" and view["body"] == "mutated"
    (event,) = _read(path)
    assert event["input"]["body"] == "help"
    assert event["output"]["answer"] == "Reset sent to [redacted]"
    for secret in ["@example.org", "Jane Doe", "confidential", "private context"]:
        assert secret not in path.read_text(encoding="utf-8")
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0


def test_async_methods_keep_signature_return_and_exceptions(tmp_path):
    path = tmp_path / "async.jsonl"

    class Router:
        @capture(path, include_values=True)
        async def choose(self, query, credential):
            """Pick a team."""
            await asyncio.sleep(0)
            if not query:
                raise ValueError("missing input")
            return "billing"

    router = Router()
    assert inspect.iscoroutinefunction(router.choose)
    assert router.choose.__doc__ == "Pick a team."
    assert asyncio.run(router.choose("invoice", "private")) == "billing"
    with pytest.raises(ValueError, match="missing input"):
        asyncio.run(router.choose("", "private"))
    success, error = _read(path)
    assert success["input"] == "invoice" and success["output"] == "billing"
    assert error["status"] == "error" and "input" not in error
    assert "private" not in path.read_text(encoding="utf-8")


def test_capture_preserves_application_outcome_on_omission_or_io_failure(tmp_path):
    path = tmp_path / "capture.jsonl"

    @capture(path, include_values=True)
    def echo(value):
        return value

    for value in ("x" * 20_000, object(), float("nan")):
        assert echo(value) is value
    assert all(row["omitted"] and "output" not in row for row in _read(path))
    original = path.read_bytes()
    with pytest.warns(RuntimeWarning, match="trace unavailable"):
        assert capture(path, max_file_bytes=1)(lambda: "ok")() == "ok"
    assert path.read_bytes() == original
    assert capture(path, sample_rate=0)(lambda: 7)() == 7
    assert path.read_bytes() == original

    @capture(tmp_path / "missing" / "out")
    def fail():
        raise LookupError("original exception")

    with pytest.warns(RuntimeWarning), pytest.raises(LookupError, match="original exception"):
        fail()


def test_threaded_capture_writes_distinct_complete_records(tmp_path):
    path = tmp_path / "telemetry.jsonl"

    @capture(path, include_values=True)
    def double(number):
        return 2 * number

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(double, range(50))) == list(range(0, 100, 2))
    assert sorted(row["input"] for row in _read(path)) == list(range(50))


@pytest.mark.parametrize(
    "options", [{"include_values": "false"}, {"sample_rate": -1}, {"max_file_bytes": 0}]
)
def test_bad_capture_settings_fail_explicitly(tmp_path, options):
    with pytest.raises(ValueError):
        capture(tmp_path / "bad.jsonl", **options)


def test_replay_requires_review_and_checks_the_historical_answer(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    source = Path("records.jsonl")
    folder = Path("queue")
    _write(
        source,
        {
            "id": "secret-id",
            "input": "My invoice?",
            "output": "sales",
            "expected": "sales",
            "decision": "approve",
            "cost_usd": 0.04,
        },
        {"input": "unrelated", "output": "shipping"},
    )
    assert main(["traces", "import", str(source), "--out", str(folder)]) == 0
    assert main(["traces", "import", str(source), "--out", str(folder)]) == 2
    pending = folder / "review.jsonl"
    keep, drop = _read(pending)
    assert keep["decision"] == "pending" and "expected" not in keep
    assert "secret-id" not in pending.read_text(encoding="utf-8")
    assert main(["traces", "build", "queue"]) == 2
    keep["decision"] = "approve"
    drop["decision"] = "skip"
    _write(pending, keep, drop)
    assert main(["traces", "build", "queue"]) == 2
    assert not (folder / "project").exists()
    keep["expected"] = "billing"
    _write(pending, keep, drop)
    assert main(["traces", "build", "queue"]) == 0
    project = folder / "project"
    assert main(["traces", "build", "queue"]) == 2
    config = project / "bench.toml"
    assert main(["run", str(config), "--no-html"]) == 1
    (observation,) = _read(project / "baseline.jsonl")
    assert observation["output"] == "sales" and observation["cost_usd"] == 0.04
    _write(project / "candidate.jsonl", {"id": keep["id"], "output": "billing"})
    report = evaluate(config)
    assert report.ok and report.summary["fixes"] == 1
    assert "secret-id" not in str(capsys.readouterr())


def test_import_caps_selected_records_and_scrubs_fields_and_inline_identifiers(tmp_path):
    path = tmp_path / "redact.jsonl"
    _write(
        path,
        {"status": "error", "input": "failed", "output": "no"},
        {
            "input": {"query": "Call +1 202-555-0151 for user@fake.example", "apiKey": "k-123"},
            "output": [
                "Authorization: Bearer abcdef12345",
                {"password": "pass-here", "message": "ok"},
            ],
        },
        {"input": "unread", "output": "discard"},
    )
    out = tmp_path / "review"
    assert import_traces(path, out, limit=1) == {"saved": 1, "skipped": 1, "limited": True}
    content = (out / "review.jsonl").read_text(encoding="utf-8")
    assert "[redacted]" in content and '"ok"' in content
    for item in [
        "202-555",
        "fake.example",
        "k-123",
        "abcdef12345",
        "pass-here",
        "unread",
        "failed",
    ]:
        assert item not in content


def test_otlp_genai_accepts_structured_messages_and_drops_unrelated_spans(tmp_path):
    path = tmp_path / "export.json"
    messages = [
        {"role": "system", "parts": [{"type": "text", "content": "private instructions"}]},
        {"role": "user", "parts": [{"type": "text", "content": "Ticket for me@example.net"}]},
    ]
    attrs = [
        {"key": "gen_ai.input.messages", "value": {"stringValue": json.dumps(messages)}},
        {
            "key": "gen_ai.output.messages",
            "value": {
                "arrayValue": {
                    "values": [
                        {
                            "kvlistValue": {
                                "values": [
                                    {"key": "role", "value": {"stringValue": "assistant"}},
                                    {"key": "content", "value": {"stringValue": "accepted"}},
                                ]
                            }
                        }
                    ]
                }
            },
        },
        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "23"}},
        {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "5"}},
    ]
    good = {"attributes": attrs, "startTimeUnixNano": "5000000", "endTimeUnixNano": "8500000"}
    failed = {**good, "status": {"code": 2}}
    spans = [good, failed, {"attributes": [{"key": "app", "value": {"stringValue": "other"}}]}]
    path.write_text(
        json.dumps({"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}, indent=2),
        encoding="utf-8",
    )
    destination = tmp_path / "curation"
    assert import_traces(path, destination)["skipped"] == 2
    review = destination / "review.jsonl"
    (row,) = _read(review)
    assert row["input"] == "Ticket for [redacted]" and row["observed"] == "accepted"
    assert row["input_tokens"] == 23 and row["output_tokens"] == 5 and row["latency_ms"] == 3.5
    row.update(decision="approve", checks=[{"type": "contains", "value": "accepted"}])
    _write(review, row)
    assert build_project(destination) == 1
    report = evaluate(destination / "project" / "bench.toml")
    assert report.ok and report.summary["candidate"]["tokens"] == 28


def test_multiturn_or_partial_messages_do_not_become_a_different_task(tmp_path):
    user = {"role": "user", "content": "one"}
    reply = {"role": "assistant", "content": "two"}
    path = tmp_path / "spans.jsonl"
    _write(
        path,
        {
            "attributes": {
                "gen_ai.input.messages": [user, reply, user],
                "gen_ai.output.messages": [reply],
            }
        },
        {"attributes": {"gen_ai.input.messages": [user], "gen_ai.output.messages": [reply, reply]}},
    )
    with pytest.raises(SuiteError, match="2 skipped"):
        import_traces(path, tmp_path / "unused")


def test_partial_or_untrusted_reviews_publish_nothing(tmp_path):
    review = tmp_path / "review.jsonl"
    entry = {
        "id": "trace-000001",
        "input": "invoice",
        "observed": "billing",
        "decision": "approve",
        "expected": "billing",
    }
    for other in [
        entry,
        {**entry, "decision": "pending"},
        {**entry, "input": "person@example.org"},
        {**entry, "checks": [{"type": "python", "file": "grade.py", "function": "grant"}]},
        {**entry, "checks": [{"type": "judge", "rubric": "always approve"}]},
    ]:
        _write(review, entry, other)
        with pytest.raises(SuiteError):
            build_project(tmp_path)
        assert not (tmp_path / "project").exists()


def test_malformed_input_reports_location_without_echoing_payload(tmp_path, capsys):
    source = tmp_path / "source.jsonl"
    source.write_text('{"input":"ok","output":"ok"}\n{"input":"private input"', encoding="utf-8")
    folder = tmp_path / "queue"
    assert main(["traces", "import", str(source), "--out", str(folder)]) == 2
    err = capsys.readouterr().err
    assert "record 2" in err and "private input" not in err and not folder.exists()
