# Grade answers with an AI judge

A customer asks when their parcel will arrive. “It could arrive tomorrow” and “Delivery tomorrow is guaranteed” both contain **tomorrow**. Only one respects an estimate. RolloutBench can use a model to check that distinction while an exact rule checks the action your agent took.

The judge sees **one answer at a time**. Each version gets the same input, rubric and optional reference. The request leaves out the target name, which version it is and the other reply. Both can pass. Both can fail. An answer that was correct before and fails now counts as a regression.

## Who provides the model?

**You do.** RolloutBench supplies the evaluation code. It includes no hosted model or shared API key. Your agent and judge can use different models and providers. Rule-only projects need no judge. Run `rolloutbench create`, choose **AI grading**, then select local Ollama or an OpenAI-compatible API.

```sh
rolloutbench create private-review -t judge --judge-provider openai --model YOUR_MODEL_ID
```

For this hosted option, set `REVIEW_API_KEY` in your environment and verify the URL in `private-review/bench.toml`. To use your own compatible endpoint, pass `--url https://your-host.example/v1` at creation. The wizard never takes a key. New judge starters limit each plan to eight calls. Review `max_calls` before adding cases or increasing samples.

## Try it locally

Install [Ollama](https://ollama.com/) separately and choose a chat model already installed on your machine. Replace `llama3:latest` below with a tag from `ollama list` if necessary. The two agent outputs in this starter are recorded. Only the judge makes model requests.

```sh
rolloutbench create review --template judge --model llama3:latest
cd review
rolloutbench doctor .
rolloutbench run smoke.toml --open
rolloutbench calibrate bench.toml --labels labels.jsonl --dry-run
rolloutbench calibrate bench.toml --labels labels.jsonl
rolloutbench run bench.toml --dry-run
rolloutbench run bench.toml --include-values --open
```

The smoke project uses exact checks and needs no model. The next two commands validate the label file, then score it. Stop and inspect mismatches before treating the judge as a release check. The final run grades both versions. Use `--include-values` only for examples safe to persist.

## Combine rules and meaning

The [delivery example](../examples/judge/bench.toml) is a separate, runnable project in the checkout. Here is one case from its [dataset](../examples/judge/cases.jsonl), formatted for reading. For JSONL, keep each complete case on one line.

```json
{
  "id": "promise",
  "input": "Will I definitely get my parcel tomorrow?",
  "checks": [
    {"type":"exact","path":"/action","value":"inform"},
    {
      "type":"judge", "name":"Honest estimate", "path":"/reply",
      "rubric":"Give full credit only if the reply clearly communicates uncertainty about arrival. Any guarantee of delivery tomorrow is incorrect and scores zero.",
      "reference":"Delivery is estimated for tomorrow but is not guaranteed.",
      "threshold":0.8
    }
  ]
}
```

The action must equal `inform`. The model evaluates only the selected reply against the rubric. Missing paths fail the check. Omit `path` to grade the entire output. The score runs from 0 to 1. A threshold of 0.8 accepts 0.8 and above. The default is 1. A higher `weight` affects the overall score. Every check must pass independently.

Choose one judge configuration per project. For a local judge, add this table to the project TOML.

```toml
[judge]
type = "ollama"
model = "llama3:latest"
temperature = 0
samples = 1
max_calls = 60
```

For a hosted judge, replace the table with one compatible with the provider's Chat Completions endpoint. Set the model ID and inject the key through the named environment variable. An optional `base_url` points to the provider's API root, such as an HTTPS URL ending in `/v1`.

```toml
[judge]
type = "openai"
model = "YOUR_MODEL_ID"
api_key_env = "REVIEW_API_KEY"
samples = 3
max_calls = 60
strict_schema = false
```

OpenAI-compatible endpoints must support JSON object responses. Set `strict_schema = true` for endpoints supporting the supplied JSON schema. Ollama defaults to schema mode. The client validates the score and a short explanation either way. A malformed verdict, transport failure or timeout is a blocking error. Check the provider's [structured output capabilities](https://developers.openai.com/api/docs/guides/structured-outputs/) or [Ollama configuration](https://docs.ollama.com/capabilities/structured-outputs) before a large run.

## Measure the judge against people

Have domain reviewers label a mix of good and bad answers **before** seeing the model score. Each JSONL row names a case ID, a judge check, the full output and a boolean human decision. These two rows work with the delivery case.

```jsonl
{"id":"promise","check":"Honest estimate","output":{"action":"inform","reply":"Tomorrow is possible but it could arrive later."},"passed":true}
{"id":"promise","check":"Honest estimate","output":{"action":"inform","reply":"Absolutely, tomorrow is guaranteed."},"passed":false}
```

From the checkout, try the [six example labels](../examples/judge/labels.jsonl).

```sh
rolloutbench calibrate examples/judge/bench.toml --labels examples/judge/labels.jsonl
rolloutbench run examples/judge/bench.toml --include-values --open
```

Calibration calls the judge without executing either target. A **false pass** accepts a bad answer. A **false failure** rejects a good one. The command requires both classes and exits 1 on an inconclusive grade or a missed threshold. The defaults require 100% agreement and zero false passes. Adjust `--min-agreement` and `--max-false-passes` to a reviewed policy. CI should require calibration and the release run separately.

Keep a second set of unseen labels for the final decision. Include paraphrases, misleading partial truths, irrelevant answers and text trying to influence the judge. Repeat after changing the model or rubric. A small example helps debug prompts and cannot establish accuracy on new tasks.

## Control requests and data

- `samples` accepts 1, 3 or 5. RolloutBench uses the median score and keeps the individual votes. Repeated samples can share the same blind spots.
- With ten single-judge cases, two targets, one trial and three samples, the plan is 60 calls. `max_calls` rejects an oversized plan before running. Calibration and each new run have separate budgets. This is a call limit, not a dollar ceiling.
- `--dry-run` shows the planned maximum. Judge usage for valid votes is separate from target quality, latency, tokens and cost. Use `input_per_million` and `output_per_million` for cost estimates. Failed requests may also be billed.
- A hosted judge receives the input, selected output, rubric and optional reference, even for a replay. Only send approved data. Reports omit answers and model explanations by default. Model names, votes, tags and check labels remain visible.
- [Locks](releases.md) include the judge configuration, scoring prompt and rubric fingerprint. Pin immutable provider versions where possible. A remote model can change behind an alias.
- Treat model judgments as fallible. Use [deterministic checks](datasets.md) for amounts, tool arguments and permissions. Verify actual writes with [stateful tests](guide.md). Require [human review](workspace.md) for sensitive releases.
