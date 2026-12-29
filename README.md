# [RolloutBench](https://poshithnandyala.github.io/RolloutBench/)

[![CI](https://github.com/poshithNandyala/RolloutBench/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/poshithNandyala/RolloutBench/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-276477)](pyproject.toml)
[![MIT license](https://img.shields.io/badge/license-MIT-067268)](LICENSE)

**Does your agent do the work twice when a tool times out?**

RolloutBench runs your Python agent against disposable tools. It injects the same timeout on either side of each write, compares two versions, and shows the exact step where their effects diverge. The standard library is the only runtime dependency.

[Interactive demo](https://poshithnandyala.github.io/RolloutBench/#demo) · [Quickstart](https://poshithnandyala.github.io/RolloutBench/#quickstart) · [Documentation](https://poshithnandyala.github.io/RolloutBench/docs/) · [Releases](https://github.com/poshithNandyala/RolloutBench/releases)

## The bug a transcript can miss

The carrier takes payment for a shipping label. The reply gets lost. The agent retries with a new request ID and tells the customer their order is ready.

| What the agent experienced | Original postage | Changed retry code | Repaired retry code |
| --- | ---: | ---: | ---: |
| Normal reply | $7.50 | $7.50 | $7.50 |
| Timeout before the carrier ran | $7.50 | $7.50 | $7.50 |
| Timeout after the carrier ran | $7.50 | **$15.00** | $7.50 |

All three agents returned the **same confirmation**. The [shipping fixture](rolloutbench/demo.py) records each purchase, so a second charge fails the test even when the final reply looks right.

![An offline comparison of two shipping agents. The trace shows a second label purchase where the old agent looked up the first one.](docs/report.png)

## Try it

From the checkout, use Python 3.11 or newer. The demo runs without installation, credentials, a server or a model download.

```sh
git clone https://github.com/poshithNandyala/RolloutBench.git
cd RolloutBench
python -m rolloutbench demo
```

**The demo deliberately exits with code 1.** Open [the generated report](#read-the-report) at `.runs/demo/report.html`. Select **Issues** to inspect the three regressions. Open **Trace** and compare the keys on calls 1 and 2.

```sh
python -m rolloutbench demo --fixed
```

The repaired version reuses the same key for the same purchase. All 15 comparisons now pass. The second report lives in `.runs/fixed/report.html` so you can compare the two.

## Test your own code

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

## Read the report

- **Overview** shows failed conditions and the exact difference between expected and observed state.
- **Trace** shows each tool call, the first difference between releases and what changed at each step.
- **Data** shows the request, replies and snapshots when explicitly included. The demo uses synthetic data and includes them automatically.

Each run creates a self-contained HTML file, `results.json`, `junit.xml` and `summary.md`. A missing injection fails the check. A rerun executes the agent again. Viewing the report only reads saved evidence.

```sh
rolloutbench demo --only "single-parcel::buy_label#1::after"
rolloutbench check suite.py --repeat 3 --out .runs/review
```

## Where it fits

Use this when you own a Python agent's tool boundary and can supply disposable implementations. It works with synchronous or asynchronous agents that call tools sequentially. Use a different test setup for parallel tools, real network partitions, process crashes or online traffic.

**Suites execute trusted Python code.** The harness calls whatever you provide. Keep production APIs, real payments and customer records out of your fixtures. By default, custom reports omit arguments, outputs and state values. Review metadata such as tool names and check labels before sharing.

[Contributions](CONTRIBUTING.md) are welcome. A small example of a retry failure with an observable consequence makes an especially useful issue.

[MIT license](LICENSE)
