"""Write inspectable, offline artifacts. Never interpolate experiment data as HTML."""

from __future__ import annotations

import json
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from html import escape
from importlib.resources import files
from pathlib import Path

from .report import Report, passed, reasons


def _xml_text(value: str) -> str:
    return re.sub(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "?", value)


def _junit(report: Report) -> str:
    suite = ET.Element(
        "testsuite",
        name="rolloutbench",
        tests=str(len(report.rows)),
        failures=str(sum(not passed(row) for row in report.rows)),
        errors="0",
    )
    for row in report.rows:
        node = ET.SubElement(
            suite, "testcase", classname=row["case"], name=f"{row['id']} [trial {row['trial']}]"
        )
        if not passed(row):
            message = _xml_text(", ".join(reasons(row)))
            ET.SubElement(node, "failure", message=message, type=row["change"]).text = message
    return ET.tostring(suite, encoding="unicode") + "\n"


def _markdown(report: Report) -> str:
    s = report.summary
    title = "Passed" if report.ok else "Failed"
    lines = [
        f"## RolloutBench · {title}",
        "",
        f"**{s['passed']}/{s['total']} trials passed** · {s['regressions']} regressions · "
        f"{s['fixed']} fixes · {s['uncovered']} uncovered · "
        f"{s['faults_fired']}/{s['faults_planned']} planned timeouts observed",
        "",
    ]
    if report.filtered:
        lines.extend([f"Filtered run for `{report.filtered}`", ""])
    if not report.ok:
        lines.extend(["| Scenario | Trial | Change | Candidate |", "|---|---:|---|---|"])
        for r in report.rows:
            if not passed(r):
                lines.append(
                    f"| `{r['id']}` | {r['trial']} | {r['change']} | {r['candidate']['status']} |"
                )
    return "\n".join(lines) + "\n"


def _html(report_json: str, command: str) -> str:
    assets = files("rolloutbench").joinpath("assets")
    css = assets.joinpath("report.css").read_text(encoding="utf-8")
    script = assets.joinpath("report.js").read_text(encoding="utf-8")
    # Raw text elements terminate at </script> even when the tag lives inside JSON.
    data = report_json.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>RolloutBench · Recovery report</title>
<style>{css}</style></head>
<body><noscript>Enable JavaScript to explore this local report or open results.json.</noscript>
<main id="app" data-command="{escape(command, quote=True)}"></main>
<script type="application/json" id="evidence">{data}</script>
<script>{script}</script></body></html>"""


def _save(path: Path, contents: str) -> None:
    # Avoid half-written artifacts when a process is interrupted.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(contents.encode("utf-8"))
    try:
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def write_report(report: Report, directory: Path, include_values: bool, command: str) -> Path:
    data = json.dumps(report.to_dict(include_values=include_values), indent=2, allow_nan=False)
    artifacts = {
        "report.html": _html(data, command),
        "results.json": data + "\n",
        "junit.xml": _junit(report),
        "summary.md": _markdown(report),
    }
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in artifacts.items():
        _save(directory / name, text)
    return directory / "report.html"
