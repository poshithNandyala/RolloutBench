"""Build the project site from tracked assets and fresh, synthetic report data."""

from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import markdown

SITE = Path(__file__).resolve().parent
ROOT = SITE.parent
sys.path.insert(0, str(ROOT))

from examples import sqlite_outbox  # noqa: E402
from rolloutbench import __version__, compare, demo, evaluate, journal  # noqa: E402
from rolloutbench._starters import STARTERS, project_files  # noqa: E402

REPO = "https://github.com/poshithNandyala/RolloutBench"
ORIGIN = "https://poshithnandyala.github.io/RolloutBench/"
INSTALL = f"python -m pip install {REPO}/archive/refs/tags/v{__version__}.zip"
PINS = json.loads((SITE / "downloads.json").read_text(encoding="utf-8")).get(f"v{__version__}", {})
DOWNLOADS = (
    f"{ORIGIN}downloads/v{__version__}/" if PINS else f"{REPO}/releases/download/v{__version__}/"
)
WHEEL_NAME = f"rolloutbench-{__version__}-py3-none-any.whl"
WHEEL = f"python -m pip install {DOWNLOADS}{WHEEL_NAME}"
if PINS:
    WHEEL += "#sha256=" + PINS[WHEEL_NAME]
SECTIONS = [
    ("", "Get started", SITE / "start.md"),
    ("onboarding", "Choose a starter", ROOT / "docs/onboarding.md"),
    ("releases", "Release checks", ROOT / "docs/releases.md"),
    ("targets", "Connect a target", ROOT / "docs/targets.md"),
    ("datasets", "Datasets and scoring", ROOT / "docs/datasets.md"),
    ("judges", "AI judges", ROOT / "docs/judges.md"),
    ("examples", "Release examples", ROOT / "docs/release-examples.md"),
    ("traces", "Capture and replay", ROOT / "docs/traces.md"),
    ("distributed", "Distributed runs", ROOT / "docs/distributed.md"),
    ("load", "Staging load tests", ROOT / "docs/load.md"),
    ("workspace", "Team review", ROOT / "docs/workspace.md"),
    ("canary", "Canary and rollback", ROOT / "docs/canary.md"),
    ("guide", "Test your agent", ROOT / "docs/guide.md"),
    ("sqlite", "SQLite outbox", SITE / "sqlite.md"),
    ("ollama", "Local LLM", ROOT / "docs/ollama.md"),
    ("method", "How results are scored", ROOT / "docs/method.md"),
]


def template(file, **fields):
    source = (SITE / "layouts" / file).read_text(encoding="utf8")
    return re.sub(r"\{\{([a-z_]+)\}\}", lambda m: fields[m[1]], source)


def asset(name):
    """Keep new templates in sync with cached styles and scripts on Pages."""
    digest = hashlib.sha256((SITE / "static" / name).read_bytes()).hexdigest()[:12]
    return f"{name}?v={digest}"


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
        css=asset("styles.css"),
        home_css=asset("stage.css"),
        docs_css=asset("docs.css"),
        script=asset("site.js"),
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

    starter = ROOT / "rolloutbench/assets/starter"
    broken = evaluate(starter / "bench.toml")
    fixed = evaluate(starter / "fixed.toml")
    if broken.ok or broken.summary["regressions"] != 3 or broken.summary["fixes"] != 1:
        raise ValueError("Check the support fixture and update the release walkthrough.")
    fixed.assert_passed()
    runs = [report.to_dict(include_values=True) for report in (broken, fixed)]
    dashboard = out / "dashboard"
    dashboard.mkdir(parents=True, exist_ok=True)
    (dashboard / "index.html").write_text(journal._dashboard(runs), encoding="utf8")
    receipts = []
    for report in (shipping, repaired):
        rows = report.to_dict(include_values=True)["rows"]
        charge = next(r for r in rows if r["id"] == "single-parcel::buy_label#1::after")
        receipt = charge["candidate"]
        first, retry = (e for e in receipt["events"] if e["tool"] == "buy_label")
        if first["result"] != "timeout_after" or retry["result"] != "ok":
            raise ValueError("Check the retry example before publishing the receipt.")
        receipts.append(
            {
                "keys": [first["kwargs"]["key"], retry["kwargs"]["key"]],
                "first": next(
                    x["after"] for x in first["changes"] if x["path"] == "/postage_cents"
                ),
                "total": receipt["state"]["postage_cents"],
                "order": receipt["output"]["order"],
                "reply": receipt["output"]["status"],
                "passed": receipt["status"] == "pass",
            }
        )
    # A reviewed synthetic fixture from a local Llama 3 run. Site builds never call models.
    judged = journal.read_run(SITE / "evidence/delivery.json")
    if [r["change"] for r in judged["rows"]] != ["regression", "stable"]:
        raise ValueError("Check the recorded judge example.")
    (dashboard / "judge").mkdir()
    (dashboard / "judge/index.html").write_text(journal._dashboard([judged]), encoding="utf8")
    return {"releases": runs, "receipts": receipts, "judged": judged["rows"]}


