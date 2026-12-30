# Test an AI release

RolloutBench runs two targets on the same cases and grades them independently. A target may be a model, a Python function, another executable, a service or previously recorded responses. A release can improve the average and still break an important case. Check the individual regressions before relaxing a threshold.

Start with the [offline example](release-examples.md), then use this guide for your project. For a checkout, install with `python -m pip install -e .` inside a Python 3.11+ environment. The installed runner has no third-party runtime dependencies.

## Make a project

Run `rolloutbench create` for the [setup wizard](onboarding.md), or `rolloutbench new evaluation` for the 12-case website demo. This creates two project files, one dataset and three sets of recorded answers. The runner refuses to overwrite an existing directory. Commit the configuration, synthetic test inputs and grading rules to your repository. Keep credentials and private run artifacts out of version control.

For example, a support team might compare two prompts on one local model. The following project uses the three [ticket routing cases](../examples/releases/routing.jsonl). Save it as `bench.toml` next to `routing.jsonl`. Set both model names to a tag installed on your Ollama server.

```toml
project = "Ticket routing"
dataset = "routing.jsonl"
repeat = 1
jobs = 1

[baseline]
type = "ollama"
name = "Original routing"
model = "llama3:latest"
prompt = 'Route the ticket. Return JSON with a queue of billing, shipping or access.'
parse_json = true
temperature = 0

[candidate]
type = "ollama"
name = "Prioritize sign-in"
model = "llama3:latest"
prompt = 'Route the ticket. Choose access first for sign-in problems. Return JSON with a queue of billing, shipping or access.'
parse_json = true
temperature = 0

[gates]
max_regressions = 0
min_pass_rate = 1.0
```

To isolate a model change, keep the prompt identical and change only `model`. To compare complete applications, use [Python, HTTP or command targets](targets.md). To evaluate factual or task-specific properties, write [custom grading rules](datasets.md). The release runner checks returned values. A claim that a refund succeeded cannot prove money moved. For observable effects, expose state from disposable tools or add [tool fault tests](guide.md).

## Execute the comparison

Inside a project, `rolloutbench run` reads `bench.toml`. From the parent folder, `rolloutbench run evaluation` and `rolloutbench run evaluation/bench.toml` mean the same thing. `rolloutbench lock evaluation` writes `evaluation/bench.lock.json`. To explore a regression without loading your project, run `rolloutbench start`.

### Machine-readable output

```sh
rolloutbench run evaluation --dry-run --json
rolloutbench run evaluation --no-html --json > comparison.json
rolloutbench diff OLD_ID NEW_ID --json > changes.json
```

A dry run emits the validated plan, including the number of case pairs and planned judge requests. A completed run or diff prints a single JSON record matching its saved `results.json`. It still writes the normal evidence files. Use `--no-html` to skip rendering. Inputs, outputs and judge explanations stay out of the JSON unless you explicitly request `--include-values`. Check names, tags and model identifiers remain visible.

Check the exit code as well as the JSON. A policy block returns 1 with a complete report. A configuration failure returns 2 with diagnostics on stderr. `--json` and `--open` are mutually exclusive. Interactive runs show progress as pairs finish.

### Command examples

All file references in TOML are relative to the project file. Output paths are relative to your working directory. Run these commands in a shell where the installed CLI is available.

```sh
rolloutbench run bench.toml --dry-run
rolloutbench run bench.toml --include-values --open
rolloutbench run bench.toml --only blocked-login --repeat 3
rolloutbench run bench.toml --tag shipping
```

- `--dry-run` checks the configuration and datasets without invoking a target. It loads trusted Python modules and grader files, which can execute top-level code. It cannot verify remote availability.
- `--only` and `--tag` restrict the run. Both apply when combined. A filtered run says nothing about excluded cases.
- `--repeat N` repeats each case N times. Compare **Passed every trial** against the pass rate to spot inconsistent results. A replay repeats the saved answer and supplies no evidence about variability.
- `--jobs N` allows up to 64 case pairs in flight. Both targets within a pair run sequentially. New runs alternate which version goes first. Default concurrency is one. Use isolated state and thread-safe adapters when increasing it. Watch provider rate limits and costs.
- `--out DIR` sets the history root, defaulting to `.runs/releases`. Use the same directory with `history`, `dashboard`, `diff` and `--baseline-run`.
- `--include-values` includes input, expected values and target outputs. Without it, records retain IDs, tags, target names, check names, scores, error categories, usage and timings. Prompt text and API keys are never required in the dashboard. Inspect metadata before sharing.
- `--open` opens the local dashboard in a browser. Omit it in CI.

