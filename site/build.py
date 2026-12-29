"""Build the project site from tracked assets and fresh, synthetic report data."""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

import markdown

SITE = Path(__file__).resolve().parent
ROOT = SITE.parent
sys.path.insert(0, str(ROOT))

from examples import sqlite_outbox  # noqa: E402
from rolloutbench import __version__, compare, demo  # noqa: E402

REPO = "https://github.com/poshithNandyala/RolloutBench"
ORIGIN = "https://poshithnandyala.github.io/RolloutBench/"
INSTALL = (
    f"python -m pip install {REPO}/releases/download/v{__version__}/"
    f"rolloutbench-{__version__}-py3-none-any.whl"
)
SECTIONS = [
    ("", "Get started", SITE / "start.md"),
    ("guide", "Test your agent", ROOT / "docs/guide.md"),
    ("sqlite", "SQLite outbox", SITE / "sqlite.md"),
    ("ollama", "Local LLM", ROOT / "docs/ollama.md"),
    ("method", "How results are scored", ROOT / "docs/method.md"),
]


def template(file, **fields):
    source = (SITE / "layouts" / file).read_text(encoding="utf8")
    return re.sub(r"\{\{([a-z_]+)\}\}", lambda m: fields[m[1]], source)


def page(out, path, title, description, content):
    target = out / path
    target.mkdir(exist_ok=True, parents=True)
    output = template(
        "base.html",
        content=content,
        title=html.escape(title),
        description=html.escape(description, quote=True),
        canonical=ORIGIN + path,
        origin=ORIGIN,
        repo=REPO,
        page="docs" if path else "home",
        active='aria-current="page"' if path else "",
        root="../" * path.count("/") or "./",
    )
    (target / "index.html").write_text(output, encoding="utf8")


def build_reports(out):
    # Keep real user data and previously generated runs out of the public site.
    shipping = compare(demo.CASES, baseline=demo.baseline, candidate=demo.candidate)
    repaired = compare(demo.CASES, baseline=demo.candidate, candidate=demo.fixed)
    sqlite = compare(
        sqlite_outbox.CASES, baseline=sqlite_outbox.baseline, candidate=sqlite_outbox.candidate
    )
    if shipping.summary["total"] != 15 or shipping.summary["regressions"] != 3:
        raise ValueError("Check the shipping fixture and update the public walkthrough.")
    repaired.assert_passed()
    sqlite.assert_passed()
    for name, report, command in [
        ("regression", shipping, "demo"),
        ("fixed", repaired, "demo --fixed"),
        ("sqlite", sqlite, "check examples/sqlite_outbox.py --include-values"),
    ]:
        directory = out / "reports" / name
        path = report.write(directory, include_values=True, command=f"rolloutbench {command}")
        path.rename(directory / "index.html")

    data = {}
    for label, report in [("broken", shipping), ("fixed", repaired)]:
        records = {}
        for row in report.rows:
            if row["case"] != "single-parcel" or row["target"] not in (None, "buy_label#1"):
                continue
            side = row["candidate"]
            events = []
            for event in side["events"]:
                amount = next(
                    (
                        ch["after"] - ch["before"]
                        for ch in event["changes"]
                        if ch["path"] == "/postage_cents"
                    ),
                    0,
                )
                events.append(
                    {
                        "name": event["tool"],
                        "key": event["kwargs"]["key"],
                        "result": event["result"],
                        "amount": amount,
                    }
                )
            records[row["phase"]] = {
                "price": side["state"]["postage_cents"],
                "passed": side["status"] == "pass",
                "reply": side["output"]["status"],
                "events": events,
            }
        if set(records) != {"clean", "before", "after"}:
            raise ValueError("Demo missing a required phase.")
        data[label] = records
    return data


def docs(out):
    for slug, title, source in SECTIONS:
        root = "../" if slug else "./"
        text = source.read_text(encoding="utf8").replace("{{install}}", INSTALL)
        md = markdown.Markdown(
            extensions=["tables", "fenced_code", "codehilite", "toc"],
            extension_configs={"codehilite": {"guess_lang": False}, "toc": {"toc_depth": "2-3"}},
        )
        article = md.convert(text)
        article = article.replace('href="../examples/', f'href="{REPO}/blob/main/examples/')
        for page_id, _, file in SECTIONS:
            article = article.replace('href="' + file.name + '"', f'href="{root}{page_id}/"')
        article = article.replace(
            "<table>", '<div class="table-wrap" tabindex="0"><table>'
        ).replace("</table>", "</table></div>")
        nav = []
        for name, link_title, _ in SECTIONS:
            current = ' aria-current="page"' if name == slug else ""
            href = root + (name + "/" if name else "")
            nav.append(f'<a href="{href}"{current}>{link_title}</a>')
        nav.append(f'<a href="{root}guide/#cli-reference">CLI reference</a>')
        nav.append(f'<a href="{root}guide/#ci-integration">CI integration</a>')
        source_link = f"{REPO}/blob/main/{source.relative_to(ROOT).as_posix()}"
        shell = template(
            "docs.html",
            nav="".join(nav),
            body=article,
            toc=md.toc,
            source=source_link,
            current=title,
            version=__version__,
        )
        page(
            out,
            "docs/" + (slug + "/" if slug else ""),
            f"{title} | RolloutBench",
            f"RolloutBench documentation. {title}. Verify AI agent retries using isolated Python tools.",
            shell,
        )


def build(out):
    shutil.copytree(SITE / "static", out, dirs_exist_ok=True)
    shutil.copyfile(ROOT / "docs/report.png", out / "report.png")
    data = build_reports(out)
    events = "".join(
        f'<div class="event {css}"><div><code>{name}</code><span>{message}</span></div>'
        f"<b>{price}</b></div>"
        for name, message, price, css in [
            ("buy_label", "Reply lost after payment", "+$7.50", "timeout"),
            ("buy_label", "Retried with a new key", "+$7.50", ""),
            ("send_notice", "Customer notified", "Sent", ""),
        ]
    )
    home = template(
        "home.html",
        repo=REPO,
        install=INSTALL,
        version=__version__,
        records=json.dumps(data).replace("<", "\\u003c"),
        events=events,
        printer=(SITE / "layouts/printer.svg").read_text(encoding="utf8"),
    )
    page(
        out,
        "",
        "RolloutBench | Retry testing for AI agents",
        "Catch duplicate writes and lost work in Python AI agents. Replay a shipping failure, inspect tool calls and add a local regression check to CI.",
        home,
    )
    docs(out)
    urls = [
        ORIGIN + p.parent.relative_to(out).as_posix().strip(".") + ("/" if p.parent != out else "")
        for p in sorted(out.rglob("index.html"))
        if "reports" not in p.parts
    ]
    sitemap = (
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{url}</loc></url>" for url in urls)
        + "</urlset>"
    )
    (out / "sitemap.xml").write_text(sitemap, encoding="utf8")
    print(f"Built {len(urls)} pages and 3 reports in site/dist")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=SITE) as work:
        build(Path(work))
        target = SITE / "dist"
        if target.exists():
            if target.is_symlink() or target.resolve() != target:
                raise ValueError("Refusing to replace a linked output directory")
            if any(target.iterdir()) and not (target / ".rolloutbench-generated").is_file():
                raise ValueError("site/dist contains files from another source")
            shutil.rmtree(target)
        shutil.copytree(work, target)
        (target / ".rolloutbench-generated").touch()