def doc_link(href: str, root: str) -> str:
    """Resolve local Markdown destinations against the public docs URL structure."""
    path, _, fragment = href.partition("#")
    suffix = f"#{fragment}" if fragment else ""
    for slug, _, file in SECTIONS:
        if path in {file.name, f"./{file.name}", f"../docs/{file.name}"}:
            return root + (f"{slug}/" if slug else "") + suffix
    if (
        path.startswith(("../examples/", "../rolloutbench/", "../scripts/"))
        or path == "../README.md"
    ):
        return f"{REPO}/blob/main/{path[3:]}{suffix}"
    return href


def docs(out):
    index = []

    def plain(fragment):
        return " ".join(html.unescape(re.sub("<[^>]*>", " ", fragment)).split())

    for slug, title, source in SECTIONS:
        root = "../" if slug else "./"
        text = source.read_text(encoding="utf8")
        text = text.replace("{{install}}", INSTALL).replace("{{wheel}}", WHEEL)
        text = text.replace(
            "{{portable}}", DOWNLOADS.replace(ORIGIN, root + "../") + "rolloutbench.pyz"
        )
        md = markdown.Markdown(
            extensions=["tables", "fenced_code", "codehilite", "toc"],
            extension_configs={"codehilite": {"guess_lang": False}, "toc": {"toc_depth": "2-3"}},
        )
        article = md.convert(text)
        path = "docs/" + (slug + "/" if slug else "")
        sections = re.split(r'<h[23] id="([^"]+)">(.+?)</h[23]>', article)
        index.append([path, title, "", plain(sections[0])])
        for i in range(1, len(sections), 3):
            anchor, heading, body = sections[i : i + 3]
            index.append([f"{path}#{anchor}", title, plain(heading), plain(body)])
        article = re.sub(
            r'href="([^"]+)"',
            lambda match, root=root: f'href="{doc_link(match[1], root)}"',
            article,
        )
        article = article.replace(
            "<table>", '<div class="table-wrap" tabindex="0"><table>'
        ).replace("</table>", "</table></div>")
        nav = []
        for name, link_title, _ in SECTIONS:
            groups = {
                "releases": "Evaluation",
                "traces": "Release workflow",
                "guide": "Tool testing",
            }
            if name in groups:
                label = groups[name]
                nav.append(f'<span class="doc-group">{label}</span>')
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
            path,
            f"{title} | RolloutBench",
            f"{title}. Compare AI releases and test agent tool calls with RolloutBench.",
            shell,
        )
    (out / "search-data.js").write_text(
        "window.rolloutDocs = " + json.dumps(index, separators=(",", ":")) + ";",
        encoding="utf8",
    )


def build(out):
    shutil.copytree(
        SITE / "static",
        out,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(
            "relief.js", "terrain.js", "summit.webp", "summit-small.webp", "cross.svg"
        ),
    )
    shutil.copyfile(ROOT / "docs/report.png", out / "report.png")
    runs = build_reports(out)
    # Preview the actual generated project. No provider clients or user files are loaded.
    starters = {slug: project_files(slug, item.model, item.url) for slug, item in STARTERS.items()}
    hosted = STARTERS["openai"]
    starters["judge-api"] = project_files("judge", hosted.model, hosted.url, "openai")
    # The download contains exactly the files shown in the browser.
    folder = out / "starters"
    folder.mkdir(exist_ok=True)
    for slug, items in starters.items():
        with ZipFile(folder / f"{slug}.zip", "w") as archive:
            for name, text in sorted(items.items()):
                info = ZipInfo("evaluation/" + name)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, text.encode("utf-8"), compress_type=ZIP_DEFLATED)
    runs["starters"] = starters
    payload = json.dumps(runs, separators=(",", ":"), allow_nan=False)
    home = template(
        "home.html",
        portable=DOWNLOADS.replace(ORIGIN, "./") + "rolloutbench.pyz",
        repo=REPO,
        signal=asset("signal.js"),
        install=INSTALL.replace("RolloutBench/", "RolloutBench/<wbr>"),
        version=__version__,
        releases=payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026"),
    )
    page(
        out,
        "",
        "RolloutBench | Regression testing for AI agents",
        "Compare AI models, prompts and agents on the same test cases. Catch regressions in "
        "quality, cost, speed and tool behavior before you ship.",
        home,
    )
    docs(out)
    urls = [
        ORIGIN + p.parent.relative_to(out).as_posix().strip(".") + ("/" if p.parent != out else "")
        for p in sorted(out.rglob("index.html"))
        if "reports" not in p.relative_to(out).parts
    ]
    sitemap = (
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{url}</loc></url>" for url in urls)
        + "</urlset>"
    )
    (out / "sitemap.xml").write_text(sitemap, encoding="utf8")
    print(f"Built {len(urls)} pages and 3 tool reports")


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
