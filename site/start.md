# Get started

Run two versions of an AI application on the same requests. See which answers got worse, what improved and whether the change passes your release checks. [Explore the sample dashboard](../dashboard/) or run it locally with Python 3.11 or newer.

## Install

Create a virtual environment in your project directory. If you already have one active, skip to [Install RolloutBench](#install-rolloutbench).

### Windows PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### macOS and Linux

```sh
python3 -m venv .venv
source .venv/bin/activate
```

### Install RolloutBench

Install the tagged source archive in your active environment. Pip downloads the build tools and installs the command.

```sh
{{install}}
rolloutbench start
```

The dashboard shows the blocked update first. Open **Run history** and choose **Desk v2.1** to inspect the fix. The 12-case walkthrough runs offline, needs no key and stores its own report. Add `--no-open` in a headless environment.

### Pick a starter

```sh
rolloutbench create --open
```

Choose a new directory and one of [ten templates](onboarding.md). Every template includes an offline check. Run `rolloutbench doctor .` from the new directory to check your configuration before contacting a provider. To follow the website demo below, use a separate directory.

### Run a single file

[Download the portable Python app]({{portable}}). Use Python 3.11 or newer. Replace `rolloutbench` in any example with `python rolloutbench.pyz` from the download directory. Optional frameworks still need to be installed in the same Python environment.

```sh
python rolloutbench.pyz start
```

### Install the wheel

The project site mirrors the published wheel. Pip checks the download against the release checksum below.

```sh
{{wheel}}
```

### Work from a checkout

For the examples that use files under `examples/`, clone the project and run the following commands in your virtual environment.

```sh
git clone https://github.com/poshithNandyala/RolloutBench.git
cd RolloutBench
python -m pip install -e .
```

## Compare two releases

Choose a new folder name for the starter. It includes 12 synthetic support requests, named checks and recorded answers. All timing, usage and pricing figures in this example are invented.

```sh
rolloutbench new evaluation
rolloutbench run evaluation/bench.toml --include-values --open
```

**The first run intentionally exits with code 1.** Desk v1 passes 11 cases and Desk v2 fast passes 9. The new version replies faster in this simulation, but three previously passing cases fail.

1. Open `pending-charge`. The new agent identifies a pending card hold correctly but tells the customer it requested a refund.
2. Compare `return-day-30` and `return-day-31`. The new version fixes the last eligible day and also approves returns a day too late.
3. Inspect **Release checks**. The project requires all cases to pass with zero regressions.

Now test the correction against the same Desk v1 baseline.

```sh
rolloutbench run evaluation/fixed.toml --include-values --open
```

All 12 cases pass. In **Run history**, select Desk v2.1 and use **Compare against** to choose Desk v2 fast. You should see three fixes. [Follow the example](./examples/#find-the-change-that-blocked-a-release) to compare the saved candidates from the terminal.

Leave off `--open` in headless environments. Open `.runs/releases/dashboard.html` later. Each run has a separate `report.html`, `results.json`, `summary.md` and `junit.xml`.

## Adapt the starter

The file `evaluation/bench.toml` points to a dataset and two targets. Choose the next step that matches your application.

| Goal | What to change |
| --- | --- |
| Check your own requests | Edit [cases and grading rules](./datasets/#file-format). For replay, update the corresponding answer in each [recorded output file](./targets/#replay). |
| Test a model or prompt | Keep the cases fixed and configure [Ollama or an OpenAI-compatible API](./targets/#model-and-prompt-comparisons). |
| Compare application code | Connect a [Python function](./targets/#python), [command or HTTP endpoint](./targets/#command-and-http). |
| Guard a critical workflow | Add [tag-specific checks](./releases/#protect-critical-workflows) for cases such as permissions or payments. |

Validate the project, then try a single case before running the full dataset. The original `pending-charge` case fails. Replace that ID if you changed the dataset.

```sh
rolloutbench run evaluation/bench.toml --dry-run
rolloutbench run evaluation/bench.toml --only pending-charge
```

**Use trusted files and disposable services.** A dry run loads Python targets and graders, which can execute code. A live run can incur API charges or change external state. By default, saved reports omit request and response bodies. Use `--include-values` only for data you intend to save. The local dashboard contains multiple runs, so review individual reports before sharing them.

## Lock a release check

Use the original starter files to try this workflow. Create a lock once after reviewing the cases, grading rules, baseline and release policy.

```sh
rolloutbench lock evaluation/bench.toml
```

In CI, check the candidate against the reviewed lock. Keep the lock under independent review so a candidate change cannot silently weaken its own tests.

```sh
rolloutbench run evaluation/fixed.toml --lock evaluation/bench.lock.json --no-html
```

This full run keeps JSON, Markdown and JUnit evidence. A lock mismatch stops the run before target calls. Read [what the lock covers](./releases/#freeze-the-evaluation-used-by-ci) and the [CI example](./releases/#ci-and-python).

## Find the duplicate charge

Release comparisons check returned answers. To check what the agent actually changed, use the tool test harness. Run a simulated shipping agent against a carrier that loses the response to a label purchase.

```sh
rolloutbench demo
```

The demo intentionally exits with code 1. Open `.runs/demo/report.html` or [inspect the example report](../reports/regression/). In **Trace**, compare the keys on the two calls to `buy_label`. The second key causes a second purchase. Both agents say the order is ready, but the new version spends 1,500 cents instead of 750.

## Verify the repair

```sh
rolloutbench demo --fixed
```

The carrier recognizes a retry that reuses the original key. All 15 comparisons pass. Open `.runs/fixed/report.html` or [view the repaired report](../reports/fixed/).

## Create a suite

```sh
rolloutbench init suite.py
rolloutbench check suite.py --include-values
```

This starter credits a loyalty account twice when the first reply is lost. Remove the `"-retry"` suffix in `candidate` and run the check again. Then [connect your own agent](./guide/#connect-an-existing-agent), [test a SQLite transaction](./sqlite/) or [try a local model with tools](./ollama/).
