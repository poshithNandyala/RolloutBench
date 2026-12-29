# [RolloutBench](https://poshithnandyala.github.io/RolloutBench/)

[![CI](https://github.com/poshithNandyala/RolloutBench/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/poshithNandyala/RolloutBench/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-276477)](pyproject.toml)
[![MIT license](https://img.shields.io/badge/license-MIT-067268)](LICENSE)

**What broke when you changed the model, prompt, tool or agent code?**

Run both releases on the same inputs. RolloutBench shows exactly which cases got worse, which got better, and how quality, latency and cost changed. Use the result to block a deployment in CI or investigate individual responses in a local dashboard.

[Live demo](https://poshithnandyala.github.io/RolloutBench/#demo) · [Dashboard](https://poshithnandyala.github.io/RolloutBench/dashboard/) · [Get started](#run-your-first-comparison) · [Documentation](https://poshithnandyala.github.io/RolloutBench/docs/) · [Downloads](https://github.com/poshithNandyala/RolloutBench/releases)

## Run your first comparison

Use Python 3.11 or newer in a virtual environment. The offline starter needs no API key, model download or external service.

```sh
python -m pip install https://github.com/poshithNandyala/RolloutBench/archive/refs/tags/v0.3.0.zip
rolloutbench new evaluation
rolloutbench run evaluation/bench.toml --include-values --open
```

**The first comparison deliberately exits with code 1.** A faster support agent fixes one mistake and introduces three more. Inspect `pending-charge` to see a correct action paired with an incorrect explanation. The requests, timings, usage and costs in this example are synthetic.

```sh
rolloutbench run evaluation/fixed.toml --include-values --open
```

All 12 cases now pass. Use **Run history** and **Compare against** to compare any compatible saved candidates. The dashboard runs offline. Open `.runs/releases/dashboard.html` or download the [sample comparison](https://github.com/poshithNandyala/RolloutBench/releases/download/v0.3.0/release-dashboard.html).

![RolloutBench dashboard with the three support regressions, a scored rubric and side-by-side answers](docs/dashboard.png)

## Test a real change

Replace either target in `bench.toml`. Keep a fixed dataset in version control and rerun it whenever your system changes. Each run writes JSON, JUnit XML, Markdown and a standalone HTML report. Payloads are omitted unless you request them.

| Change | Try it |
| --- | --- |
| New model or prompt | [Ollama and OpenAI-compatible APIs](docs/targets.md) |
| Python or async agent | [Function adapter](docs/targets.md#python) |
| Another language, framework or service | [Command and HTTP adapters](docs/targets.md#command-and-http) |
| Recorded responses | [Replay JSONL](docs/targets.md#replay) |
| New grading policy | [Weighted rubrics and custom Python checks](docs/datasets.md) |
| CI thresholds and offline comparisons | [Project reference](docs/releases.md) |
| Retry logic and observable side effects | [Stateful tool tests](docs/guide.md) · [Interactive tool report](https://poshithnandyala.github.io/RolloutBench/reports/regression/) |

From an installed checkout, compare a Python and Node implementation of the same pricing policy. Then compare two prompts against a local Ollama model if you have one installed.

```sh
rolloutbench run examples/releases/code.toml --include-values --open
rolloutbench run examples/releases/ollama.toml --include-values --open
```

See the [example walkthrough](docs/release-examples.md) for setup, expected results and limitations. To avoid making a second set of model calls, use `rolloutbench history` and `rolloutbench diff OLD_ID NEW_ID`.

## Protect the release decision

Pin the reviewed dataset, rubric, baseline and thresholds once. Keep the lock under independent review and pass it to CI on every candidate change.

```sh
rolloutbench lock evaluation/bench.toml
rolloutbench run evaluation/fixed.toml --lock evaluation/bench.lock.json --no-html
```

A locked run rejects a partial selection or a changed policy before calling a target. [Set separate rules for critical workflows](docs/releases.md#protect-critical-workflows), such as permissions or billing, so a good average cannot hide a failure there.

To reproduce a large offline check, run `python scripts/scale_check.py --cases 100000` from a checkout. It verifies that a single injected error in the last row blocks the release. This measures synthetic replay and scoring. A production launch also needs application-specific load tests, monitoring, staged deployment and a rollback plan.

## Test the effects of tool calls

The carrier takes payment for a shipping label. The reply gets lost. The agent retries with a new request ID and tells the customer their order is ready.

| What the agent experienced | Original postage | Changed retry code | Repaired retry code |
| --- | ---: | ---: | ---: |
| Normal reply | $7.50 | $7.50 | $7.50 |
| Timeout before the carrier ran | $7.50 | $7.50 | $7.50 |
| Timeout after the carrier ran | $7.50 | **$15.00** | $7.50 |

All three agents returned the **same confirmation**. The [shipping fixture](rolloutbench/demo.py) records each purchase, so a second charge fails the test even when the final reply looks right.

![An offline comparison of two shipping agents. The trace shows a second label purchase where the old agent looked up the first one.](docs/report.png)

### Run the timeout example

From the checkout, use Python 3.11 or newer. The demo runs without installation, credentials, a server or a model download.

```sh
git clone https://github.com/poshithNandyala/RolloutBench.git
cd RolloutBench
python -m rolloutbench demo
```

**The demo deliberately exits with code 1.** Open [the generated report](#read-the-tool-trace) at `.runs/demo/report.html`. Select **Issues** to inspect the three regressions. Open **Trace** and compare the keys on calls 1 and 2.

```sh
python -m rolloutbench demo --fixed
```

The repaired version reuses the same key for the same purchase. All 15 comparisons now pass. The second report lives in `.runs/fixed/report.html` so you can compare the two.

### Test your own tool calls

Install inside a virtual environment. Create an editable test suite with a loyalty-credit example.

```sh
python -m pip install .
rolloutbench init suite.py
rolloutbench check suite.py --include-values
```

The starter intentionally credits 100 points on a lost reply. Edit the retry in `candidate` to reuse the original key and rerun the check. Then replace the example with your own agent and local tools.

For pytest, import your suite and treat the entire fault matrix as one assertion.

```python
from rolloutbench import compare
from suite import CASES, baseline, candidate


def test_retry_behavior():
    report = compare(CASES, baseline=baseline, candidate=candidate)
    report.assert_passed()
```

A single `candidate` works too. Each new control run discovers write targets. Pin important ones explicitly to catch code that silently skips work.

| If you want to… | Start here |
| --- | --- |
| Write a test from scratch or use async tools | [Integration guide](docs/guide.md) |
| Check an order update and its outgoing messages | [SQLite transaction and outbox](examples/sqlite_outbox.py) |
| Exercise a real tool-calling model on localhost | [Ollama ticket agent](docs/ollama.md) |
| Add a pull request check | [CI recipe](docs/guide.md#ci-integration) |
| Understand the measurements and their limits | [Method and evidence](docs/method.md) |

### Read the tool trace

- **Overview** shows failed conditions and the exact difference between expected and observed state.
- **Trace** shows each tool call, the first difference between releases and what changed at each step.
- **Data** shows the request, replies and snapshots when explicitly included. The demo uses synthetic data and includes them automatically.

Each run creates a self-contained HTML file, `results.json`, `junit.xml` and `summary.md`. A missing injection fails the check. A rerun executes the agent again. Viewing the report only reads saved evidence.

```sh
rolloutbench demo --only "single-parcel::buy_label#1::after"
rolloutbench check suite.py --repeat 3 --out .runs/review
```

## Scope and data handling

The release runner grades the values your adapters return. To verify external effects directly, use the Python tool harness with disposable implementations. It works with synchronous or asynchronous agents that call tools sequentially. Use a different test setup for parallel tools, real network partitions, process crashes or online traffic.

**Only run trusted projects, datasets and suites.** They can execute code and send requests to configured endpoints. Keep production APIs, real payments and customer records out of your fixtures. By default, custom reports omit arguments, outputs and state values. Review metadata such as tool names and check labels before sharing.

[Contributions](CONTRIBUTING.md) are welcome. A minimal regression with synthetic data makes an especially useful issue.

[MIT license](LICENSE) · [Geist font license](rolloutbench/assets/fonts/OFL.txt)
