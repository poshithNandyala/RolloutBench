# Get started

RolloutBench checks whether an agent leaves a service in the right state after losing a tool response. A useful first test is a shipping agent that accidentally buys a label twice.

## Install

Use Python 3.11 or newer. If you already have a virtual environment, skip to [Install the wheel](#install-the-wheel).

### Windows PowerShell

Run these commands in your project folder.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### macOS and Linux

```sh
python3 -m venv .venv
source .venv/bin/activate
```

### Install the wheel

Install the release directly from GitHub in your active environment.

```sh
{{install}}
```

The demo runs locally with no API key. To work from source instead, clone the project and install it in editable mode.

```sh
git clone https://github.com/poshithNandyala/RolloutBench.git
cd RolloutBench
python -m pip install -e .
```

## Find the duplicate charge

```sh
rolloutbench demo
```

The first run intentionally exits with code 1. Open `.runs/demo/report.html` or [inspect the example report](../reports/regression/).

1. Select **Issues**, then the first **After write** failure.
2. In **Trace**, expand the two calls to `buy_label` on the candidate side. The second call uses a different key, so the simulated carrier treats it as a new purchase.
3. Check **Data**. Both agents say the order is ready, but the candidate spent 1,500 cents instead of the expected 750.

## Verify the repair

```sh
rolloutbench demo --fixed
```

The simulated carrier recognizes the same purchase when the agent reuses the key. All 15 comparisons pass. Open `.runs/fixed/report.html` or [view the repaired report](../reports/fixed/).

## Create a suite

```sh
rolloutbench init suite.py
rolloutbench check suite.py --include-values
```

The starter simulates a loyalty program. It should credit 50 points once. Find the retry in `candidate` that appends `"-retry"` to the key, remove the suffix and rerun the check.

**Use invented data and disposable services.** Suites run Python code in your process. The runner does not isolate networks or undo external operations. Omit `--include-values` to exclude request and response bodies from the saved files.

## Next steps

- [Connect your own Python agent](./guide/).
- [Check a real SQLite commit](./sqlite/).
- [Run a local model with Ollama](./ollama/).
- [Learn how comparisons are scored](./method/).
