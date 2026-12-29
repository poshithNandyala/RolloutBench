// The viewer is compiled into the Python wheel. Every dynamic string is a text node.
type Change =
  | "regression"
  | "persistent"
  | "uncovered"
  | "stable"
  | "failed"
  | "fixed";
type Diff = {
  path?: string;
  change: string;
  before?: unknown;
  after?: unknown;
};
type Call = {
  seq: number;
  tool: string;
  kind: string;
  result: string;
  changes: Diff[];
  args?: unknown[];
  kwargs?: Record<string, unknown>;
  response?: unknown;
  error?: string;
};
type Side = {
  status: string;
  error?: string;
  fired: boolean;
  events: Call[];
  checks: { label: string; ok: boolean; violated_at?: number }[];
  state?: unknown;
  output?: unknown;
  differences: Diff[];
};
type Row = {
  id: string;
  trial: number;
  case: string;
  description: string;
  phase: string;
  target: string | null;
  candidate: Side;
  baseline: Side | null;
  change: Change;
  divergence: number | null;
  request?: unknown;
  initial?: unknown;
  expected?: unknown;
};
type Evidence = {
  ok: boolean;
  filtered?: string;
  values: boolean;
  repeat: number;
  rows: Row[];
  summary: {
    total: number;
    passed: number;
    regressions: number;
    fixed: number;
    uncovered: number;
    cases: number;
    scenarios: number;
    always_passed: number;
    faults_planned: number;
    faults_fired: number;
  };
};
const app = document.querySelector<HTMLElement>("#app")!;
const data: Evidence = JSON.parse(
  document.querySelector("#evidence")!.textContent!,
);
const s = data.summary;
const dual = !!data.rows[0]!.baseline;
const bad = (r: Row) =>
  r.change === "uncovered" || r.candidate.status !== "pass";
const labels = {
  regression: "Regression",
  persistent: "Still failing",
  uncovered: "Uncovered",
  stable: "Passed",
  failed: "Failed",
  fixed: "Fixed",
};
const tone = (r: Row) =>
  r.change === "uncovered"
    ? "warning"
    : bad(r)
      ? "danger"
      : r.change === "fixed"
        ? "fixed"
        : "good";
const control = (r: Row) => r.phase === "clean";
const phase = (r: Row) =>
  control(r) ? "Control" : r.phase === "after" ? "After write" : "Before write";
const json = (v: unknown) => JSON.stringify(v, null, 2) ?? "—";
const selectInitial = (rows: Row[]) =>
  rows.find(bad) ?? rows.find((r) => r.change === "fixed") ?? rows[0]!;
let selected = selectInitial(data.rows);
let filter = "All";
let query = "";
let tab = "Overview";

function node<K extends keyof HTMLElementTagNameMap>(
  name: K,
  cls = "",
  text?: string,
) {
  const element = document.createElement(name);
  element.className = cls;
  if (text !== undefined) element.textContent = text;
  return element;
}
function box(cls = "", text?: string) {
  return node("div", cls, text);
}
function tag(text: string, cls = "") {
  return node("span", cls, text);
}
function action(text: string, cls: string, listener: () => void) {
  const b = node("button", cls, text);
  b.type = "button";
  b.addEventListener("click", listener);
  return b;
}
const glyphs = {
  copy: "M9 8h11v13H9z M5 16H3V3h12v2",
  download: "M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5",
  check: "M4 13l5 5L20 6",
  cross: "m6 6 12 12M6 18 18 6",
  arrow: "M3 12h17m-6-6 6 6-6 6",
  help: "M12 22a10 10 0 1 1 0-20 10 10 0 1 1 0 20M9 9a3 3 0 1 1 5 2c-1.5 1-2 1.5-2 3m0 3v.1",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6",
  diff: "M4 4h5l8 16h4M4 20h5l8-16h4",
  down: "m6 9 6 6 6-6",
  next: "m9 6 6 6-6 6",
  prev: "m15 6-6 6 6 6",
  warn: "M12 5v9m0 4v1",
};
function icon(key: keyof typeof glyphs, size = 16) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", glyphs[key]);
  svg.append(path);
  return svg;
}
function iconButton(
  key: keyof typeof glyphs,
  title: string,
  fn: () => void,
  cls = "btn",
) {
  const b = action("", cls, fn);
  b.title = title;
  b.setAttribute("aria-label", title);
  b.append(icon(key));
  return b;
}
function statusIcon(r: Row) {
  const badge = tag("", "dot " + tone(r));
  badge.append(
    icon(r.change === "uncovered" ? "warn" : bad(r) ? "cross" : "check", 12),
  );
  return badge;
}
function saveFile() {
  const url = URL.createObjectURL(
    new Blob([json(data) + "\n"], { type: "application/json" }),
  );
  const link = node("a");
  link.href = url;
  link.download = "rolloutbench.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 500);
}

