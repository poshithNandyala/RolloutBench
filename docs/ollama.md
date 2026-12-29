# Test an agent with a local model

A customer asks for help with a missing invoice. Can the agent open a single
billing ticket if the service loses the confirmation? This example runs a real
Ollama model against a fresh, in-memory ticket service. No customer records,
ticket account, hosted inference, or API key are needed.

## Run from a checkout

Install RolloutBench from the repository root with `python -m pip install -e .`.
Start a local [Ollama server](https://docs.ollama.com/faq) with a model that
supports [structured output](https://docs.ollama.com/capabilities/structured-outputs).
Set `OLLAMA_NO_CLOUD=1` on the **server** before starting it for local-only mode.
Use `ollama list` to verify your chosen model is already installed.
The example does not download models or start services.

```shell
rolloutbench check examples/ollama_agent.py --out .runs/ollama --include-values
```

The report includes values so you can compare the synthetic ticket keys. Omit
`--include-values` for any case that might contain private data.

The following optional environment variables configure the **client**.

| Variable | Default | Purpose |
| --- | --- | --- |
| `ROLLOUTBENCH_OLLAMA_URL` | `http://127.0.0.1:11434` | Loopback HTTP origin of the local server |
| `ROLLOUTBENCH_OLLAMA_MODEL` | `llama3:latest` | Installed local model tag |
| `ROLLOUTBENCH_OLLAMA_NUM_GPU` | Server chooses | Set to `0` to run inference on the CPU |

The [agent](../examples/ollama_agent.py) sends the synthetic request text to
`/api/chat`. Its JSON schema lets the model choose a lookup or a new ticket,
and a billing or access queue. A missed lookup gives the model one more turn.
The code validates the choice before dispatch. Only the synthetic service handles
ticket references and request keys.

## Read the results

Both versions use the same model, prompt and fake service. The client retries
a timed-out write once. The only change is which idempotency key the client
sends on that retry. The baseline assigns a new key to each attempt. The
candidate keeps one key per original request. The service recognizes a repeated
key and returns the original ticket.

When the model routes the request correctly, expect these ticket counts.

| Scenario | Baseline | Candidate |
| --- | ---: | ---: |
| Normal response | 1 | 1 |
| Timeout before the service writes | 1 | 1 |
| Timeout after the service writes | 2 | 1 |

Inspect the `open_ticket` events in the last case. The first write added
`T-1` even though the caller saw a timeout. Compare the retry keys and the
resulting changes to the ticket list. An incorrect queue fails the state
check even when the count is right.

This measures the combined agent and retry code on one scenario. The **model**
selects the operation and queue. The **client** handles idempotency. Each
execution calls Ollama again with temperature 0 and seed 7. Model choices can
still vary. A normal comparison makes six model calls when each first choice
opens a ticket. Add `--repeat 3` to inspect consistency. Record the model ID
from `ollama list` and server version alongside any published result because
tags can change.

If the run shows errors before any tool calls, verify the server URL, model
tag and structured output support. The client uses a 120-second socket timeout.
A model request timeout ends the attempt without retrying a ticket. To check
the integration offline, install the development dependencies and run
`python -m pytest tests/test_ollama.py`.
