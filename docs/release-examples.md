# Compare agent releases

Start with the offline example to see a release fail and pass. Then use a
local model to compare prompts or run two implementations of the same tool.
Use `python -m pip install .` from the repository root in an active Python 3.11+
virtual environment to install the CLI.

| Example | What runs | Extra requirements |
| --- | --- | --- |
| [Support desk](../rolloutbench/assets/starter/bench.toml) | Twelve synthetic requests with fixed answers | None |
| [Ticket routing](../examples/releases/ollama.toml) | Two prompts on one local model | Ollama with a local model |
| [Delivery quotes](../examples/releases/code.toml) | One Python function and one Node command | Node.js on your PATH |

The examples use synthetic inputs. The CLI omits input, expected values and
target outputs from saved reports by default. Here we use `--include-values`
to make them inspectable. `--open` opens the local report in your browser.
Omit it in CI. `--out` chooses a results directory and defaults to
`.runs/releases`.

## Find the change that blocked a release

Create a starter folder and run the comparison.

```sh
rolloutbench new example
rolloutbench run example/bench.toml --include-values --open
```

The first run **intentionally exits with code 1**. Desk v2 fast accepts returns
on day 30, fixing one error. It introduces three regressions, including returns
on day 31. Both cost and latency fall in the simulated data. Neither change
overrides the configured release checks.

Look at `pending-charge`. The candidate selects `explain_hold` but tells the
customer it requested a refund. The check on `/action` passes. The one on
`/reply` fails. A partially correct answer earns partial credit but still fails
the case.

Run the repaired version against the same baseline.

```sh
rolloutbench run example/fixed.toml --include-values --open
```

| Candidate | Passed | New failures | Fixes relative to Desk v1 |
| --- | ---: | ---: | ---: |
| Desk v2 fast | 9/12 | 3 | 1 |
| Desk v2.1 | 12/12 | 0 | 1 |

To compare **the two candidates** directly, list the saved runs. Replace
`FAST_ID` and `FIXED_ID` with their run IDs, in that order.

```sh
rolloutbench history --project "Support desk"
rolloutbench diff FAST_ID FIXED_ID --include-values --open
```

The diff shows three fixes because its starting point is now Desk v2 fast.
It reuses the recorded grades without calling either target.

All measurements and prices in this example are synthetic. The
[starter notes](../rolloutbench/assets/starter/README.md) explain how to replace
the fixtures. Replay evaluates recorded outputs. To test whether an agent
actually performed a requested operation, use a [disposable world](guide.md)
and examine its state.

## Compare two prompts on one model

Run this example from the repository root with Ollama listening on
`http://127.0.0.1:11434`. The [configuration](../examples/releases/ollama.toml)
uses the locally installed `llama3:latest` tag and CPU inference. If your tag
differs, edit `model` under both targets. For a different local port, set
`base_url` under both targets. The example sends only the system prompt and the
case input to the model.

Validate the configuration before making local requests. The dry run checks
the files and settings. The second command contacts Ollama.

```sh
rolloutbench run examples/releases/ollama.toml --dry-run
rolloutbench run examples/releases/ollama.toml --include-values --open
```

Three tickets and two prompts produce six chat requests. The candidate adds a
rule that prioritizes the immediate blocker. In `blocked-login`, someone
cannot sign in to download an invoice. The expected queue is `access` even
though the request also mentions billing. The grader checks `/queue`, so a
missing or incorrect queue fails.

Results depend on the installed model and runtime. To investigate consistency,
try `--repeat 3` for 18 requests. Both `--jobs` and `--repeat` default to 1.
Keep one worker for a single local model and treat this small dataset as a
smoke test. Replaying identical saved answers cannot measure model variation.

## Compare code across languages

A support team is moving its delivery quote tool from Python to Node. Standard
delivery is free when the discounted subtotal reaches 5,000 cents. Express
delivery and pickup have separate prices.

```sh
rolloutbench run examples/releases/code.toml --include-values --open
```

The [Python baseline](../examples/releases/baseline.py) checks the subtotal
before a coupon. The [Node candidate](../examples/releases/candidate.mjs)
subtracts the discount. In `coupon-below`, 5,200 cents minus 201 leaves 4,999.
The correct fee is 499 cents. Python passes five of the six cases and Node
passes all six.

The Python adapter calls `quote(input)` in process. The command adapter starts
a process for each request in the directory containing the TOML file, writes
one JSON object with `case_id`, `input` and `prompt` to standard input, and
expects one JSON value on standard output. Command latency includes process
startup. Compare the answers here, and use equivalent execution paths before
drawing conclusions about language performance.

Only run configurations, commands and custom graders you trust. They can
execute local code. Review case IDs, labels and tags before sharing reports.