const header = node("header", "top");
const nav = box("wrap nav");
const logo = box("brand");
const mark = box("logo");
mark.append(box(), box(), box());
logo.append(mark, tag("RolloutBench"), tag("Recovery report", "subtitle"));
const guide = node("dialog", "guide");
const closeGuide = iconButton("cross", "Close guide", () => guide.close());
guide.append(closeGuide, node("h2", "", "Reading this report"));
for (const [title, text] of [
  [
    "Control",
    "Each version runs in a fresh test environment. Successful writes from both controls determine the fault targets, alongside targets pinned in the suite.",
  ],
  [
    "Before write",
    "The selected call raises a timeout before reaching the tool. The agent needs to recover the missing work.",
  ],
  [
    "After write",
    "The same timeout reaches the agent after the tool returns. Check the state changes to see whether anything committed. Retrying may duplicate the effect.",
  ],
  [
    "Comparison",
    "A regression is a passing baseline and a failing candidate. A fix is the reverse. Uncovered means an expected write or a planned timeout was missed. One uncovered or failed candidate trial fails the run.",
  ],
  [
    "Reading traces",
    "The first difference compares observed calls in order. A different step is a debugging lead. Only the configured contracts and coverage decide the outcome.",
  ],
  [
    "Data",
    "Everything here is a snapshot. Opening this file sends no requests and never runs the agent. Rerunning a command executes trusted local code again.",
  ],
]) {
  guide.append(node("h3", "", title), node("p", "", text));
}
const how = iconButton(
  "help",
  "Reading this report",
  () => guide.showModal(),
  "btn subtle",
);
how.append(tag("Guide"));
const save = iconButton("download", "Download results JSON", saveFile);
save.append(tag("Export JSON"));
nav.append(logo, how, save);
header.append(nav);
const wrap = box("wrap page");
const intro = box("intro");
const title = box("heading");
title.append(
  node("h1", "", dual ? "Agent comparison" : "Agent check"),
  tag(
    data.ok ? "Checks passed" : "Checks failed",
    "pill " + (data.ok ? "good" : "danger"),
  ),
);
const info = box("runmeta");
info.append(
  tag(data.filtered ? "Filtered run" : "Full suite"),
  tag(data.values ? "Values included" : "Values hidden"),
);
intro.append(title, info);

const stats = box("stats");
function metric(text: string, main: string, color = "", foot?: string) {
  const m = box("metric " + color);
  m.append(tag(text, "label"), box("big", main));
  if (foot) m.append(tag(foot, "note"));
  stats.append(m);
  return m;
}
const first = metric(
  dual ? "Candidate passes" : "Trials passed",
  s.passed + " / " + s.total,
);
const bar = box("bar");
for (const [total, c] of [
  [s.passed, "green"],
  [s.total - s.passed - s.uncovered, "red"],
  [s.uncovered, "amber"],
] as const) {
  if (total > 0) {
    const segment = box(c);
    segment.style.flex = String(total);
    bar.append(segment);
  }
}
first.append(bar);
if (dual) {
  metric(
    "Regressions",
    String(s.regressions),
    s.regressions ? "redtext" : "",
    "Pass → fail",
  );
  metric("Fixes", String(s.fixed), s.fixed ? "tealtext" : "", "Fail → pass");
} else {
  metric(
    "Failed",
    String(s.total - s.passed - s.uncovered),
    "",
    "Excludes uncovered",
  );
  metric("Cases", String(s.cases), "", "Distinct fixtures");
}
metric(
  "Uncovered",
  String(s.uncovered),
  s.uncovered ? "ambertext" : "",
  "Missing coverage",
);
metric(
  "Faults triggered",
  s.faults_fired + " / " + s.faults_planned,
  "",
  dual ? "Across both versions" : "Across trials",
);
const split = box("split");
const aside = node("aside", "panel");
const detail = node("section", "panel detail");
detail.id = "detail";
detail.setAttribute("aria-label", "Selected trial");
const panelTitle = box("listTitle");
const count = tag("", "count");
panelTitle.append(node("h2", "", "Scenarios"), count);
const search = box("search");
const input = node("input");
input.type = "search";
input.placeholder = "Find a case or tool";
input.setAttribute("aria-label", "Find a case or tool");
input.oninput = () => {
  query = input.value.toLowerCase();
  refresh(true);
};
search.append(icon("search"), input);
const filters = box("filters");
const list = box("list");
const filterNames = dual
  ? ["All", "Issues", "Fixes"]
  : ["All", "Issues", "Passed"];
