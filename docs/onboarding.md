# Create your first evaluation

Use Python 3.11 or newer. In a virtual environment, install from the root of
the RolloutBench checkout and start the interactive guide.

```shell
python -m pip install .
rolloutbench create
```

Choose a new or empty directory, then pick a template by number or name. Press
Enter to accept the defaults. The guide writes editable files locally. It
never installs extra packages, requests credentials, contacts providers or
starts a service. Existing files stay untouched.

## See a release decision first

```sh
rolloutbench start
```

This one command runs two versions of the bundled support example against the same baseline. One update fails three previously passing cases. The repair passes all twelve. **Run history** in the report lets you switch between them. The command uses recorded outputs, reads no project from your working directory, and saves a standalone report under `.runs/start`. It exits successfully when it reproduces the expected block and repair. Use `run` to enforce a real release decision in CI.

An interactive terminal opens the dashboard. Use `--no-open` to just write the file, `--open` to explicitly open it, or `--out FOLDER` to change the output directory. The portable app accepts the same arguments after `python rolloutbench.pyz`.

## Create and inspect a project

```sh
rolloutbench create workflow -t n8n --open
rolloutbench doctor workflow
```

Use `--open` with any starter to run its recorded sample immediately. The local HTML report includes the synthetic inputs and outputs. It stays in the new project's `.runs/samples` folder. The command makes no calls to your actual workflow. It also leaves your normal release history separate. Running `rolloutbench run workflow` later uses `workflow/bench.toml` and can contact a real service. Verify the configuration before doing that.

