# Promote or roll back a canary

A passing evaluation can still miss production problems. Use `rolloutbench canary`
to check error rates, sample counts and p95 latency before increasing traffic.
RolloutBench runs four **trusted local programs**. Your programs own the traffic
change, metric query and recovery. The default command validates the plan
without running any of them.

## Try a local simulation

With Node.js and RolloutBench installed, run the
[delivery quote comparison](release-examples.md) from the repository root.

```sh
rolloutbench run examples/releases/code.toml
```

Open the new `.runs/releases/RUN_ID/results.json`. Review the passing result
and copy `candidate.revision` into `plan.toml`. Replace `RUN_ID` in the commands
below with the actual directory name. For production plans, also put
`dataset_hash = "..."` next to `revision` using the approved dataset's hash.

```toml
project = "Delivery quotes"
revision = "REPLACE_ME"

[policy]
windows = 2
interval_seconds = 0
timeout_seconds = 10
min_samples = 100
max_error_rate = 0.01
max_p95_ms = 250

[hooks]
start = ["python", "simulate.py"]
measure = ["python", "simulate.py"]
promote = ["python", "simulate.py"]
rollback = ["python", "simulate.py"]
```

Save `simulate.py` beside the plan. This simulation only appends to a local log
and emits synthetic measurements. It never routes traffic.

```python
import json
import sys

event = json.load(sys.stdin)
with open("simulation.log", "a", encoding="utf-8") as log:
    print(event["attempt_id"], event["phase"], event["window"], file=log)

if event["phase"] == "measure":
    sample = {key: event[key] for key in ("attempt_id", "revision", "window")}
    errors = 3 if event["window"] == 2 else 0
    print(json.dumps({**sample, "samples": 100, "errors": errors, "p95_ms": 190}))
```

Inspect the plan, then explicitly apply **the simulation only**.

```sh
rolloutbench canary plan.toml --report .runs/releases/RUN_ID
rolloutbench canary plan.toml --report .runs/releases/RUN_ID --apply
```

The first command leaves no log. The second exits with code 1. The second
window has a 3% error rate, over the 1% limit. The log ends with `rollback`.
Change the line setting `errors` to `errors = 0`, run the second command again,
and check that the new attempt ends with `promote`.

## Keep the release and deployment tied together

The command reads either the release folder or its `results.json`. It checks
the saved evidence and recalculates the release verdict. It rejects a blocked
run, an adapter error, a filtered run, an offline diff or a replay candidate.
Use a full [release run](releases.md) with approved gates. The project name
and the 12-character candidate revision must match the plan. If present, the
dataset hash must match too. Protect reports and plans from unauthorized edits.

The revision fingerprints target configuration and any direct `path` and
`prompt_file` contents. It cannot identify every deployed artifact. A command
can reference scripts through `argv`, a server can change behind a URL, and a
model alias can move. In your deployment system, bind the run ID and revision
to the exact immutable build, model and prompt that passed. Verify that binding
and the report's freshness in the start hook. Reject an unknown binding.

## Implement the hooks

Each hook runs as an argument array with the plan directory as its working
directory. RolloutBench does no shell interpolation. Use trusted executable
paths and a controlled environment. Batch files are unsupported. The hook
inherits the environment, so grant only required permissions. Keep credentials
out of plans, arguments, measurements and logs. Treat hooks as privileged code.

Each invocation receives one UTF-8 JSON object on stdin. Here is a shortened
example for the first measurement.

```json
{
  "project": "Delivery quotes",
  "run_id": "20261229T145035Z-03582d941b",
  "revision": "7db24dce98fb",
  "dataset_hash": "example",
  "attempt_id": "4acb802bd6fb4265aad474d279a03a58",
  "phase": "measure",
  "window": 1,
  "windows": 2,
  "interval_seconds": 30
}
```

All hooks must exit zero to signal success. Only `measure` returns data.
The CLI discards stderr and other hooks' stdout. It prints aggregate metrics
and status without echoing hook arguments or raw output.

| Phase | Hook responsibility |
| --- | --- |
| `start` | Acquire an exclusive deployment lease, save the previous version, direct a small fraction of traffic to the verified build and confirm the change. |
| `measure` | Read one fresh, complete, disjoint window of canary traffic. Return a single JSON object on stdout. |
| `promote` | Verify the active attempt still owns the lease, shift traffic to the approved build and verify the final state. |
| `rollback` | Restore and verify the previous state for this attempt, even if start or promotion partially succeeded. Safely handle a start that did nothing. |

The attempt ID is new for every application. The window number starts at 1,
and is 0 outside measurements. Echo `attempt_id`, `revision` and `window` in
each measurement. Use integer request and error counts, and a finite,
nonnegative p95 duration in milliseconds. Keep the response within 64 KiB.

```json
{"attempt_id":"4acb802bd6fb4265aad474d279a03a58","revision":"7db24dce98fb","window":1,"samples":120,"errors":1,"p95_ms":190}
```

Configure 1 to 60 windows. Before each measurement the runner waits
`interval_seconds` (0 to 3,600 seconds). Choose a realistic window and
account for telemetry delay. Zero suits a simulation or a hook that waits
for a complete window itself. Each invocation has its own `timeout_seconds`
(0.05 to 300 seconds). Keep work in the foreground and set internal deadlines.

Every window must meet `min_samples` and keep both `errors / samples` and
`p95_ms` at or below the configured limits. Never substitute zero for a missing
measurement. Return a failure if the source cannot isolate the active build,
if data is stale or if the window is incomplete. The CLI checks identifiers
but cannot independently verify the underlying traffic.

## Respond to failures

With `--apply`, RolloutBench attempts rollback on a failed start, failed or
invalid measurement, policy violation, failed promotion, timeout or keyboard
interrupt. This includes ambiguous outcomes where a hook might have changed
traffic before it failed.

| Exit | Meaning |
| --- | --- |
| 0 | Plan validated, or promotion hook succeeded with `--apply`. |
| 1 | Canary stopped and the rollback hook reported success. |
| 2 | Invalid plan or release evidence. No hooks ran. |
| 3 | **Rollback failed.** Verify traffic immediately and restore manually. |

Run one controller per environment. Store recovery state durably and make
mutations idempotent per attempt. A terminated runner, lost host, detached
child process or unavailable rollback service can leave a partial rollout.
Configure an independent expiry or recovery mechanism on the deployment
platform. Exercise that recovery path in staging before routing user traffic.