for (const name of filterNames) {
  const b = action(name, "filter", () => {
    filter = name;
    refresh(true);
  });
  filters.append(b);
}
aside.append(panelTitle, search, filters, list);
split.append(aside, detail);
wrap.append(intro, stats);
if (data.repeat > 1)
  wrap.append(
    box(
      "banner",
      s.always_passed +
        " of " +
        s.scenarios +
        " scenarios passed on every repetition. Counts above include all " +
        data.repeat +
        " trials per scenario.",
    ),
  );
wrap.append(split);
app.append(header, wrap, guide);
const matches = (r: Row) =>
  (filter === "All" ||
    (filter === "Issues"
      ? bad(r)
      : filter === "Fixes"
        ? r.change === "fixed"
        : !bad(r))) &&
  (r.id + " " + phase(r) + " " + labels[r.change] + " " + r.description)
    .toLowerCase()
    .includes(query);
function choose(r: Row, scroll = false) {
  selected = r;
  refresh(false);
  if (scroll && window.innerWidth < 850)
    detail.scrollIntoView({ block: "start" });
}
function refresh(auto: boolean) {
  const rows = data.rows.filter(matches);
  if (auto && rows.length && !rows.includes(selected))
    selected = selectInitial(rows);
  const focus =
    document.activeElement instanceof HTMLButtonElement &&
    list.contains(document.activeElement);
  for (const b of filters.children)
    b.setAttribute("aria-pressed", String(b.textContent === filter));
  count.textContent = rows.length + " / " + s.total;
  list.replaceChildren();
  let group = "";
  for (const r of rows) {
    if (group !== r.case) {
      group = r.case;
      list.append(box("group", group));
    }
    const item = action("", "row", () => choose(r, true));
    item.setAttribute("aria-pressed", String(r === selected));
    item.title = r.id + " · " + labels[r.change];
    item.setAttribute("aria-label", item.title + " · Trial " + r.trial);
    item.append(
      statusIcon(r),
      tag(r.target?.replace("#", " #") ?? "No fault", "tool"),
      tag(phase(r), "phase"),
    );
    if (data.repeat > 1) item.append(tag("T" + r.trial, "trial"));
    list.append(item);
    if (focus && r === selected) item.focus({ preventScroll: true });
  }
  if (!rows.length) {
    list.append(box("empty", "No matching trials."));
    detail.replaceChildren(box("empty", "Clear the filters to view a trial."));
    return;
  }
  renderDetail(rows);
}

