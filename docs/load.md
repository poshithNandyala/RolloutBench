# Profile a staging candidate

Use `rolloutbench load` to measure a small, controlled sample of application calls. It cycles through the inputs in your project's dataset and invokes the candidate. A successful call means the adapter returned normally. Use `rolloutbench run` separately to check answer quality and compare releases.

**Only profile a staging system you are authorized to test.** Review the trusted project and use disposable, read-only or idempotent tools. Repeated inputs can produce duplicate writes and API charges. The profiler requires `--allow-live` before loading any project code. It rejects replay candidates.

## A local example without a model

In a new directory, save this as `bench.toml`. The baseline and candidate use the same Python adapter so the project also works with the release command.

```toml
project = "Local routing"
dataset = "cases.jsonl"

[baseline]
type = "python"
path = "router.py"

[candidate]
type = "python"
path = "router.py"
```

Save the following two records as `cases.jsonl`.

```jsonl
{"id":"payment","input":"Please send an invoice","expected":"billing"}
{"id":"parcel","input":"Track my parcel","expected":"delivery"}
```

Save this function as `router.py`. It uses a short artificial delay to demonstrate overlapping calls. All work stays in the local process.

```python
import time


def run(request):
    time.sleep(0.12)
    return "billing" if "invoice" in request.lower() else "delivery"
```

Run the sample once. Use a new report filename for each additional run.

```sh
rolloutbench load bench.toml --allow-live --requests 8 --concurrency 2 --max-rps 10 --max-p95-ms 500 --out sample.json
```

This example measures the local function and its artificial delay. To measure a service, configure your own approved candidate and repeat with limits appropriate for that environment.

## Controls

| Option | Behavior |
| --- | --- |
| `--requests` | Required. Total call count from 1 to 500. The profiler performs no automatic retries. |
| `--concurrency` | Required. Maximum simultaneous requests from 1 to 8, no greater than the call count. |
| `--max-rps` | Spaces request starts across the entire process. Defaults to 5 starts per second and accepts 0.2 through 20. |
| `--max-seconds` | Stops admitting calls after this duration and checks total elapsed time. Defaults to 60 seconds, with a maximum of 600. |
| `--max-error-rate` | Maximum failed fraction from 0 to 1. Defaults to zero. At least one request must succeed. |
| `--max-p95-ms` | Optional upper bound on the 95th percentile of request durations. |
| `--min-success-rps` | Optional lower bound on successful calls per second. |
| `--max-cost-usd` | Optional spending check based on reported candidate costs. Missing cost data blocks the check. |
| `--lock` | Verify a previously reviewed project lock before sending requests. |
| `--out` | Write aggregate JSON to a new file in an existing directory. Inputs, outputs and exception messages are omitted. |

The cost check stops admitting calls when reported spending reaches the budget or a cost observation is missing. **Charges can exceed this amount.** Requests already in flight can finish, and cost information arrives after each response. Set any hard spending limit with the provider. Use a small first sample.

The time limit governs admission. Workers wait for in-flight calls to finish and report overruns. Set timeouts on the target itself, especially for Python code that can block. Each thread calls the same candidate adapter, so its implementation must support concurrent use. The configured baseline and graders are prepared but receive no requests. Trusted import-time code still executes.

## Read the report

The command exits with 0 for a completed passing profile, 1 for a failed performance check or incomplete sample, and 2 for a configuration or file error. A short run with only a subset of the requested calls cannot pass.

- `summary.rps` counts all completions divided by elapsed seconds. `success_rps` counts successful completions over the same interval. These measured rates can exceed the start-rate setting in a short sample because the first call starts immediately.
- `p50_ms`, `p95_ms` and `p99_ms` use nearest-rank percentiles over successful and failed calls. Latency measures adapter execution, including transport and response decoding, and excludes time waiting for the next admission slot.
- `windows` groups completions by one-second offsets. Empty intervals are omitted. The last interval uses its actual duration. Compare the overall rate alongside individual windows, especially for short runs.
- `cost_usd` is unknown when any call has missing cost data. `cost_observations` shows how many calls supplied costs.

Small samples can expose obvious failures. Tail estimates from a handful of requests are noisy, so compare equivalent runs before attributing a change to a new release.
