# What RolloutBench measures

A tool timeout tells a caller that the reply is missing. Two different histories can produce that observation. The operation might never have started, or the caller might have lost confirmation of an operation that finished.

## How a comparison works

1. Start a fresh world for each agent. Compare visible initial state and tool names across all trials of a case. Stop if they drift.
2. Run controls. Collect the union of successful write calls from each version and each repetition, plus any targets the author pinned. The second call to `buy_label` is `buy_label#2`.
3. For each target, run the agents on fresh worlds twice. In one run, skip the tool and raise a timeout. In the other, run the tool, observe its effects, discard its reply and raise the same timeout. The injected event fires at most once per trial.
4. Compare the final state and custom completion checks. Run invariants after each executed tool, including a tool that raises, and at the end. Keep the first failing step even when a later call repairs the state.
5. Record every pair. A control and two targets give five comparisons per repetition. With both versions, that is ten isolated agent executions.

A successful write call means the tool returned normally. It might have handled a repeated request without changing anything. **The snapshot determines what effects the test can actually see.** Record an append-only event history or an outbox count when a second message or charge matters. A final status flag alone can conceal earlier work.

The first difference uses the ordered tool name, arguments, return or error, and observed changes. It helps locate a divergence. Neither matching a reference trace nor taking a particular number of steps is required to pass.

## How to interpret the results

| Result | Meaning |
| --- | --- |
| Stable | Both versions passed, or the single candidate passed. |
| Regression | The baseline passed and the candidate failed or raised. |
| Fixed | The baseline failed or raised and the candidate passed. Inspect errors before attributing a fix. |
| Persistent | Both versions failed or raised. |
| Uncovered | A planned timeout did not fire on one or both sides, or a control omitted a required successful write. |
| Failed | A single candidate failed without a baseline. |

The gate requires a passing candidate and coverage for every row. An uncovered comparison never counts as a fix. An invalid fixture, a mutated read, an unstable starting snapshot or an invalid grader produces a suite error instead of a quality score.

A target is positional within a given tool. If two agents process parcels in different orders, the second call may refer to different parcels. Inspect arguments or split those requests into separate cases. A newly added write that only one version performs is intentionally uncovered in a paired run. Verify intentional interface changes in separate single-candidate suites.

## Evidence from the included examples

These are bounded checks on synthetic tasks. They do not predict the failure rate of a production service.

| Run | Scope | Observed result |
| --- | --- | --- |
| Shipping demo | Three orders, six write targets, 15 comparisons | Each response matched. The changed retry code duplicated three label purchases. Reusing the original keys resolved all three. |
| SQLite outbox | One order, one write, three comparisons | Both versions confirmed the same order. The old retry created two outgoing events when the reply was lost. The new retry left one. |
| Local Ollama example | One ticket request, three conditions, two repetitions, 12 agent executions | The model chose the billing tool path in both versions. The old retry created two tickets in both lost-reply trials. The new retry left exactly one ticket in all six trials. |

For the local inference run, Ollama 0.30.11 served `llama3:latest` (model digest prefix `365c0bd3c000`) with temperature 0, seed 7 and CPU inference. The client determined the retry key. The model chose an operation and queue. This tests their integration. It provides no comparison of model quality. Follow the [local instructions](ollama.md) and add `--repeat 2` to rerun it.

A stochastic agent may choose a different plan on the next call. Repetitions share cases and are not a sample of independent customers. Report both trial counts and how many scenarios passed **every** repetition. A single failed repeat still fails the check.

## Design references

- [τ-bench](https://arxiv.org/abs/2406.12045) compares achieved database state with an annotated goal and examines consistency across repeated trials. Here the suite author defines the observable state and checks.
- [Retry Safety in LLM Agents](https://arxiv.org/abs/2612.22975) studies uncertain tool outcomes and the role of lookups and idempotency keys. The shipping fixture lets you inspect both approaches.
- [Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/) describes tying a stable identifier to one caller intent. The simulated carrier rejects reusing a key for a different operation.
- [Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) discusses isolated trials and the difference between a transcript and an outcome.
- [Agno issue 10366](https://github.com/agno-agi/agno/issues/10366) illustrates a related concern when a later failure restarts earlier work. RolloutBench injects at the tool boundary and does not kill or restart the agent process.

For broader fault campaigns, see [Agent Crash Test](https://github.com/pavloparaschakis/agent-crash-test) and [AgentProbe](https://github.com/chhayankjain/agentprobe-toolkit). RolloutBench focuses on a paired, before-and-after write comparison with a small Python API.