You can also [preview and download the generated files](https://poshithnandyala.github.io/RolloutBench/#quickstart). Each ZIP unpacks to an `evaluation` folder. Extract into a fresh directory. With RolloutBench installed, choose the offline example below for your template.

## Try both outcomes offline

These commands skip the menu. Use them from a directory where `evaluation`
does not already contain files.

```shell
rolloutbench create evaluation --template replay
cd evaluation
rolloutbench doctor .
rolloutbench run bench.toml --include-values --open
rolloutbench run regression.toml --include-values --open
```

The first comparison fixes a routing mistake. A customer who cannot sign in
to see an invoice needs account access before a billing specialist can help.
The second comparison reverses the change, restoring the bug. Expect a
blocked release and exit code 1. Inspect the `login` case to see what changed.
The sample contains only synthetic data. Leave off `--include-values` for
private workloads and omit `--open` in a headless terminal.

## Choose a connector

Run `rolloutbench create --list` to see every template. To preview the files
without creating a project, use
`rolloutbench create example --template n8n --dry-run`. Supplying
`--template` skips all prompts. Use `--yes` for default settings in scripts.
With no terminal attached, the default template is `replay`.

| Template | What you get | What the real test needs |
| --- | --- | --- |
| `replay` | Two sets of recorded answers and a regression | Python only |
| `python` | An editable `route(ticket)` function | Python only |
| `command` | A JSON stdin and stdout adapter in `router.mjs` | Node.js on PATH |
| `http` | A local sample server and a JSON POST client | Run `python server.py` in another terminal |
| `n8n` | An importable, inactive workflow with a Webhook and Code node | A disposable n8n workflow |
| `langgraph` | A compiled local graph with a routing node | The `langgraph` package |
| `openai-agents` | An asynchronous SDK agent with tracing disabled | The `openai-agents` package and `OPENAI_API_KEY` |
| `ollama` | A system prompt and a local chat client | An installed model and a local Ollama server |
| `openai` | A Chat Completions target | `OPENAI_API_KEY` for the default hosted endpoint |
| `judge` | Recorded replies, two grading rubrics and sample labels | Your Ollama model or OpenAI-compatible endpoint |

Every connector includes an independent offline check. From the generated
directory, run these commands in order.

```shell
rolloutbench run smoke.toml --include-values --open
rolloutbench doctor .
rolloutbench run bench.toml --dry-run
```

The first command compares recorded output. A passing smoke test verifies the
evaluation harness. Use `bench.toml` to exercise the actual integration.

**Doctor** checks local files, dataset IDs, replay coverage, gate settings and
known dependencies without executing project Python or contacting a service.
Pass a directory or a TOML file. Use `--json` for machine-readable results.
Exit code 1 means at least one local check failed. A warning alone does not
block. Doctor cannot verify that a server is running or a key is accepted.

**A run with `--dry-run`** loads trusted project code and validates target
configuration. It sends no benchmark requests. Verify the endpoint and cost
before starting a real run. Hosted models may bill for each request.

## Connect an agent

For the LangGraph or OpenAI Agents SDK template, install the optional
dependency into the same environment as RolloutBench. The generated
`requirements.txt` includes only the relevant framework.

```shell
python -m pip install -r requirements.txt
rolloutbench doctor .
rolloutbench run bench.toml --dry-run
rolloutbench run bench.toml --open
```

The [LangGraph starter](https://docs.langchain.com/oss/python/langgraph/graph-api)
runs a small deterministic graph. Replace the compiled graph in `agent.py`
with your workflow. Keep the adapter's return value aligned with your
dataset. The [OpenAI Agents SDK starter](https://openai.github.io/openai-agents-python/quickstart/)
uses `Runner.run` and records final output and token counts. Configure the key
in your environment before a live SDK run. Never paste keys into the wizard.

For local model comparisons, select a model tag already shown by
`ollama list`. The optional URL is the server origin.

```shell
rolloutbench create local-test -t ollama --model llama3:latest --url http://127.0.0.1:11434
```

The **AI grading** menu asks who should grade each answer. Choose your installed Ollama model or your own OpenAI-compatible endpoint. RolloutBench provides the evaluation software. The model runs on your machine or with the service you configure. There is no shared RolloutBench key. For a hosted judge, set `REVIEW_API_KEY` in your environment. Your provider receives the input, selected output, rubric and optional reference. API charges may apply.

```sh
rolloutbench create review -t judge --judge-provider openai --model YOUR_MODEL_ID
```

For a different compatible provider, add `--url https://your-host.example/v1`. Review the generated URL before using a key. The [judge guide](judges.md) covers combining AI grading with deterministic rules.

The local judge template also uses `--model` and `--url`. From its generated folder,
inspect the four synthetic labels before using them to check judge behavior.

```shell
rolloutbench calibrate bench.toml --labels labels.jsonl --dry-run
rolloutbench calibrate bench.toml --labels labels.jsonl
```

The second command calls the local judge. Replace the sample labels with
human-reviewed examples from your own tasks before relying on the grading
threshold.

## Connect a webhook

```shell
rolloutbench create workflow-test -t n8n
cd workflow-test
rolloutbench run smoke.toml --include-values
```

1. Import `workflow.json` into a local n8n test instance. Inspect both nodes.
   The sample starts inactive and only routes synthetic messages.
2. Publish the local workflow. Copy the production webhook URL into
   `bench.toml`. A temporary test URL may stop listening between cases.
3. Keep the [Webhook node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.webhook/)
   on **POST**, **When Last Node Finishes** and **First Entry JSON**.
4. Run `rolloutbench run bench.toml --only login --open`. Expect `access` for
   this case. Remove `--only login` for the complete suite.

For an existing workflow, supply its test endpoint with `--url` at creation.
Keep the sample on loopback. For remote services, use HTTPS and configure
authentication before exposing an endpoint. Set `api_key_env` in the
candidate table to the **name** of an environment variable when the service
uses Bearer authentication. Keep credentials out of the URL and project files.

The HTTP, command and n8n templates use the same JSON contract. A request
looks like this.

```json
{"case_id":"login","input":"I cannot sign in to see my invoice.","prompt":""}
```

The grader expects a single result object such as `{"output":"access"}`.
Return the object directly from the final n8n node. The complete
[target guide](targets.md) explains custom outputs, token counts and costs.
Adapt `cases.jsonl` and the recorded baseline together, keeping IDs aligned.
