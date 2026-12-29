# Test your agent

A suite is a Python file that exports a nonempty `CASES` list and a `candidate(request, tools)` function. Add `baseline(request, tools)` to compare versions. The CLI imports the file and calls those functions. Only run code you trust.

## A small working suite

Save this as `mail.py`. A fake mail service recognizes a delivery by its key. The test checks what reached the outbox as well as the agent's response.

```python
from rolloutbench import Case, World


def setup():
    outbox = {}

    def send(recipient, key):
        if outbox.setdefault(key, recipient) != recipient:
            raise ValueError("The same key was used for a different recipient")
        return "queued"

    return World(
        writes={"send": send},
        snapshot=lambda: {"recipients": sorted(outbox.values())},
    )


def candidate(request, tools):
    key = request["message_id"]
    try:
        return tools["send"](request["recipient"], key=key)
    except TimeoutError:
        return tools["send"](request["recipient"], key=key)


CASES = [
    Case(
        "send-receipt",
        setup,
        request={"message_id": "m7", "recipient": "demo@example.invalid"},
        expected={"recipients": ["demo@example.invalid"]},
        checks={"Delivery acknowledged": lambda state, output: output == "queued"},
        targets=("send#1",),
    )
]
```

```sh
rolloutbench check mail.py --include-values
```

Expect three passing trials. To see a regression, keep a copy of the function as `baseline` and change only the candidate's retry to `key=key + "-retry"`. Open `.runs/check/report.html` and compare the two calls. To isolate that case, run

```sh
rolloutbench check mail.py --only "send-receipt::send#1::after" --include-values
```

## Connect an existing agent

Keep your normal agent loop and replace its service clients with the wrapped callables passed into `candidate`. If a framework binds tool objects when the agent is created, build a fresh agent inside this function and register the supplied tools. Calling the underlying fixture functions directly bypasses injection and recording.

```python
async def candidate(request, tools):
    agent = build_agent(send=tools["send"], find=tools["find"])
    result = await agent.run(request["text"])
    return {"outcome": result.status}
```

Your fixture must define the corresponding tools. Give it an isolated service or test database on **every** invocation. A synchronous context manager can yield the world and close resources when a run ends. See the [SQLite example](../examples/sqlite_outbox.py).

Run the following command from a checkout to inspect a real SQLite commit and an outbox row created by the same transaction.

```sh
rolloutbench check examples/sqlite_outbox.py --include-values --out .runs/sqlite
```

### Contracts

- `World(writes=..., reads=..., snapshot=...)` accepts dictionaries of named callables. A read may not change observed state. `snapshot()` must return a side-effect-free JSON object.
- Requests, arguments, return values and snapshots must be JSON-compatible with string object keys and finite numbers. The harness copies these at the tool boundary. Normalize dates, decimals, UUIDs, objects and tuples first.
- `expected` compares the complete observed state. Object key order is irrelevant. Array order and scalar types matter. Sort collections when several orders are valid.
- `checks` maps labels to synchronous functions of `(final_state, output)`. Use these for flexible goals, such as checking a count and matching a generated receipt ID. Supply `expected`, at least one check, or both.
- `invariants` maps labels to synchronous functions of `state`. Each must hold after every executed tool and at the end. For example, require that a balance never becomes negative. Each grader must return a boolean.
- `targets=("send#1",)` pins a coverage obligation in addition to automatic discovery. Tools use one-based occurrence numbers. Cases and tools use short names starting with a letter, followed by letters, digits, underscores, periods or hyphens.
- `allow_no_writes=True` permits a control with no writes. It requires a completion check. For a denial test, require both an explicit denial and an unchanged ledger. The flag alone does not prohibit a write.
- Both agents and tool callables may be sync or async. Await tools in sequence. RolloutBench rejects concurrent tool calls. In an existing event loop use `await acompare(CASES, candidate=candidate)`.

### CLI reference

| Command or option | Behavior |
| --- | --- |
| `rolloutbench init [path.py]` | Write an editable example to a new file. Defaults to `suite.py`. |
| `rolloutbench demo [--fixed]` | Run the deterministic shipping regression or its repair. |
| `rolloutbench check suite.py` | Run a trusted suite. The baseline is optional. |
| `--only NAME` | Run one case including its control and fault matrix. |
| `--only "NAME::clean"` | Run only a control. |
| `--only "NAME::tool#2::before"` | Run precisely the selected injection without repeating discovery. Use `after` to lose the response. |
| `--repeat N` | Repeat each trial N times. Each execution calls the agent again. |
| `--max-calls N` | Limit the number of tool invocations per execution. The default is 64. |
| `--out DIR` | Set an artifact directory. The four report files are replaced on a completed run. |
| `--include-values` | Include payloads in HTML and JSON for a custom suite. Only use for shareable data. |

Default directories are `.runs/check`, `.runs/demo` and `.runs/fixed`. Filtered runs append `-focus`. Always check the command's exit status. An invalid suite can leave a report from an earlier run in place.

## CI integration

Install a reviewed revision in the test environment. In a GitHub Actions job with Python and RolloutBench installed, put the summary in the job output even when the suite fails.

```yaml
- name: Test fulfillment retries
  run: rolloutbench check mail.py --out evidence
- name: Show results
  if: always() && hashFiles('evidence/summary.md') != ''
  shell: bash
  run: cat evidence/summary.md >> "$GITHUB_STEP_SUMMARY"
```

Exit **0** means every candidate trial passed and all required coverage was present. Exit **1** means the evaluation found a failing or uncovered trial. Exit **2** indicates a command, fixture or configuration error. Use a fresh output directory for each CI job. Run your usual pytest suite alongside this check.

## Data boundaries

The runner executes in the current process. It provides no network isolation, filesystem isolation or wall-clock timeout. The call budget limits instrumented invocations, so configure client timeouts and a job-level deadline as well. Use synthetic data and disposable tools.

The Python `Report` object and `report.to_dict()` contain full evidence. Use `report.to_dict(include_values=False)` to omit payloads. File export via `report.write("evidence")` omits values by default. Descriptions, case names, tool names, suite paths, check labels, exception type names and counts can still identify a project. Review them before sharing.

See [the method](method.md) for how trials are paired and counted.
