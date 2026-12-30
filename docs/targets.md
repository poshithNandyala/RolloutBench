# Connect an application or model

A release project compares two targets on the same cases. Each target receives
only the case ID, input and configured prompt. For chat APIs, only the prompt
and input become messages. Keep the dataset and graders fixed when changing a
model or prompt so you can interpret the difference.

Use `rolloutbench create` for [ready-to-edit connectors](onboarding.md), including n8n, LangGraph and the OpenAI Agents SDK. Run `rolloutbench doctor .` before sending requests. Async Python adapters run in a new event loop for each call. Create and close network clients inside that call.

From a checkout, try the [Python versus Node example](../examples/releases/code.toml).
It uses synthetic data and requires Node on your PATH. The first command loads
the project. The second runs both implementations.

```shell
rolloutbench run examples/releases/code.toml --dry-run
rolloutbench run examples/releases/code.toml --include-values
```

## Choose a target

Use any combination of the following types under `[baseline]` and `[candidate]`.
Give each a descriptive `name`. Paths resolve relative to the project TOML.
Each example below replaces one target table.

| Type | What runs for each case |
| --- | --- |
| `replay` | A previously saved response, looked up by case ID |
| `python` | A synchronous or asynchronous function in this process |
| `command` | A fresh executable in any language, using JSON on stdin and stdout |
| `http` | A JSON POST to your application |
| `ollama` | A non-streaming chat request to a local model |
| `openai` | A non-streaming request to an OpenAI-compatible Chat Completions endpoint |

Only load trusted configurations. Python modules execute during validation,
including `--dry-run`. Commands and Python code run with your user permissions
and environment. Their own logging, external calls and side effects remain
under your control. Use synthetic data and disposable backends for tests.
Avoid `--include-values` if a report could expose private input or output.

## Replay

```toml
[baseline]
type = "replay"
name = "Reviewed examples"
path = "reviewed.jsonl"
```

Supply a JSON object on each line with a unique `id` and an `output`. Every
selected case must have a record. You may also supply historical latency in
milliseconds and measured usage.

```json
{"id":"t-1","output":{"queue":"billing"},"latency_ms":412,"input_tokens":38,"output_tokens":9}
```

Replay reads the same evidence on every repetition. Use a live target to
measure variation across attempts.

## Python

```toml
[candidate]
type = "python"
name = "Router v2"
path = "router.py"
function = "route"
prompt_file = "policy.txt"
```

The callable receives the case input as its first positional argument.
RolloutBench supplies `case_id` and `prompt` by keyword when the function accepts
them. Here is a minimal adapter around an existing async application.

```python
from myapp import classify


async def route(ticket, *, prompt):
    queue = await classify(ticket, instructions=prompt)
    return {"queue": queue}
```

The default function name is `run`. A simple `def run(value)` works when
no prompt is configured. If a prompt is configured, the function must accept
`prompt=`. Each target loads its file once. Keep shared state thread-safe if
you use multiple jobs. Imports share Python's module cache. Use a separate command
for each version when both import different code under the same module name,
when you need process isolation, or when you need a hard timeout.

## Command and HTTP

```toml
[baseline]
type = "command"
name = "Local Node service"
argv = ["node", "route.mjs"]
timeout = 10

[candidate]
type = "http"
name = "Staging service"
url = "https://staging.example.com/evaluate"
api_key_env = "STAGING_TOKEN"
timeout = 15
```

Both receive this JSON shape. A command reads one UTF-8 line on stdin. An HTTP
service receives the object as the POST body with `Content-Type: application/json`.

```json
{"case_id":"t-1","input":"Where is my invoice?","prompt":""}
```

A command runs in the project directory without a shell. Put each argument in
its own array element. Write exactly one JSON value to stdout and exit zero.
Diagnostics on stderr are discarded. The equivalent HTTP response uses a
successful 2xx status and one JSON value.

Python, command and HTTP targets can return any JSON value directly.

```json
{"queue":"billing"}
```

To report measurements, wrap the value in `output`. If the application payload
already has a top-level field named `output`, wrap that payload too.

```json
{"output":{"queue":"billing"},"input_tokens":38,"output_tokens":9,"cost_usd":0.00012}
```

Only these three optional measurement fields are accepted. RolloutBench
measures live latency itself, including subprocess startup and network time.

## Model and prompt comparisons

The [local Ollama example](../examples/releases/ollama.toml) sends three
synthetic cases to the same installed model using two system prompts. To
compare models instead, set the same `prompt_file` on both targets and use
different `model` values.

```toml
[baseline]
type = "ollama"
name = "Local model"
base_url = "http://127.0.0.1:11434"
model = "llama3:latest"
prompt_file = "router.txt"
temperature = 0
seed = 7
parse_json = true

[candidate]
type = "openai"
name = "Hosted model"
base_url = "https://api.openai.com/v1"
model = "REPLACE_WITH_YOUR_MODEL_ID"
api_key_env = "OPENAI_API_KEY"
prompt_file = "router.txt"
parse_json = true
```

For either chat target, set `prompt` to literal text or `prompt_file` to a UTF-8
file. The prompt becomes a system message. A string input becomes the user
message directly. Other JSON values become compact JSON text. No template
substitution occurs. Without a prompt, the request contains only the user
message.

- **Ollama** appends `/api/chat` to the loopback origin shown above, which is
  the default. Optional integer settings include `seed`, `num_ctx`, `num_predict`
  and `num_gpu`. Use `num_gpu = 0` for CPU-only inference. Use a locally
  installed model and [disable cloud features](https://docs.ollama.com/faq)
  on the server when you need local-only inference.
- **OpenAI-compatible** appends `/chat/completions` to the base URL. Include
  the API version in that URL. The default endpoint above uses
  `OPENAI_API_KEY`. For other endpoints, no key is sent unless you specify
  `api_key_env`. Choose a model that accepts the settings you supply.
  [Chat Completions request format](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)
- **Output parsing** defaults to plain response text. With `parse_json = true`,
  request a JSON object explicitly in the prompt. The client sets
  [Ollama JSON format](https://docs.ollama.com/api/chat) or OpenAI-compatible
  JSON object mode and parses the model text before grading. Invalid JSON
  fails the case. The optional `temperature` setting accepts 0 through 2.

## Costs and failure handling

Add both `input_per_million` and `output_per_million` to a live target for a
simple cost estimate. These illustrative rates are in USD per million tokens.

```toml
input_per_million = 0.25
output_per_million = 1.00
```

An explicit `cost_usd` wins. Otherwise both token counts and both rates must
be present. Missing information leaves the cost unknown. For tiered, cached
or tool-specific charges, return your actual cost through a custom adapter.

HTTP targets require HTTPS except on loopback. Never put credentials in a URL
or TOML file. The optional `api_key_env` names an environment variable whose
value is sent as a Bearer token. The client makes a direct request without
following redirects, forwarding credentials to a second host or retrying
errors. The response size limit is 8 MiB.

The default `timeout` is 120 seconds for a command or each HTTP socket
operation. Configuration errors stop the run before requests. Execution
errors, invalid JSON and missing required results block the release. Use a
small selection first when connecting a paid service. Each case and repetition
can trigger one call per live target.
