"""Compare two retry policies behind the same local Ollama support agent."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from http.client import HTTPConnection, HTTPException
from typing import Any
from urllib.parse import urlsplit

from rolloutbench import Case, World

Tools = Mapping[str, Callable[..., Any]]
Ticket = dict[str, str]

_TOOLS = ["open_ticket", "lookup_ticket"]
_QUEUES = ["billing", "access"]
_FORMAT = {
    "type": "object",
    "properties": {
        "tool": {"type": "string", "enum": _TOOLS},
        "queue": {"type": "string", "enum": _QUEUES},
    },
    "required": ["tool", "queue"],
    "additionalProperties": False,
}
_PROMPT = (
    "Choose one support tool. Use open_ticket for new issues or lookup_ticket "
    "for an existing case. Pick billing for invoices or access for login issues. "
    "Respond only with JSON containing tool and queue."
)


def _endpoint() -> tuple[str, int]:
    url = urlsplit(os.getenv("ROLLOUTBENCH_OLLAMA_URL", "http://127.0.0.1:11434"))
    if (
        url.scheme != "http"
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or url.username is not None
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
        or url.port == 0
    ):
        raise ValueError("ROLLOUTBENCH_OLLAMA_URL must be a loopback HTTP origin")
    # Connect directly to a numeric loopback address. No proxies or redirects.
    return ("::1" if url.hostname == "::1" else "127.0.0.1", url.port or 11434)


def _choose(message: str, missing: bool) -> tuple[str, str]:
    model = os.getenv("ROLLOUTBENCH_OLLAMA_MODEL", "llama3:latest")
    if not model or model.lower().endswith((":cloud", "-cloud")):
        raise ValueError("Use an installed local Ollama model")
    options = {"temperature": 0, "seed": 7, "num_ctx": 1024, "num_predict": 48}
    if "ROLLOUTBENCH_OLLAMA_NUM_GPU" in os.environ:
        options["num_gpu"] = int(os.environ["ROLLOUTBENCH_OLLAMA_NUM_GPU"])
    if missing:
        message += "\nTool observation: lookup_ticket found no existing ticket."
    body = json.dumps(
        {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": _PROMPT},
                {"role": "user", "content": message},
            ],
            "format": _FORMAT,
            "options": options,
        }
    )
    connection = HTTPConnection(*_endpoint(), timeout=120)
    try:
        connection.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(
                f"Ollama returned HTTP {response.status}. Check the local model tag."
            )
        data = response.read(65_537)
        if len(data) > 65_536:
            raise ValueError("Ollama response exceeds 64 KiB")
    except (OSError, HTTPException) as exc:
        raise RuntimeError("Local Ollama request failed. Check the server and port.") from exc
    finally:
        connection.close()
    try:
        envelope = json.loads(data)
        action = json.loads(envelope["message"]["content"])
        if (
            envelope.get("done") is True
            and isinstance(action, dict)
            and set(action) == {"tool", "queue"}
            and action["tool"] in _TOOLS
            and action["queue"] in _QUEUES
        ):
            return action["tool"], action["queue"]
    except (ValueError, TypeError, KeyError):
        pass
    raise ValueError("Ollama returned an incomplete or invalid tool choice")


def _agent(request: dict[str, str], tools: Tools, *, stable_key: bool) -> Ticket:
    reference = request["reference"]
    for turn in range(2):
        tool, queue = _choose(request["message"], missing=turn > 0)
        if tool == "lookup_ticket":
            ticket = tools[tool](reference=reference)
            if ticket is None:
                continue
            return ticket

        # The model chose the operation. The transport owns retries and key reuse.
        key = f"{reference}/1"
        try:
            return tools[tool](reference=reference, queue=queue, key=key)
        except TimeoutError:
            retry_key = key if stable_key else f"{reference}/2"
            return tools[tool](reference=reference, queue=queue, key=retry_key)
    raise RuntimeError("No ticket found within two tool decisions")


def baseline(request: dict[str, str], tools: Tools) -> Ticket:
    return _agent(request, tools, stable_key=False)


def candidate(request: dict[str, str], tools: Tools) -> Ticket:
    return _agent(request, tools, stable_key=True)


def setup() -> World:
    """Build a fresh fake ticket service. Each key represents one business intent."""
    tickets: dict[str, Ticket] = {}

    def open_ticket(reference: str, queue: str, key: str) -> Ticket:
        existing = tickets.get(key)
        if existing is not None:
            if (existing["reference"], existing["queue"]) != (reference, queue):
                raise ValueError("Key already used for a different ticket")
            return existing.copy()
        ticket = {"id": f"T-{len(tickets) + 1}", "reference": reference, "queue": queue}
        tickets[key] = ticket
        return ticket.copy()

    def lookup_ticket(reference: str) -> Ticket | None:
        return next((t.copy() for t in tickets.values() if t["reference"] == reference), None)

    return World(
        writes={"open_ticket": open_ticket},
        reads={"lookup_ticket": lookup_ticket},
        snapshot=lambda: {"tickets": list(tickets.values())},
    )


CASES = [
    Case(
        "missing-invoice",
        setup,
        targets=("open_ticket#1",),
        request={
            "reference": "REQ-42",
            "message": "Please open a new ticket about my missing invoice.",
        },
        expected={"tickets": [{"id": "T-1", "reference": "REQ-42", "queue": "billing"}]},
        checks={
            "Exactly one ticket exists": lambda state, output: len(state["tickets"]) == 1,
            "The agent returned the recorded ticket": lambda state, output: (
                output in state["tickets"]
            ),
        },
        description="Route a new invoice issue to billing without opening duplicate tickets.",
    ),
]
