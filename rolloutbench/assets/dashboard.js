"use strict";
(() => {
    const runs = JSON.parse(document.getElementById("releases").textContent);
    let current = runs[0], reference;
    const app = document.getElementById("app");
    const element = (tag, cls = "", text = "") => {
        const e = document.createElement(tag);
        if (cls)
            e.className = cls;
        if (text)
            e.textContent = text;
        return e;
    };
    const div = (cls = "", text = "") => element("div", cls, text);
    const span = (cls = "", text = "") => element("span", cls, text);
    function button(label, cls, fn) {
        const b = element("button", cls, label);
        b.type = "button";
        b.onclick = fn;
        return b;
    }
    function select(label, options, fn) {
        const el = element("select");
        el.setAttribute("aria-label", label);
        for (const [value, name] of options)
            el.add(new Option(name, value));
        el.onchange = () => fn(el.value);
        return el;
    }
    function icon(path) {
        const ns = "http://www.w3.org/2000/svg";
        const svg = document.createElementNS(ns, "svg"), line = document.createElementNS(ns, "path");
        svg.setAttribute("viewBox", "0 0 24 24");
        svg.setAttribute("aria-hidden", "true");
        line.setAttribute("d", path);
        svg.append(line);
        return svg;
    }
    const mark = (ok) => {
        const mark = span("mark " + (ok ? "green" : "red"));
        mark.setAttribute("role", "img");
        mark.setAttribute("aria-label", ok ? "Passed" : "Failed");
        mark.append(icon(ok ? "M5 12l5 5L20 7" : "M6 6l12 12M6 18L18 6"));
        return mark;
    };
    const date = (r) => new Date(r.created).toLocaleString("en-US", {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
        second: "2-digit",
    });
    const pc = (v) => Number((v * 100).toFixed(1)) + "%";
    const ms = (v) => v < 1
        ? Number(v.toPrecision(2)) + " ms"
        : v < 1000
            ? Math.round(v) + " ms"
            : Number((v / 1000).toFixed(2)) + " s";
    const usd = (v) => v === 0 ? "$0" : v < 0.000001 ? "<$0.000001" : "$" + Number(v.toFixed(6));
    const pretty = (v) => typeof v === "string" ? v : JSON.stringify(v, null, 2);
    const title = (s) => s.slice(0, 1).toUpperCase() + s.slice(1).replaceAll("_", " ");
    const key = (r) => JSON.stringify([r.id, r.trial]);
    const kinds = ["regression", "error", "persistent", "fix", "stable"];
    const labels = {
        regression: "Regression",
        error: "Error",
        persistent: "Still failing",
        fix: "Fixed",
        stable: "Stable",
    };
    function compatible(r) {
        return (r.id !== current.id &&
            r.project === current.project &&
            r.dataset_hash === current.dataset_hash &&
            r.repeat === current.repeat &&
            r.rows.length === current.rows.length &&
            r.rows.every((v, i) => key(v) === key(current.rows[i]) && !v.candidate.error));
    }
    function comparison() {
        if (!reference)
            return current;
        const other = reference;
        const rows = current.rows.map((r, i) => {
            const a = other.rows[i].candidate, b = r.candidate;
            const change = a.error || b.error
                ? "error"
                : a.passed
                    ? b.passed
                        ? "stable"
                        : "regression"
                    : b.passed
                        ? "fix"
                        : "persistent";
            return { ...r, baseline: a, change };
        });
        const count = (kind) => rows.filter((r) => r.change === kind).length;
        const a = other.summary.candidate, b = current.summary.candidate;
        function inc(x, y) {
            if (x === null || y === null)
                return null;
            if (x === 0)
                return y === 0 ? 0 : null;
            return 100 * (y / x - 1);
        }
        const changed = {
            max_regressions: count("regression"),
            max_errors: count("error"),
            max_score_drop: a.score - b.score,
            max_pass_rate_drop: a.pass_rate - b.pass_rate,
            max_cost_increase_pct: inc(a.cost_usd, b.cost_usd),
            max_p95_increase_pct: inc(a.p95_ms, b.p95_ms),
        };
        const gates = current.summary.gates.map((g) => {
            if (g.name === "max_new_check_failures" ||
                (g.tag && g.name === "max_regressions")) {
                const group = g.tag
                    ? rows.filter((r) => r.tags.includes(g.tag))
                    : rows;
                const actual = !group.length
                    ? null
                    : g.name === "max_regressions"
                        ? group.filter((r) => r.change === "regression").length
                        : group.reduce((total, r) => {
                            const good = new Set(r.baseline.checks.filter((c) => c.passed).map((c) => c.name));
                            return (total +
                                r.candidate.checks.filter((c) => !c.passed && good.has(c.name)).length);
                        }, 0);
                return { ...g, actual, passed: actual !== null && actual <= g.limit };
            }
            if (g.tag || !Object.hasOwn(changed, g.name))
                return g;
            const actual = changed[g.name] ?? null;
            return {
                ...g,
                actual,
                passed: actual !== null &&
                    Number.isFinite(actual) &&
                    actual <= g.limit + Math.max(1, g.limit) * 1e-14,
            };
        });
        return {
            ...current,
            baseline: other.candidate,
            baseline_run: other.id,
            rows,
            summary: {
                ...current.summary,
                baseline: a,
                gates,
                ok: gates.every((g) => g.passed),
                regressions: count("regression"),
                fixes: count("fix"),
                errors: count("error"),
            },
        };
    }
    const header = element("header"), nav = div("frame nav");
    const brand = div("brand", "RolloutBench"), logo = span("logo");
    logo.append(span(), span(), span());
    brand.prepend(logo);
    const history = button("Run history", "outline", () => showHistory());
    history.prepend(icon("M3 4v6h6M3.5 10A9 9 0 1 1 4.4 17M12 7v6l3 2"));
    const pick = element("input");
    pick.type = "file";
    pick.accept = ".json";
    pick.multiple = true;
    pick.hidden = true;
    const importButton = button("Import runs", "outline", () => pick.click());
    importButton.prepend(icon("M12 16V3M6 9l6-6 6 6M3 15v5h18v-5"));
    const message = div("note");
    message.setAttribute("role", "alert");
    const link = span("navproject");
    nav.append(brand, link, importButton, history);
    header.append(nav);
    const main = element("main", "frame");
    const modal = element("dialog", "history");
    modal.setAttribute("aria-label", "Run history");
    app.append(header, pick, message, main, modal);
    function validate(r) {
        const finite = (x) => typeof x === "number" && Number.isFinite(x);
        const valid = (x) => typeof x.passed === "boolean" &&
            finite(x.score) &&
            Array.isArray(x.checks) &&
            x.checks.every((c) => typeof c.name === "string" &&
                finite(c.score) &&
                (c.reason === undefined || typeof c.reason === "string") &&
                (c.judge === undefined ||
                    (c.judge !== null &&
                        typeof c.judge.model === "string" &&
                        typeof c.judge.type === "string" &&
                        Array.isArray(c.judge.scores) &&
                        [1, 3, 5].includes(c.judge.scores.length) &&
                        c.judge.scores.every(finite))) &&
                typeof c.passed === "boolean");
        const metrics = (m) => [m.score, m.pass_rate, m.passed].every(finite) &&
            [m.cost_usd, m.tokens, m.p95_ms].every((n) => n === null || finite(n));
        if (r.schema !== "rolloutbench/release-v1" ||
            typeof r.id !== "string" ||
            typeof r.project !== "string" ||
            typeof r.dataset_hash !== "string" ||
            typeof r.created !== "string" ||
            !Number.isFinite(Date.parse(r.created)) ||
            typeof r.baseline.name !== "string" ||
            typeof r.candidate.name !== "string" ||
            !metrics(r.summary.baseline) ||
            !metrics(r.summary.candidate) ||
            !Array.isArray(r.summary.gates) ||
            !r.summary.gates.every((g) => typeof g.name === "string" &&
                finite(g.limit) &&
                (g.actual === null || finite(g.actual))) ||
            !Array.isArray(r.rows) ||
            !r.rows.length ||
            r.rows.length !== r.summary.total ||
            !r.rows.every((row) => typeof row.id === "string" &&
                Number.isInteger(row.trial) &&
                kinds.includes(row.change) &&
                Array.isArray(row.tags) &&
                row.tags.every((t) => typeof t === "string") &&
                valid(row.baseline) &&
                valid(row.candidate)))
            throw Error();
    }
    pick.onchange = async () => {
        const chosen = Array.from(pick.files ?? []);
        pick.value = "";
        if (!chosen.length)
            return;
        try {
            const incoming = await Promise.all(chosen.map(async (file) => {
                const data = JSON.parse(await file.text());
                validate(data);
                return data;
            }));
            for (const r of incoming)
                if (!runs.some((x) => x.id === r.id))
                    runs.push(r);
            runs.sort((a, b) => b.created.localeCompare(a.created));
            message.textContent = "";
            choose(runs.find((r) => r.id === incoming[0].id));
        }
        catch {
            message.textContent =
                "Could not open that file. Choose results.json from a RolloutBench release run.";
        }
    };
    function choose(run) {
        current = run;
        reference = undefined;
        modal.close();
        render();
        window.scrollTo(0, 0);
    }
    function showHistory() {
        modal.replaceChildren();
        const line = div("line");
        line.append(element("h2", "", "Run history"), button("Close", "outline", () => modal.close()));
        modal.append(line, element("p", "sub", "Select a run to inspect it. Import results.json to add another run in this tab."));
        for (const r of runs) {
            const b = button("", "runrow", () => choose(r));
            b.setAttribute("aria-current", String(r.id === current.id));
            const desc = div();
            desc.append(element("strong", "", r.project + " / " + r.candidate.name), div("sub", date(r) + " · " + r.id.slice(-8)));
            b.append(mark(r.summary.ok), desc, span("rate", pc(r.summary.candidate.pass_rate)));
            modal.append(b);
        }
        modal.showModal();
    }
    function gateText(key, n) {
        if (n === null)
            return "Unknown";
        if (key.endsWith("_ms"))
            return ms(n);
        if (key.endsWith("_usd"))
            return usd(n);
        if (key.endsWith("_pct"))
            return Number(n.toFixed(2)) + "%";
        if ([
            "min_consistency",
            "min_score",
            "max_score_drop",
            "min_pass_rate",
            "max_pass_rate_drop",
        ].includes(key))
            return pc(n);
        return n.toLocaleString("en-US");
    }
    function policy(run) {
        const panel = div("policy");
        panel.id = "policy";
        const rules = div();
        rules.append(element("h3", "", "Release checks"));
        for (const gate of run.summary.gates) {
            const row = div("gate");
            const min = gate.name.startsWith("min_");
            const name = title(gate.name
                .replace(/^(min|max)_/, "")
                .replace(/_pct$/, "")
                .replace(/_usd$/, "")
                .replace(/_ms$/, " latency"));
            row.append(mark(gate.passed), span("", gate.tag ? gate.tag + " / " + name : name), span("rate", gateText(gate.name, gate.actual)), span("sub", (min ? "≥ " : "≤ ") + gateText(gate.name, gate.limit)));
            rules.append(row);
        }
        const meta = div();
        meta.append(element("h3", "", "Run details"));
        const fields = [
            ["Candidate run", run.candidate_run || run.id],
            ["Baseline run", run.baseline_run || "Paired execution"],
            ["Dataset", run.dataset_hash.slice(0, 16)],
            [
                "Passed every trial",
                run.summary.always_passed + " / " + run.summary.cases + " cases",
            ],
        ];
        for (const side of [run.baseline, run.candidate])
            fields.push([
                side.name,
                [side.type, side.model, side.revision].filter(Boolean).join(" · "),
            ]);
        for (const [label, value] of fields) {
            const item = div("property");
            item.append(span("sub", label), span("mono", value));
            meta.append(item);
        }
        panel.append(rules, meta);
        return panel;
    }
    function metrics(run) {
        const group = div("metrics");
        for (const k of [
            "pass_rate",
            "score",
            "p95_ms",
            "cost_usd",
            "tokens",
        ]) {
            const labels = {
                pass_rate: "Pass rate",
                score: "Quality score",
                p95_ms: "P95 latency",
                cost_usd: "Total cost",
                tokens: "Tokens",
            };
            const a = run.summary.baseline[k], b = run.summary.candidate[k];
            const rate = k === "pass_rate" || k === "score";
            const format = (n) => n === null
                ? "Unknown"
                : rate
                    ? pc(n)
                    : k === "p95_ms"
                        ? ms(n)
                        : k === "cost_usd"
                            ? usd(n)
                            : n.toLocaleString("en-US");
            const cell = div("metric");
            const head = div("metric-head");
            head.append(span("muted", labels[k]));
            if (a !== null && b !== null && a !== b) {
                const change = rate
                    ? (b - a) * 100
                    : a === 0
                        ? null
                        : ((b - a) / a) * 100;
                if (change !== null && Number.isFinite(change)) {
                    const better = rate ? change > 0 : change < 0;
                    head.append(span("delta " + (better ? "good" : "bad"), (change > 0 ? "+" : "−") +
                        Number(Math.abs(change).toFixed(1)) +
                        (rate ? " pp" : "%")));
                }
            }
            cell.append(head, div("figure", format(b)), div("sub", "Baseline " + format(a)));
            const chart = div("comparison-bars");
            if (a !== null && b !== null) {
                for (const n of [a, b]) {
                    const bar = span();
                    bar.style.width =
                        (rate ? 100 * n : (100 * n) / Math.max(a, b, 0.00000001)) + "%";
                    chart.append(bar);
                }
            }
            else
                chart.append(span("sub", "Incomplete data"));
            cell.append(chart);
            group.append(cell);
        }
        return group;
    }
    function checkTable(row) {
        const section = div("checks");
        const header = div("check");
        header.append(span("muted", "Rubric"), span("muted", "Baseline"), span("muted", "Candidate"));
        section.append(header);
        const [a, b] = [row.baseline, row.candidate];
        for (const name of new Set([...a.checks, ...b.checks].map((c) => c.name))) {
            const line = div("check");
            line.append(span("", name));
            for (const side of [a, b]) {
                const item = side.checks.find((c) => c.name === name);
                const text = span("check-score", item ? pc(item.score) : "—");
                if (item) {
                    text.prepend(mark(item.passed));
                    text.title =
                        (item.passed ? "Passed" : "Failed") + " · Weight " + item.weight;
                }
                line.append(text);
            }
            section.append(line);
            const judged = [a, b].map((side) => side.checks.find((c) => c.name === name));
            if (judged.some((item) => item?.judge)) {
                const evidence = element("details", "judge-evidence");
                const tag = judged.find((c) => c?.judge)?.judge;
                evidence.append(element("summary", "", "AI judge · " + tag?.model));
                for (const [i, item] of judged.entries()) {
                    if (!item?.judge)
                        continue;
                    const meta = item.judge;
                    const cell = div("judge-observation");
                    cell.append(element("strong", "", i === 0 ? "Baseline" : "Candidate"), span("muted", meta.scores.map(pc).join(" / ") +
                        " · " +
                        meta.type +
                        " · " +
                        meta.revision));
                    cell.append(element("p", "", item.reason ??
                        "Reason withheld. Save with --include-values only for reviewed data."));
                    const usage = [
                        meta.tokens !== null ? meta.tokens + " judge tokens" : "",
                        meta.cost_usd !== null ? "$" + meta.cost_usd + " judge cost" : "",
                    ].filter(Boolean);
                    if (usage.length)
                        cell.append(span("muted", usage.join(" · ")));
                    evidence.append(cell);
                }
                section.append(evidence);
            }
        }
        return section;
    }
    function textBox(label, value) {
        const box = div("text-box");
        box.append(span("muted", label), element("pre", "", pretty(value)));
        return box;
    }
    function detail(row, run) {
        const side = div("detail");
        const heading = div("line");
        heading.append(element("h3", "case-name", row.id), span("badge " + row.change, labels[row.change]));
        side.append(heading);
        if (row.tags.length)
            side.append(div("sub tags", row.tags.join("   /   ")));
        if ("input" in row)
            side.append(textBox("Input", row.input));
        else
            side.append(div("redacted", "Values hidden. Run with --include-values to inspect inputs and outputs on trusted data."));
        if ("expected" in row)
            side.append(textBox("Expected", row.expected));
        side.append(checkTable(row));
        const pair = div("outputs");
        for (const which of ["baseline", "candidate"]) {
            const v = row[which], box = div("output " + which);
            const head = div("side-heading");
            head.append(mark(v.passed), element("strong", "", run[which].name));
            box.append(head);
            if (v.error)
                box.append(element("pre", "bad", v.error));
            else if ("output" in v)
                box.append(element("pre", "", pretty(v.output)));
            else
                box.append(span("sub", "Output hidden"));
            const facts = div("facts");
            facts.append(span("", v.latency_ms === null ? "No timing" : ms(v.latency_ms)), span("", v.cost_usd === null ? "Cost unknown" : usd(v.cost_usd)));
            if (v.input_tokens !== null && v.output_tokens !== null)
                facts.append(span("", v.input_tokens + " in / " + v.output_tokens + " out"));
            box.append(facts);
            pair.append(box);
        }
        side.append(pair);
        return side;
    }
    function explorer(run) {
        const outer = div("explorer"), toolbar = div("toolbar");
        const titleArea = div("section-title");
        const count = span("count", String(run.rows.length));
        titleArea.append(element("h2", "", "Test cases"), count);
        const list = div("list"), preview = div("preview");
        const query = element("input");
        query.type = "search";
        query.placeholder = "Search cases";
        query.setAttribute("aria-label", "Search cases");
        const controls = div("controls");
        const search = div("search");
        search.append(icon("M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Zm-2 6 5 5"), query);
        const results = select("Filter by outcome", [
            ["", "All outcomes"],
            ...kinds.map((k) => [k, labels[k]]),
        ], () => refresh());
        const tags = select("Filter by tag", [
            ["", "All tags"],
            ...Array.from(new Set(run.rows.flatMap((r) => r.tags)))
                .sort()
                .map((s) => [s, s]),
        ], () => refresh());
        controls.append(search, results, tags);
        toolbar.append(titleArea, controls);
        const grid = div("grid");
        const listWrap = div("list-wrap");
        const heading = div("list-head");
        heading.append(span("", "Case"), span("", "Quality"), span("", "Latency"));
        listWrap.append(heading, list);
        grid.append(listWrap, preview);
        outer.append(toolbar, grid);
        const ordered = [...run.rows].sort((a, b) => kinds.indexOf(a.change) - kinds.indexOf(b.change));
        let selected = ordered[0];
        let visible = [];
        let limit = 80;
        function activate(row, focus = false) {
            selected = row;
            const i = visible.indexOf(row);
            if (i >= limit) {
                limit = i + 80;
                fill();
            }
            const nodes = list.querySelectorAll(".trial");
            nodes.forEach((b, j) => b.setAttribute("aria-pressed", String(i === j)));
            if (focus) {
                const btn = nodes[i];
                btn?.focus();
                btn?.scrollIntoView({ block: "nearest" });
            }
            preview.replaceChildren(detail(row, run));
        }
        function fill() {
            list.replaceChildren();
            for (const [i, row] of visible.slice(0, limit).entries()) {
                const item = button("", "trial", () => {
                    activate(row);
                    if (matchMedia("(max-width:820px)").matches)
                        preview.scrollIntoView({ block: "start" });
                });
                item.setAttribute("aria-pressed", String(selected === row));
                item.onkeydown = (e) => {
                    if (!["ArrowDown", "ArrowUp"].includes(e.key))
                        return;
                    e.preventDefault();
                    const next = visible[i + (e.key === "ArrowDown" ? 1 : -1)];
                    if (next)
                        activate(next, true);
                };
                const name = div("trial-name");
                name.append(span("dot " + row.change), span("", row.id + (run.repeat > 1 ? " · " + row.trial : "")));
                const a = row.baseline, b = row.candidate;
                const field = span("value " + (!b.passed ? "bad" : ""), pc(b.score));
                item.append(name, field, span("value", b.latency_ms === null ? "—" : ms(b.latency_ms)));
                item.setAttribute("aria-description", labels[row.change] + " · Baseline quality " + pc(a.score));
                list.append(item);
            }
            if (limit < visible.length)
                list.append(button("Show more", "more", () => {
                    limit += 80;
                    fill();
                }));
        }
        function refresh() {
            const q = query.value.trim().toLowerCase();
            visible = ordered.filter((r) => (!results.value || results.value === r.change) &&
                (!tags.value || r.tags.includes(tags.value)) &&
                (!q ||
                    [
                        r.id,
                        ...r.tags,
                        pretty(r.input),
                        pretty(r.baseline.output),
                        pretty(r.candidate.output),
                        ...r.candidate.checks.map((c) => c.name),
                    ]
                        .join(" ")
                        .toLowerCase()
                        .includes(q)));
            count.textContent = String(visible.length);
            limit = 80;
            fill();
            if (!visible.length) {
                const reset = button("Reset filters", "outline", () => {
                    results.value = tags.value = query.value = "";
                    refresh();
                });
                const empty = div("empty", "No matching cases");
                empty.append(reset);
                list.append(empty);
                preview.replaceChildren();
                return;
            }
            activate(visible.includes(selected) ? selected : visible[0]);
            list.scrollTop = 0;
        }
        query.oninput = refresh;
        refresh();
        return outer;
    }
    function render() {
        const run = comparison(), s = run.summary;
        document.title =
            run.project + " · " + run.candidate.name + " · RolloutBench";
        link.textContent = run.project;
        const intro = div("intro"), heading = element("h1");
        const prefix = div("prefix");
        prefix.append(span("overline", "Release comparison"), span("sub", date(run)), span("sub mono", run.dataset_hash.slice(0, 8)));
        if (run.scope)
            prefix.append(span("label", "Filtered · " + run.scope));
        const replay = [run.baseline, run.candidate].some((t) => t.type === "replay");
        if (replay)
            prefix.append(span("label", "Recorded data"));
        if (reference)
            prefix.append(span("label", "Comparison preview"));
        const stack = div("identity");
        const arrow = icon("M3 12h18m-7-7 7 7-7 7");
        heading.append(span("", run.baseline.name), arrow, span("", run.candidate.name));
        const verdict = span("verdict " + (s.ok ? "pass" : "block"), s.ok ? "Passed" : "Blocked");
        verdict.prepend(mark(s.ok));
        const idLine = div("heading");
        idLine.append(heading, verdict);
        const overview = div("overview");
        const stats = [
            [
                "regression",
                s.regressions + (s.regressions === 1 ? " regression" : " regressions"),
            ],
            ["fix", s.fixes + (s.fixes === 1 ? " fix" : " fixes")],
        ];
        if (s.errors)
            stats.push(["error", s.errors + (s.errors === 1 ? " error" : " errors")]);
        overview.append(span("", s.candidate.passed + " of " + s.total + " trials passed"));
        for (const [kind, text] of stats) {
            const entry = span("stat", text);
            entry.prepend(span("dot " + kind));
            overview.append(entry);
        }
        stack.append(prefix, idLine, overview);
        const checks = policy(run);
        checks.hidden = true;
        const toggle = button("Release checks", "outline", () => {
            checks.hidden = !checks.hidden;
            toggle.setAttribute("aria-expanded", String(!checks.hidden));
        });
        toggle.setAttribute("aria-controls", "policy");
        toggle.setAttribute("aria-expanded", "false");
        toggle.append(icon("M6 9l6 6 6-6"));
        const actions = div("actions");
        actions.append(toggle);
        intro.append(stack, actions);
        const content = [intro];
        const options = runs.filter(compatible);
        if (options.length) {
            const form = div("baselines");
            const choices = select("Compare against", [
                ["", current.baseline.name + " · original baseline"],
                ...options.map((r) => [
                    r.id,
                    r.candidate.name + " · " + date(r) + " · " + r.id.slice(-6),
                ]),
            ], (id) => {
                reference = options.find((r) => r.id === id);
                render();
                main.querySelector(".baselines select")?.focus();
            });
            choices.value = reference?.id || "";
            form.append(span("muted", "Compare against"), choices);
            if (reference)
                form.append(span("sub", "Preview only. Saved results stay unchanged."));
            content.push(form);
        }
        content.push(checks, metrics(run), explorer(run));
        const foot = element("footer");
        foot.append(span("", "RolloutBench   /   " +
            (replay
                ? "Replay values come from your fixtures."
                : "Offline report. No data leaves this page.")), span("mono", run.id));
        main.replaceChildren(...content, foot);
    }
    render();
})();