A complete run with two live targets makes `2 × cases × repeat` target invocations. An agent may make more than one underlying API call. There is no implicit retry of a failed model request. Use disposable services. The runner does not isolate Python code or undo external writes.

## Decide whether to ship

Each trial receives the weighted mean of its check scores, between zero and one. A passing trial must meet every check's threshold. The dashboard's quality score is the arithmetic mean of trial scores. Pass rate counts passing trials. An execution error scores zero, is displayed separately and always blocks the release, even when the baseline errored.

| Baseline | Candidate | Classification |
| --- | --- | --- |
| Pass | Fail | Regression |
| Fail | Pass | Fix |
| Pass | Pass | Stable |
| Fail | Fail | Persistent failure |
| Error on either side | Any | Execution error |

Configure thresholds in `[gates]`. Only the first two gates are enabled by default. Omit unused optional thresholds. A missing measurement required by a configured gate blocks the release.

| Setting | Meaning |
| --- | --- |
| `max_regressions` | Maximum newly failing trial pairs, default 0 |
| `min_pass_rate` | Minimum passing fraction, default 1.0 |
| `min_score` | Minimum mean candidate score, 0 to 1 |
| `max_score_drop` | Maximum absolute drop in mean score, for example 0.02 |
| `max_pass_rate_drop` | Maximum absolute drop in pass fraction |
| `max_p95_ms` | Maximum candidate p95 in milliseconds |
| `max_p95_increase_pct` | Maximum relative p95 growth, for example 10 for ten percent |
| `max_cost_usd` | Maximum total candidate cost for this run |
| `max_cost_increase_pct` | Maximum relative growth in total cost |
| `max_tokens` | Maximum combined candidate input and output tokens |

Limits include equality. Latency uses a monotonic clock and includes adapter work, process startup, network time and cold starts. The p95 is the observation at rank `ceil(0.95 × trials)` in ascending order. For a small sample it can equal the maximum. A replay uses supplied timing. Treat samples collected under different loads or with different adapter types cautiously.

Cost uses explicit `cost_usd` or [configured token rates](targets.md). The CLI never guesses prices. A token total, cost total or latency metric is unknown if any trial lacks the corresponding observation. A positive value over a zero baseline has no defined percentage increase. A zero-to-zero change is zero. These checks run after evaluation and cannot stop a provider from billing calls already made.

## Protect critical workflows

An acceptable average can hide regressions in a small group. Give sensitive cases a shared tag such as `permissions` in the dataset. Add the following table to the starter project after `[gates]`.

```toml
[gates.slices.permissions]
min_cases = 2
min_pass_rate = 1.0
min_consistency = 1.0
max_regressions = 0
max_new_check_failures = 0
```

Global and tag-specific checks must all pass. A missing tag blocks the release. Tags can overlap. Both levels support `min_score`, `min_pass_rate`, `max_p95_ms`, `max_regressions` and these additional checks.

- `min_cases` counts distinct cases. Repeating one case cannot satisfy a larger coverage minimum.
- `min_consistency` is the fraction of distinct cases that pass every repetition.
- `max_new_check_failures` counts individual named checks that changed from passing to failing. It can detect a new error even when the same case already failed a different check.

### Freeze the evaluation used by CI

Create the lock once on the reviewed project. Keep it in a trusted location with independent review. Do not generate a replacement from the candidate branch in the same job that verifies it.

```sh
rolloutbench lock evaluation/bench.toml
rolloutbench run evaluation/fixed.toml --lock evaluation/bench.lock.json --no-html
```

