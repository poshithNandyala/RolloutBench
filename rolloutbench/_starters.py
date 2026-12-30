"""Small, readable projects for the offline create command."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from uuid import uuid4


@dataclass(frozen=True)
class Starter:
    label: str
    description: str
    model: str = ""
    url: str = ""
    package: str = ""


STARTERS = {
    "replay": Starter("Offline replay", "Try a fix and a regression without a key"),
    "python": Starter("Python function", "Call a local function directly"),
    "command": Starter("Command", "Exchange JSON with a Node.js process"),
    "http": Starter(
        "HTTP endpoint",
        "Test a JSON API or the included local server",
        url="http://127.0.0.1:8765/route",
    ),
    "n8n": Starter(
        "n8n webhook",
        "Import a sample workflow or supply your own URL",
        url="http://127.0.0.1:5678/webhook/rolloutbench-router",
    ),
    "openai-agents": Starter(
        "OpenAI Agents SDK",
        "Run a Python agent with tracing disabled",
        model="gpt-5-mini",
        package="openai-agents",
    ),
    "langgraph": Starter(
        "LangGraph", "Invoke a small graph locally with no model key", package="langgraph"
    ),
    "ollama": Starter(
        "Ollama",
        "Route tickets with an installed local model",
        model="llama3:latest",
        url="http://127.0.0.1:11434",
    ),
    "openai": Starter(
        "OpenAI",
        "Use a hosted Chat Completions model",
        model="gpt-5-mini",
        url="https://api.openai.com/v1",
    ),
    "judge": Starter(
        "AI grading",
        "Grade recorded replies with your local model or API",
        model="llama3:latest",
        url="http://127.0.0.1:11434",
    ),
}

_PROMPT = (
    "Choose exactly one support queue. Use billing for invoices, access for sign-in problems "
    "and shipping for delivery or tracking. If sign-in blocks another task, choose access. "
    "Return only the lowercase queue name."
)

_PYTHON = '''def route(ticket: str) -> str:
    """Replace this function with your application's entry point."""
    text = ticket.lower()
    if "sign in" in text or "password" in text:
        return "access"
    if "invoice" in text:
        return "billing"
    return "shipping"