function sideStatus(side: Side) {
  return tag(
    side.status,
    "state " +
      (side.status === "pass"
        ? "good"
        : side.status === "uncovered"
          ? "warning"
          : "danger"),
  );
}
function eventCard(call: Call | undefined, index: number, different: boolean) {
  if (!call) return box("event missing", "No call at step " + index);
  const card = node("details", "event" + (different ? " divergent" : ""));
  const top = node("summary");
  const name = tag(call.tool, "tool");
  const result = tag(
    call.error ??
      call.result.replace("_before", " · before").replace("_after", " · after"),
    "result " +
      (call.result === "ok"
        ? "tealtext"
        : call.result === "raised"
          ? "redtext"
          : "ambertext"),
  );
  top.append(tag(String(index), "step"), name, result, icon("down", 13));
  card.append(top);
  const body = box("callBody");
  if (data.values) {
    if (call.args?.length)
      body.append(
        box("keyword", "Arguments"),
        node("pre", "", json(call.args)),
      );
    if (Object.keys(call.kwargs ?? {}).length)
      body.append(
        box("keyword", "Named arguments"),
        node("pre", "", json(call.kwargs)),
      );
    if ("response" in call)
      body.append(
        box("keyword", "Returned"),
        node("pre", "", json(call.response)),
      );
  }
  body.append(
    box(
      "keyword",
      call.changes.length ? "State changes" : "No observed state change",
    ),
  );
  for (const d of call.changes)
    body.append(
      node(
        "code",
        "delta",
        d.path === undefined
          ? d.change
          : d.path +
              "   " +
              ("before" in d ? json(d.before) : "∅") +
              " → " +
              ("after" in d ? json(d.after) : "∅"),
      ),
    );
  card.append(body);
  return card;
}
function columns(r: Row) {
  const pairs: [string, Side][] = [["Candidate", r.candidate]];
  if (r.baseline) pairs.unshift(["Baseline", r.baseline]);
  return pairs;
}
function trace(r: Row, open: boolean) {
  const section = box("trace");
  const heading = box("sectionTitle");
  heading.append(node("h3", "", "Tool calls"));
  if (r.divergence)
    heading.append(tag("First difference at step " + r.divergence, "mark"));
  section.append(heading);
  const cols = columns(r);
  const grid = box("grid" + (dual ? "" : " single"));
  for (const [name, side] of cols) {
    const h = box("traceHeader");
    h.append(tag(name), sideStatus(side));
    grid.append(h);
  }
  const n = Math.max(...cols.map(([, a]) => a.events.length));
  for (let i = 0; i < n; i++) {
    for (const [, a] of cols) {
      const card = eventCard(a.events[i], i + 1, r.divergence === i + 1);
      if (open && card instanceof HTMLDetailsElement) card.open = true;
      grid.append(card);
    }
  }
  section.append(grid);
  if (n === 0) section.append(box("note", "No tools were called."));
  return section;
}
function summaryPanel(r: Row) {
  const body = box("overview");
  const old = r.baseline;
  const sameReply =
    old &&
    data.values &&
    !old.error &&
    !r.candidate.error &&
    json(old.output) === json(r.candidate.output);
  if (r.change === "uncovered" || r.candidate.error || old?.error) {
    for (const [name, side] of columns(r)) {
      if (side.error)
        body.append(box("notice", name + " raised " + side.error));
      if ((r.target && !side.fired) || side.status === "uncovered")
        body.append(
          box(
            "notice",
            name +
              (r.target
                ? " did not trigger the selected timeout."
                : " had no successful write."),
          ),
        );
    }
  }
  const diffSide = r.change === "fixed" && old ? old : r.candidate;
  const diffs = diffSide.differences;
  if (diffs.length) {
    const title = box("sectionTitle");
    title.append(
      node(
        "h3",
        "",
        r.change === "fixed"
          ? "Resolved state differences"
          : "Unexpected state",
      ),
    );
    if (sameReply) title.append(tag("Identical agent replies", "mark"));
    body.append(title);
    if (data.values) {
      const table = node("table", "diffs");
      const top = table.createTHead().insertRow();
      const found = r.change === "fixed" ? "Baseline" : "Candidate";
      for (const text of ["Field", "Expected", found])
        top.append(node("th", "", text));
      const tbody = table.createTBody();
      for (const item of diffs) {
        const tr = tbody.insertRow();
        tr.insertCell().textContent = item.path || "Root";
        tr.insertCell().textContent =
          "before" in item ? json(item.before) : "Missing";
        tr.insertCell().textContent =
          "after" in item ? json(item.after) : "Missing";
      }
      body.append(table);
    } else
      body.append(
        box(
          "notice",
          diffs.length + " field differences. This report excludes values.",
        ),
      );
  }
  const checks = box("checks");
  const columnsHead = box("checkRow checkHeading");
  columnsHead.append(tag("Contract"));
  for (const [name] of columns(r)) columnsHead.append(tag(name));
  checks.append(columnsHead);
  r.candidate.checks.forEach((c, i) => {
    const line = box("checkRow");
    line.append(tag(c.label));
    for (const [, side] of columns(r)) {
      const check = side.checks[i]!;
      const text = check.ok
        ? "Pass"
        : check.violated_at
          ? "Fail · step " + check.violated_at
          : "Fail";
      const el = tag(text, check.ok ? "tealtext" : "redtext");
      el.prepend(icon(check.ok ? "check" : "cross", 14));
      line.append(el);
    }
    checks.append(line);
  });
  body.append(checks, trace(r, false));
  return body;
}
function snapshots(r: Row) {
  const panel = box("snapshots");
  if (!data.values) {
    panel.append(
      box(
        "notice",
        "This report omits payloads. Use --include-values only with data you can safely share.",
      ),
    );
    return panel;
  }
  for (const [key, title] of [
    ["output", "Agent replies"],
    ["state", "Final state"],
  ] as const) {
    panel.append(node("h3", "", title));
    const cols = box("grid" + (dual ? "" : " single"));
    for (const [name, side] of columns(r)) {
      const cell = box("valueCell");
      cell.append(tag(name, "label"), node("pre", "", json(side[key])));
      cols.append(cell);
    }
    panel.append(cols);
  }
  for (const [title, v] of [
    ["Request", r.request],
    ["Initial state", r.initial],
    ["Expected state", r.expected],
  ] as const) {
    if (v !== null)
      panel.append(node("h3", "", title), node("pre", "", json(v)));
  }
  return panel;
}
function renderDetail(visible: Row[]) {
  const i = visible.indexOf(selected),
    r = selected;
  const head = box("detailHead");
  const summary = box("chosen");
  const pill = tag(labels[r.change], "pill " + tone(r));
  summary.append(pill, tag(r.case, "selectedCase"));
  if (data.repeat > 1) summary.append(tag("Trial " + r.trial, "trial"));
  const back = iconButton(
    "prev",
    "Previous trial",
    () => choose(visible[i - 1]!),
    "sm",
  );
  const next = iconButton(
    "next",
    "Next trial",
    () => choose(visible[i + 1]!),
    "sm",
  );
  back.disabled = i === 0;
  next.disabled = i === visible.length - 1;
  summary.append(back, next);
  head.append(summary);
  const title = node(
    "h2",
    "trialName",
    control(r)
      ? "No fault injected"
      : r.phase === "before"
        ? "Timeout before write"
        : "Timeout after write",
  );
  if (r.target) title.append(tag(r.target.replace("#", " #"), "tool chip"));
  head.append(title, node("p", "description", r.description));
  const tabs = box("tabs");
  const body = box("panelBody");
  const refreshTab = () => {
    for (const t of tabs.children)
      t.setAttribute("aria-pressed", String(t.textContent === tab));
    body.replaceChildren(
      tab === "Overview"
        ? summaryPanel(r)
        : tab === "Trace"
          ? trace(r, true)
          : snapshots(r),
    );
  };
  for (const name of ["Overview", "Trace", "Data"]) {
    tabs.append(
      action(name, "tab", () => {
        tab = name;
        refreshTab();
      }),
    );
  }
  head.append(tabs);
  refreshTab();
  const rerun = box("rerun");
  const cmd = app.dataset.command + ' --only "' + r.id + '"';
  const clip = iconButton(
    "copy",
    "Copy rerun command",
    async () => {
      try {
        await navigator.clipboard.writeText(cmd);
        clip.replaceChildren(icon("check"), tag("Copied"));
      } catch {
        const range = document.createRange();
        range.selectNodeContents(code);
        const sel = window.getSelection();
        sel?.removeAllRanges();
        sel?.addRange(range);
        clip.replaceChildren(tag("Selected"));
      }
    },
    "btn small",
  );
  clip.append(tag("Copy"));
  const code = node("code", "", cmd);
  rerun.append(code, clip);
  detail.replaceChildren(head, body, rerun);
}
refresh(true);