The first command writes a new JSON lock and refuses to overwrite one. The second checks project name, full dataset and grader fingerprint, distinct case count, repeat count, configured thresholds, baseline identity and candidate adapter type. It allows changes to the candidate code, model or prompt. Filtered runs and saved baselines are rejected in locked mode. A mismatch exits with code 2 before target calls. In Python, use `evaluate("evaluation/fixed.toml", lock="evaluation/bench.lock.json")`.

The lock checks reproducibility. It cannot authenticate a file, prevent untrusted project code from executing, or pin a remote server's behavior. Target revisions cover configuration and files referenced by `path` or `prompt_file`. Keep imported dependencies, command executables, provider versions, test infrastructure and the CI workflow under separate review.

Use `--no-html` for larger CI jobs that need only JSON, Markdown and JUnit. It skips both HTML outputs. Generate a dashboard later with `rolloutbench dashboard --limit 1`. The engine keeps evaluated rows in memory. Parallel jobs submit bounded batches. Size the runner for the dataset and response sizes, especially when saving values.

## Compare against history

```sh
rolloutbench history --project "Ticket routing" --limit 10
rolloutbench dashboard --open
rolloutbench run bench.toml --baseline-run PREVIOUS_ID
rolloutbench diff PREVIOUS_ID CURRENT_ID
```

Replace the IDs with those printed by `history`. A directory containing `results.json` or the JSON file itself also works. Saved candidates retain their scores even when outputs were omitted.

- `--baseline-run` uses the prior candidate as the baseline and calls only the new candidate. The old endpoint and its credentials are unnecessary.
- `diff` compares two saved candidates using the newer command argument's configured thresholds. It sends no requests. The result has its own ID and both source IDs. Include `--include-values` if you intend to retain any originally saved outputs.
- Both require matching project name, ordered dataset selection, rubric content, trial IDs and repeat count. The dataset fingerprint includes directly referenced custom grader source and the configured [AI judge](judges.md) when used. Dependency versions, imported helper files, model weights and server state are outside that fingerprint. Record them separately for reproducibility.
- A prior run with candidate execution errors is ineligible as a baseline. An ordinary failing score remains comparable.
- The offline dashboard opens the latest run. Use **Run history** to select another, **Compare against** to preview a compatible saved candidate as baseline, and **Release checks** to inspect limits. **Import runs** reads local release JSON files into that tab. A preview changes no saved decision.

Each run gets a fresh directory containing `summary.md`, `results.json`, `junit.xml` and a standalone `report.html`. The separate `dashboard.html` in the history root contains the latest 30 runs by default, including any previously saved sensitive outputs. Share individual reviewed artifacts. Use `rolloutbench dashboard --limit N --project NAME` to regenerate a smaller view. Files stay on disk until you remove them.

## CI and Python

Exit code 0 means all configured gates passed. Code 1 blocks the release, including execution errors or incomplete required measurements. Code 2 signals a configuration, command or file error. JUnit emits one test per gate to reflect the configured policy. Inspect individual trials in JSON or HTML.

In a job with your repository checked out and Python 3.11+ installed, point the CLI at a trusted project. Never give unreviewed code production credentials.

```yaml
- name: Install RolloutBench
  run: python -m pip install https://github.com/poshithNandyala/RolloutBench/releases/download/v0.5.0/rolloutbench-0.5.0-py3-none-any.whl
- name: Compare releases
  run: rolloutbench run evaluation/bench.toml --out evidence
- name: Summarize results on Linux
  if: always()
  run: |
    for summary in evidence/*/summary.md; do
      if test -f "$summary"; then cat "$summary" >> "$GITHUB_STEP_SUMMARY"; fi
    done
```

Run the same gate in pytest.

```python
from rolloutbench import evaluate


def test_release():
    report = evaluate("evaluation/bench.toml")
    report.write(".runs/ci")
    report.assert_passed()
```

The in-memory report includes responses. `report.to_dict()` and `report.write()` redact values by default. Use `compare_saved(previous, current)` on two report dictionaries for offline comparisons.

## Larger releases

Build a reviewed dataset from [traces](traces.md) and measure [judge agreement](judges.md) before running the suite. Split independent trials with [shard and merge](distributed.md). Check [staging performance](load.md), collect [team approvals](workspace.md) and try a [canary plan](canary.md) before connecting real deployment hooks.