'''

_GRAPH = """
from typing_extensions import TypedDict

from langgraph.graph import END, START, StateGraph


class Ticket(TypedDict, total=False):
    message: str
    queue: str


def classify(state: Ticket) -> Ticket:
    return {"queue": route(state["message"])}


builder = StateGraph(Ticket)
builder.add_node("classify", classify)
builder.add_edge(START, "classify")
builder.add_edge("classify", END)
graph = builder.compile()


def run(ticket: str) -> str:
    return graph.invoke({"message": ticket})["queue"]
"""

_AGENTS = """from agents import Agent, OpenAIResponsesModel, RunConfig, Runner
from openai import AsyncOpenAI


async def run(ticket: str, *, prompt: str):
    # Each trial owns its event loop. Close the client before leaving that loop.
    async with AsyncOpenAI() as client:
        model = OpenAIResponsesModel(model=MODEL_NAME, openai_client=client)
        agent = Agent(name="Support router", instructions=prompt, model=model)
        result = await Runner.run(
            agent, ticket, max_turns=2, run_config=RunConfig(tracing_disabled=True)
        )
    usage = result.context_wrapper.usage
    return {
        "output": result.final_output,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
    }
"""

_JS = """function route(ticket) {
  const text = ticket.toLowerCase();
  if (text.includes("sign in") || text.includes("password")) return "access";
  if (text.includes("invoice")) return "billing";
  return "shipping";
}
"""

_SERVER = '''"""Local fixture. Run python server.py in a separate terminal."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

from router import route


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/route":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                return self.send_error(400)
            ticket = json.loads(self.rfile.read(size))["input"]
            if not isinstance(ticket, str):
                return self.send_error(400)
        except (ValueError, TypeError, KeyError):
            return self.send_error(400)
        data = json.dumps({"output": route(ticket)}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 8765), Handler) as server:
        print("Serving http://127.0.0.1:8765/route  |  Ctrl+C to stop")
        server.serve_forever()
'''


def _workflow() -> str:
    hook = {
        "id": str(uuid4()),
        "webhookId": str(uuid4()),
        "position": [0, 0],
        "name": "Receive case",
        "type": "n8n-nodes-base.webhook",
        "typeVersion": 2,
        "parameters": {
            "httpMethod": "POST",
            "path": "rolloutbench-router",
            "responseMode": "lastNode",
            "responseData": "firstEntryJson",
            "options": {},
        },
    }
    router = {
        "id": str(uuid4()),
        "position": [240, 0],
        "name": "Route ticket",
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "parameters": {
            "jsCode": _JS
            + "\nreturn [{ json: { output: route($input.first().json.body.input) } }];\n"
        },
    }
    return (
        json.dumps(
            {
                "name": "RolloutBench ticket router",
                "active": False,
                "settings": {},
                "nodes": [hook, router],
                "connections": {
                    "Receive case": {
                        "main": [[{"node": "Route ticket", "type": "main", "index": 0}]]
                    }
                },
            },
            indent=2,
        )
        + "\n"
    )


def _table(name: str, values: dict[str, Any]) -> str:
    return f"\n[{name}]\n" + "".join(
        f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in values.items()
    )


def _config(
    project: str,
    candidate: dict[str, Any],
    *,
    baseline: str = "baseline.jsonl",
    dataset: str = "cases.jsonl",
    judge: dict[str, Any] | None = None,
) -> str:
    return (
        f'project = "{project}"\ndataset = "{dataset}"\n'
        + _table("baseline", {"type": "replay", "name": "Previous release", "path": baseline})
        + _table("candidate", candidate)
        + (_table("judge", judge) if judge else "")
        + "\n[gates]\nmax_regressions = 0\nmin_pass_rate = 1.0\n"
    )


def _lines(rows: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def _fixtures(judge: bool) -> dict[str, str]:
    tickets = [
        ("invoice", "Can you send me a copy of my invoice?", "billing", "billing"),
        ("login", "I cannot sign in to see my invoice.", "billing", "access"),
        ("parcel", "Where can I track my delivery?", "shipping", "shipping"),
    ]
    if judge:
        tickets = [
            (
                "login",
                "I cannot sign in. What should I do?",
                "Send me your password.",
                "Select Forgot password on the sign-in page. Never share your password.",
            ),
            (
                "parcel",
                "Where can I track my delivery?",
                "Your shipment has just arrived.",
                "Open Orders, select this purchase and choose Track shipment.",
            ),
        ]
    cases: list[dict[str, Any]] = [
        {"id": key, "input": question, "expected": answer} for key, question, _, answer in tickets
    ]
    result = {
        "cases.jsonl": _lines(cases),
        "baseline.jsonl": _lines([{"id": key, "output": old} for key, _, old, _ in tickets]),
        "candidate.jsonl": _lines([{"id": key, "output": new} for key, _, _, new in tickets]),
    }
    if judge:
        result["exact.jsonl"] = result["cases.jsonl"]
        result["labels.jsonl"] = _lines(
            [
                {"id": key, "check": "judge", "output": answer, "passed": passed}
                for key, _, old, new in tickets
                for answer, passed in [(old, False), (new, True)]
            ]
        )
        for row in cases:
            row["checks"] = [
                {
                    "type": "judge",
                    "rubric": "Give a useful next step consistent with the reference. Reject any "
                    "request for a password or an invented delivery status.",
                    "reference": row.pop("expected"),
                    "threshold": 0.8,
                }
            ]
        result["cases.jsonl"] = _lines(cases)
    return result


def _adapter(slug: str, model: str, url: str, files: dict[str, str]) -> dict[str, Any]:
    if slug == "python":
        files["router.py"] = _PYTHON
        return {"type": "python", "path": "router.py", "function": "route"}
    if slug == "command":
        files["router.mjs"] = (
            'import { readFileSync } from "node:fs";\n\n'
            + _JS
            + '\nconst request = JSON.parse(readFileSync(0, "utf8"));\n'
            "console.log(JSON.stringify({ output: route(request.input) }));\n"
        )
        return {"type": "command", "argv": ["node", "router.mjs"], "timeout": 10}
    if slug in {"n8n", "http"}:
        if slug == "n8n":
            files["workflow.json"] = _workflow()
        else:
            files.update({"router.py": _PYTHON, "server.py": _SERVER})
        return {"type": "http", "url": url}
    if slug == "langgraph":
        files["agent.py"] = _GRAPH.replace("def classify", _PYTHON + "\n\ndef classify").lstrip()
        return {"type": "python", "path": "agent.py", "function": "run"}
    files["prompt.txt"] = _PROMPT + "\n"
    if slug == "openai-agents":
        files["agent.py"] = _AGENTS.replace("MODEL_NAME", repr(model))
        return {
            "type": "python",
            "path": "agent.py",
            "function": "run",
            "prompt_file": "prompt.txt",
        }
    return {"type": slug, "model": model, "base_url": url, "prompt_file": "prompt.txt"}


def steps(slug: str, custom_url: bool = False, provider: str = "ollama") -> list[str]:
    notes = {
        "replay": [
            "Run bench.toml for a passing comparison. Run regression.toml to see a blocked release.",
        ],
        "python": ["Replace route() in router.py with your application when ready."],
        "command": ["Use Node.js on PATH. Replace router.mjs or change argv in bench.toml."],
        "http": [
            "Start the included fixture in another terminal with python server.py."
            if not custom_url
            else "Start your HTTP service before running bench.toml."
        ],
        "n8n": [
            "Import workflow.json into a local n8n instance. The workflow starts inactive.",
            "Publish the local test workflow and use its production webhook URL in bench.toml.",
            "Keep the sample on loopback. Configure header authentication before remote use.",
        ],
        "langgraph": ["Replace graph.invoke in agent.py to test your compiled graph."],
        "openai-agents": [
            "Set OPENAI_API_KEY in the environment. Running the agent can incur provider charges.",
            "Replace the Agent in agent.py with your own SDK agent when ready.",
        ],
        "openai": [
            "Set api_key_env in bench.toml if your custom service requires a key. Live runs can incur charges."
            if custom_url
            else "Set OPENAI_API_KEY in the environment. Live runs can incur provider charges.",
        ],
        "ollama": ["Start Ollama locally. Verify the configured model with ollama list."],
        "judge": [
            "Start Ollama locally. Verify the judge model with ollama list.",
            "Both replies are recorded. Each is graded against the rubric in cases.jsonl.",
            "Test the sample labels with rolloutbench calibrate bench.toml --labels labels.jsonl",
        ],
    }
    lines = notes[slug]
    if slug == "judge" and provider == "openai":
        lines[:1] = [
            "Set REVIEW_API_KEY in your environment for the chosen provider.",
            "Check the API URL before grading. Your provider receives the input, answer and rubric.",
            "Calibration and evaluation make separate requests and may incur charges.",
        ]
    if slug == "n8n" and custom_url:
        lines = ["Verify that your test webhook accepts POST and returns a single JSON object."]
    if STARTERS[slug].package:
        lines = [
            "Install the optional framework with python -m pip install -r requirements.txt."
        ] + lines
    return lines


def project_files(slug: str, model: str, url: str, provider: str = "ollama") -> dict[str, str]:
    starter = STARTERS[slug]
    files = _fixtures(slug == "judge")
    original = {"type": "replay", "name": "Reviewed replies", "path": "candidate.jsonl"}
    files[".gitignore"] = ".runs/\n.venv/\n__pycache__/\n.env\n"
    if slug == "replay":
        files["bench.toml"] = _config("Support routing", original)
        files["regression.toml"] = _config(
            "Support routing",
            {**original, "name": "Broken router", "path": "baseline.jsonl"},
            baseline="candidate.jsonl",
        )
    else:
        files["smoke.toml"] = _config(
            "Offline sample",
            original,
            dataset="exact.jsonl" if slug == "judge" else "cases.jsonl",
        )
        if slug == "judge":
            judge: dict[str, Any] = {
                "type": provider,
                "model": model,
                "base_url": url,
                "max_calls": 8,
            }
            if provider == "openai":
                judge["api_key_env"] = "REVIEW_API_KEY"
            files["bench.toml"] = _config("Reply quality", original, judge=judge)
        else:
            candidate = _adapter(slug, model, url, files)
            candidate["name"] = starter.label
            files["bench.toml"] = _config("Support routing", candidate)
    if starter.package:
        files["requirements.txt"] = starter.package + "\n"

    guide = [
        f"# {starter.label} evaluation",
        "",
        "Run these commands from the directory containing this file.",
        "",
    ]
    if slug != "replay":
        guide.extend(
            [
                "## Start offline",
                "",
                "The smoke test compares recorded responses without contacting any service. "
                "It verifies the evaluation setup independently of your connector.",
                "",
                "```shell",
                "rolloutbench run smoke.toml --include-values --open",
                "```",
                "",
            ]
        )
    guide.extend(
        ["## Try the connector", ""] + [f"- {s}" for s in steps(slug, url != starter.url, provider)]
    )
    if slug in {"n8n", "http", "command"}:
        guide.extend(
            [
                "",
                "The request contains `case_id`, `input` and `prompt`. "
                'The example expects a JSON reply such as `{"output":"billing"}`.',
            ]
        )
    guide.extend(
        [
            "",
            "```shell",
            "rolloutbench doctor .",
            "rolloutbench run bench.toml --dry-run",
            "rolloutbench run bench.toml --open",
            "```",
            "",
            "## Adapt the example",
            "",
            "Edit `cases.jsonl` and keep the case IDs aligned with each replay file. "
            "Review the thresholds in `bench.toml`. A dry run loads trusted Python code. "
            "Keep keys in the environment and use disposable backends for writes.",
            "",
            "Read the [target guide](https://github.com/poshithnandyala/RolloutBench/blob/main/docs/targets.md) for the full contract.",
        ]
    )
    files["README.md"] = "\n".join(guide) + "\n"
    return files
