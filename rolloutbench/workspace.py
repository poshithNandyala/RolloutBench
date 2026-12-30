"""Small self-hosted workspace. Publish only a compact, allowlisted summary over HTTP."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import sqlite3
import tomllib
from contextlib import closing
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any
from wsgiref.simple_server import make_server

from .dataset import _parse
from .journal import read_run
from .model import State, SuiteError, canonical
from .release import RUN_ID
from .targets import TargetError, _post

COMMANDS = {"workspace"}
MAX_BYTES = 32768
NAME = re.compile(r"[A-Za-z0-9_.-]{1,60}")
DIGEST = re.compile("[a-f0-9]{64}")
DECISIONS = {"approve", "hold"}


def _summary(path: Path) -> State:
    data = read_run(path)
    if data["scope"] or data.get("candidate_run"):
        raise SuiteError(
            "Publish the original full evaluation, not a filtered run or historical diff"
        )
    s = data["summary"]
    return {
        "id": data["id"],
        "project": data["project"],
        "revision": data["candidate"]["revision"],
        "digest": hashlib.sha256(canonical(data).encode()).hexdigest(),
        "total": s["total"],
        "passed": s["candidate"]["passed"],
        "ok": s["ok"],
        "regressions": s["regressions"],
        "errors": s["errors"],
        "target": data["candidate"]["type"],
    }


def _verify(value: State, project: str) -> None:
    if set(value) != {
        "id",
        "project",
        "revision",
        "target",
        "digest",
        "total",
        "passed",
        "ok",
        "regressions",
        "errors",
    }:
        raise ValueError
    if (
        value["project"] != project
        or not RUN_ID.fullmatch(value["id"])
        or not DIGEST.fullmatch(value["digest"])
        or not re.fullmatch("[0-9a-f]{12}", value["revision"])
        or value["target"] not in {"replay", "python", "command", "http", "openai", "ollama"}
        or type(value["ok"]) is not bool
        or any(
            type(value[k]) is not int or not 0 <= value[k] <= value["total"]
            for k in ("total", "passed", "regressions", "errors")
        )
        or not value["total"]
        or value["regressions"] + value["passed"] > value["total"]
        or value["errors"]
        and value["ok"]
    ):
        raise ValueError


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Workspace:
    """One project per SQLite file. Each API request gets its own short transaction."""

    def __init__(self, path: Path):
        with path.open("rb") as stream:
            config = tomllib.load(stream)
        project = config.get("project")
        quorum = config.get("approvals", 1)
        members = config.get("members")
        db = config.get("database", "reviews.sqlite3")
        if (
            set(config) - {"project", "database", "members", "approvals"}
            or not isinstance(project, str)
            or not project.isprintable()
            or not project.strip()
            or len(project) > 200
            or not isinstance(db, str)
            or not db.strip()
            or not isinstance(members, dict)
            or type(quorum) is not int
            or quorum < 1
        ):
            raise SuiteError("Expected workspace project, members, optional database and approvals")
        self.db = path.resolve().parent / db
        self.project = project
        self.quorum = quorum
        self.access: dict[str, tuple[str, str]] = {}
        self.reviewers = set()
        for name, entry in members.items():
            if (
                not NAME.fullmatch(name)
                or not isinstance(entry, dict)
                or set(entry) != {"role", "key_env"}
            ):
                raise SuiteError("Each workspace member needs a name, role and key_env")
            role = entry["role"]
            env = entry["key_env"]
            if (
                role not in ("reviewer", "viewer", "publisher")
                or not isinstance(env, str)
                or not re.fullmatch("[a-zA-Z_][a-zA-Z0-9_]*", env)
            ):
                raise SuiteError("Invalid workspace role or key_env")
            token = os.environ.get(env, "")
            if not re.fullmatch("[!-~]{32,256}", token) or token in self.access:
                raise SuiteError(
                    "Each member needs a distinct random token in the named environment variable (32-256 characters)"
                )
            self.access[token] = (name, role)
            if role == "reviewer":
                self.reviewers.add(name)
        if (
            not any(role == "publisher" for _, role in self.access.values())
            or len(self.reviewers) < self.quorum
        ):
            raise SuiteError("Provide a publisher and enough independent reviewers")
        with closing(sqlite3.connect(self.db)) as con, con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS project (singleton INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, body TEXT NOT NULL, actor TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, run TEXT NOT NULL, actor TEXT NOT NULL, decision TEXT NOT NULL, created TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_run ON events(run,seq);
            """)
            con.execute("INSERT OR IGNORE INTO project VALUES(1,?)", (project,))
            if con.execute("SELECT name FROM project WHERE singleton=1").fetchone()[0] != project:
                raise SuiteError("Database already belongs to a different project")

    def _view(self, con: sqlite3.Connection, key: str) -> State:
        row = con.execute("SELECT body,actor,created FROM runs WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError
        data = json.loads(row[0])
        votes = {}
        for person, choice in con.execute(
            "SELECT actor,decision FROM events WHERE run=? ORDER BY seq", (key,)
        ):
            if person in self.reviewers and person != row[1]:
                votes[person] = choice
        ok = (
            data["ok"]
            and not data["errors"]
            and len(votes) >= self.quorum
            and "hold" not in votes.values()
        )
        return {
            **data,
            "author": row[1],
            "created": row[2],
            "reviews": votes,
            "required": self.quorum,
            "ready": ok,
        }

    def perform(self, auth: str, request: State) -> State:
        identity = None
        for token, entry in self.access.items():
            if hmac.compare_digest(auth.encode(), ("Bearer " + token).encode()):
                identity = entry
        if not identity:
            raise PermissionError
        user, role = identity
        op = request.get("op")
        with closing(sqlite3.connect(self.db, timeout=5)) as con, con:
            con.execute("BEGIN IMMEDIATE" if op in ("publish", "review") else "BEGIN")
            if op == "list":
                if set(request) != {"op"}:
                    raise ValueError
                runs = [
                    self._view(con, k)
                    for (k,) in con.execute("SELECT id FROM runs ORDER BY rowid DESC LIMIT 40")
                ]
                return {"project": self.project, "user": user, "role": role, "runs": runs}
            if op == "publish":
                if role != "publisher":
                    raise PermissionError
                if set(request) != {"op", "summary"} or not isinstance(request["summary"], dict):
                    raise ValueError
                data = request["summary"]
                _verify(data, self.project)
                key = data["id"]
                con.execute(
                    "INSERT OR IGNORE INTO runs VALUES(?,?,?,?)",
                    (key, canonical(data), user, _now()),
                )
                stored = con.execute("SELECT body FROM runs WHERE id=?", (key,)).fetchone()[0]
                if stored != canonical(data):
                    raise ValueError
                return self._view(con, key)
            key = request.get("id", "")
            if not RUN_ID.fullmatch(key):
                raise ValueError
            result = self._view(con, key)
            if op == "audit" and set(request) == {"op", "id"}:
                result["events"] = [
                    dict(actor=a, decision=d, created=t)
                    for a, d, t in con.execute(
                        "SELECT actor,decision,created FROM events WHERE run=? ORDER BY seq DESC LIMIT 100",
                        (key,),
                    )
                ]
                return result
            if request.get("digest") != result["digest"]:
                raise ValueError
            if op == "gate" and set(request) == {"op", "id", "digest"}:
                return result
            if op == "review" and set(request) == {"op", "id", "digest", "decision"}:
                if role != "reviewer" or user == result["author"]:
                    raise PermissionError
                if request["decision"] not in DECISIONS:
                    raise ValueError
                con.execute(
                    "INSERT INTO events(run,actor,decision,created) VALUES (?,?,?,?)",
                    (key, user, request["decision"], _now()),
                )
                return self._view(con, key)
        raise ValueError

    def __call__(self, environ: State, start_response: Any) -> list[bytes]:
        path = environ.get("PATH_INFO")
        method = environ.get("REQUEST_METHOD")
        status = "200 OK"
        mime = "application/json"
        if method == "GET" and path == "/":
            body = files("rolloutbench.assets").joinpath("workspace.html").read_bytes()
            mime = "text/html"
        elif method == "POST" and path == "/v1":
            try:
                length = int(environ.get("CONTENT_LENGTH", ""))
                if (
                    not 1 <= length <= MAX_BYTES
                    or environ.get("CONTENT_TYPE", "").split(";")[0] != "application/json"
                ):
                    raise ValueError
                value = _parse(environ["wsgi.input"].read(length).decode("utf8"))
                if not isinstance(value, dict):
                    raise ValueError
                body = canonical(
                    self.perform(environ.get("HTTP_AUTHORIZATION", ""), value)
                ).encode()
            except PermissionError:
                status = "403 Forbidden"
                body = b'{"error":"Access denied"}'
            except (TypeError, ValueError, RecursionError, SuiteError):
                status = "400 Bad Request"
                body = b'{"error":"Invalid request, unknown run or conflicting evidence"}'
            except sqlite3.Error:
                status = "503 Service Unavailable"
                body = b'{"error":"Storage unavailable"}'
        else:
            status = "404 Not Found"
            body = b"{}"
        start_response(
            status,
            [
                ("Content-Type", mime + "; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
                ("Referrer-Policy", "no-referrer"),
                (
                    "Content-Security-Policy",
                    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
                ),
            ],
        )
        return [body]


def application() -> Workspace:
    path = os.environ.get("ROLLOUTBENCH_WORKSPACE")
    if not path:
        raise SuiteError("Set ROLLOUTBENCH_WORKSPACE to your private team TOML")
    return Workspace(Path(path))


def register(commands: Any) -> None:
    cmd = commands.add_parser("workspace", help="Share release summaries and enforce team review")
    action = cmd.add_subparsers(dest="action", required=True)
    serve = action.add_parser(
        "serve", help="Start a loopback-only review server for local development"
    )
    serve.add_argument("config", type=Path)
    serve.add_argument("--port", type=int, default=8787)
    for name, title in [
        ("publish", "Send a validated report summary"),
        ("gate", "Require approval for this exact report"),
        ("audit", "Show the latest review decisions"),
    ]:
        sub = action.add_parser(name, help=title)
        if name == "audit":
            sub.add_argument("id")
        else:
            sub.add_argument("report", type=Path)
        sub.add_argument("--url", default="http://127.0.0.1:8787")
        sub.add_argument("--token-env", default="ROLLOUTBENCH_TOKEN")


def main(args: argparse.Namespace) -> int:
    if args.action == "serve":
        if not 1 <= args.port <= 65535:
            raise SuiteError("Invalid port")
        try:
            app = Workspace(args.config)
        except sqlite3.Error as exc:
            raise SuiteError("Cannot open the workspace database") from exc
        with make_server("127.0.0.1", args.port, app) as server:
            print(f"Local reviews at http://127.0.0.1:{args.port}/ • Ctrl+C to stop", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        return 0
    post = _post({"type": "http", "api_key_env": args.token_env}, args.url.rstrip("/") + "/v1", 15)
    request: State = {"op": args.action}
    evidence: State = {}
    if args.action == "audit":
        if not RUN_ID.fullmatch(args.id):
            raise SuiteError("Invalid release ID")
        request["id"] = args.id
    else:
        evidence = _summary(args.report)
        if args.action == "publish":
            request["summary"] = evidence
        else:
            request.update(id=evidence["id"], digest=evidence["digest"])
    try:
        reply = post(request)
    except TargetError as exc:
        raise SuiteError(
            f"Workspace request failed. Check credentials, URL and run ID. {exc}"
        ) from None
    if (
        not isinstance(reply, dict)
        or any(reply.get(k) != v for k, v in evidence.items())
        or type(reply.get("ready")) is not bool
        or not isinstance(reply.get("reviews"), dict)
    ):
        raise SuiteError("Workspace response does not match the local report")
    if args.action == "audit":
        if reply.get("id") != args.id or not isinstance(reply.get("events"), list):
            raise SuiteError("Invalid audit response")
        print(json.dumps(reply, indent=2))
        return 0
    ready = reply["ready"] and evidence["ok"] and not evidence["errors"]
    status = "Published" if args.action == "publish" else "PASS" if ready else "BLOCK"
    print(f"{status}  {evidence['id']} | {len(reply['reviews'])} reviews | {evidence['digest']}")
    return 0 if args.action == "publish" or ready else 1
