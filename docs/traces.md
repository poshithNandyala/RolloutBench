# Turn observed failures into regression tests

Use a small set of reviewed interactions to test your next release. Start with a
synthetic ticket. The decorator records calls locally, the importer prepares a
review queue, and a reviewer decides what each answer should have been.

## Record calls deliberately

Save this example as `collect.py` inside a private working directory, then run
`python collect.py` once.

```python
from rolloutbench.traces import capture


@capture("observations.jsonl", include_values=True, argument="ticket")
def route(ticket):
    return "sales"


route("I need a copy of my invoice.")
```

Without `include_values=True`, the decorator saves only timing and status
metadata. Use payload capture only on approved data. An error records status
without the input, response, exception text or traceback. The wrapper returns
the original response and re-raises application exceptions.

- Sync and async functions work. Wrap the function that returns the completed
  result. Generator functions are unsupported.
- Choose one argument by name. The default is the first declared argument
  other than `self`, `cls` or variadic arguments. Pass a small, sanitized JSON
  view of the request and return JSON. Other arguments are excluded.
- Set `sample_rate=0.05` for approximately 5% of calls. The default is 1.
  Capture writes synchronously, including for async functions. Measure this
  overhead before using the wrapper on a busy route.
- Use a different file for each process. In-process writes are serialized.
  New files use mode 0600 on POSIX. On Windows use a folder with private
  permissions. Create the parent directory first.
- The default `max_file_bytes` is 32 MiB. Rotate or archive the file yourself.
  A full or unwritable file produces a generic warning and drops the record.
  Large, deeply nested or unsupported payloads become metadata only. A captured
  row is limited to 64 KiB and individual strings to 16,384 characters.

## Import existing observations

```sh
rolloutbench traces import observations.jsonl --out review
```

A new directory receives a short guide and `review.jsonl`. You can also import
one object per line in this format. Optional fields are `latency_ms`,
`input_tokens`, `output_tokens` and `cost_usd`.

```json
{"input":"I need a copy of my invoice.","output":"sales","latency_ms":45.5}
```

The importer assigns local IDs and discards source IDs, proposed labels and
unknown metadata. It skips unsuccessful and unsupported calls. Metadata-only
traces have no examples to replay. The command reports counts and rejects an
empty selection. The first 1,000 usable pairs are selected by default.
`--limit` accepts 1 to 5,000. Results reflect the selected records, which can
overrepresent a particular time period or event. Split large sources into
JSONL files up to 32 MiB with lines up to 4 MiB. A `.json` file can hold one
object or an array up to 4 MiB.

### OpenTelemetry JSON

Use a local export, for example
`rolloutbench traces import otlp.json --out review-otel`. The importer accepts
[OTLP JSON](https://opentelemetry.io/docs/specs/otlp/) envelopes with
`resourceSpans[].scopeSpans[].spans[]`, individual spans or a `spans` array.
Span attributes can use OTLP key/value arrays or a flat dictionary.

It reads [GenAI message attributes](https://opentelemetry.io/blog/2026/genai-observability/)
as arrays or JSON strings. Each pair must contain one user message and one
assistant response, each with a single text part. Here is a simplified span.

```json
{
  "attributes": {
    "gen_ai.input.messages": [{"role":"user","parts":[{"type":"text","content":"Invoice copy"}]}],
    "gen_ai.output.messages": [{"role":"assistant","parts":[{"type":"text","content":"sales"}]}],
    "gen_ai.usage.input_tokens": 20,
    "gen_ai.usage.output_tokens": 4
  }
}
```

System instructions are excluded. The importer skips multi-turn exchanges,
tool-only messages, multiple choices and error spans. It can derive duration
from `startTimeUnixNano` and `endTimeUnixNano`. Only the extracted request and
response are replayed. The importer cannot reconstruct omitted context or
verify side effects. It accepts local files only and runs no collector.

## Review the proposed cases

Read every retained line locally. Rewrite any identifying details. Choose
`"decision":"skip"` to discard a row or `"decision":"approve"` to use it.
Approved rows need an independently chosen `expected` value or
[built-in checks](datasets.md). Leave `observed` as the sanitized historical
answer. Python graders and model judge checks are rejected during this review
process. You can configure them separately in a trusted project after review.

For the ticket example the historical answer was wrong. Replace the single
line in `review/review.jsonl` with the following reviewed case.

```json
{"id":"trace-000001","input":"I need a copy of my invoice.","observed":"sales","decision":"approve","expected":"billing"}
```

```sh
rolloutbench traces build review
rolloutbench run review/project/bench.toml
```

Pending decisions block the export. The build creates a fresh `project` folder.
Use `--out` to choose a different new folder. Both replay targets initially
contain the **same historical observations** so you can check the rubric.
Here both sides fail and the release is blocked. This self-check does not
evaluate any new application.

Replace `review/project/candidate.jsonl` with the following single line and
rerun the same command. This time the report should show one fix.

```json
{"id":"trace-000001","output":"billing"}
```

For a live comparison, retain the reviewed baseline and
[configure a candidate](targets.md) in `bench.toml`. Review your suite before
sending any data to an endpoint. Lock reviewed cases and thresholds using
[release checks](releases.md#freeze-the-evaluation-used-by-ci).

## Keep sensitive data local

The scrubber masks common credential and personal-data fields, email addresses,
phone-like strings, URLs and common token patterns. It can miss names, addresses,
unusual secrets or context that identifies someone. It can also mask harmless
numbers. Review every field before reuse. Apply your own allowlist before
capture and avoid raw support histories. Keep trace files, review folders and
generated projects out of version control until reviewed. Apply access controls
and a retention period appropriate for your application. Deleting a report
does not remove its source data.
