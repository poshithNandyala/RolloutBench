"""Append-only release folders, a shareable run, and a private local history view."""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from html import escape
from importlib.resources import files
from pathlib import Path
from xml.etree import ElementTree as ET

from .artifacts import _save, _xml_text
from .dataset import _parse
from .model import State, SuiteError
from .release import RUN_ID, gate_label, validate_saved


def read_run(path: Path) -> State:
    if path.is_dir():
        path = path / "results.json"
    try:
        data = _parse(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        validate_saved(data)
        return data
    except (ValueError, RecursionError) as exc:
        raise SuiteError(f"Invalid release report {path}") from exc


def history(directory: Path, limit: int = 30, project: str | None = None) -> list[State]:
    if limit < 1:
        raise SuiteError("History limit must be positive")
    records = []
    if directory.exists():
        for file in directory.glob("*/results.json"):
            if not RUN_ID.fullmatch(file.parent.name):
                continue
            records.append(file)
    runs: list[State] = []
    # Only stop at a full-second boundary. Within the same second use the
    # microsecond timestamp instead of the random suffix or filesystem mtime.
    latest = ""
    for path in sorted(records, reverse=True):
        second = path.parent.name[:16]
        if len(runs) >= limit and second != latest:
            break
        latest = second
        try:
            run = read_run(path)
        except (SuiteError, OSError):
            print(f"Skipping unreadable release report {path}", file=sys.stderr)
            continue
        if not project or run["project"] == project:
            runs.append(run)
    runs.sort(key=lambda run: run["created"], reverse=True)
    return runs[:limit]


def resolve(directory: Path, ref: str) -> State:
    return read_run(directory / ref if RUN_ID.fullmatch(ref) else Path(ref))


def _dashboard(runs: list[State]) -> str:
    assets = files("rolloutbench").joinpath("assets")
    style = assets.joinpath("dashboard.css").read_text(encoding="utf-8")
    fonts = assets.joinpath("fonts")
    font = base64.b64encode(fonts.joinpath("geist.woff2").read_bytes()).decode("ascii")
    license_text = fonts.joinpath("OFL.txt").read_text(encoding="utf-8")
    style = (
        f"/* {license_text} */\n@font-face{{font-family: Geist; font-weight: 100 900;"
        f"src: url(data:font/woff2;base64,{font}) format('woff2')}}\n" + style
    )
    script = assets.joinpath("dashboard.js").read_text(encoding="utf-8")
    payload = json.dumps(runs, separators=(",", ":"), allow_nan=False)
    payload = payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; font-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>RolloutBench · Release comparison</title>
<style>{style}</style></head>
<body>
<noscript>Enable JavaScript to inspect the report or open results.json.</noscript>
<div id="app"></div>
<script type="application/json" id="releases">{payload}</script>
<script>{script}</script></body></html>"""


def _markdown(data: State) -> str:
    def code(value: str) -> str:
        return "<code>" + escape(value) + "</code>"

    s = data["summary"]
    lines = [
        f"## RolloutBench · {'Passed' if s['ok'] else 'Blocked'}",
        "",
        f"{code(data['project'])} · {code(data['baseline']['name'])} vs {code(data['candidate']['name'])}",
        "",
        f"**{s['candidate']['passed']}/{s['total']} passed** · {s['regressions']} regressions · "
        f"{s['fixes']} fixes · {s['errors']} execution errors",
        "",
        "| Metric | Baseline | Candidate |",
        "| --- | ---: | ---: |",
    ]
    for metric, label in [
        ("pass_rate", "Pass rate"),
        ("score", "Quality"),
        ("p95_ms", "p95 ms"),
        ("cost_usd", "Total USD"),
        ("tokens", "Tokens"),
    ]:
        values = []
        for side in ("baseline", "candidate"):
            v = s[side][metric]
            values.append(
                "Unknown"
                if v is None
                else f"{v:.2%}"
                if metric in {"pass_rate", "score"}
                else f"{v:.8g}"
            )
        lines.append(f"| {label} | {values[0]} | {values[1]} |")
    lines.extend(["", "### Release checks", ""])
    for g in s["gates"]:
        actual = g["actual"]
        result = "missing data" if actual is None else f"{actual:.8g}"
        lines.append(
            f"- {'Pass' if g['passed'] else 'Block'} · {escape(gate_label(g))} · {result} (limit {g['limit']})"
        )
    if data["scope"]:
        lines.extend(["", "Filtered run only · " + code(data["scope"])])
    return "\n".join(lines) + "\n"


def _junit(data: State) -> str:
    gates = data["summary"]["gates"]
    root = ET.Element(
        "testsuite",
        name="RolloutBench release",
        tests=str(len(gates)),
        failures=str(sum(not g["passed"] for g in gates)),
    )
    for gate in gates:
        test = ET.SubElement(
            root, "testcase", classname=_xml_text(data["project"]), name=_xml_text(gate_label(gate))
        )
        if not gate["passed"]:
            failure = ET.SubElement(
                test, "failure", message=f"Observed {gate['actual']} for limit {gate['limit']}"
            )
            failure.text = _xml_text(
                "\n".join(
                    f"{r['id']} [{r['trial']}] {r['change']}"
                    for r in data["rows"]
                    if ("tag" not in gate or gate["tag"] in r["tags"])
                    and (r["change"] == "error" or not r["candidate"]["passed"])
                )
            )
    return ET.tostring(root, encoding="unicode") + "\n"


def save(directory: Path, data: State, *, html: bool = True) -> Path:
    run_dir = directory / data["id"]
    if not RUN_ID.fullmatch(data["id"]):
        raise SuiteError("Invalid run id")
    # Publish results.json last. Only complete runs enter the history.
    run_dir.mkdir(parents=True, exist_ok=False)
    if html:
        _save(run_dir / "report.html", _dashboard([data]))
    _save(run_dir / "summary.md", _markdown(data))
    _save(run_dir / "junit.xml", _junit(data))
    # Stream the record instead of constructing multiple copies of a large JSON document.
    with tempfile.NamedTemporaryFile(dir=run_dir, mode="w", encoding="utf-8", delete=False) as temp:
        try:
            json.dump(data, temp, separators=(",", ":"), allow_nan=False)
            temp.write("\n")
            temp.close()
            os.replace(temp.name, run_dir / "results.json")
        finally:
            temp.close()
            Path(temp.name).unlink(missing_ok=True)
    return run_dir / ("report.html" if html else "results.json")


def dashboard(directory: Path, *, limit: int = 30, project: str | None = None) -> Path:
    runs = history(directory, limit, project)
    if not runs:
        raise SuiteError(f"No matching runs under {directory}. Run a project first.")
    path = directory / "dashboard.html"
    _save(path, _dashboard(runs))
    return path
