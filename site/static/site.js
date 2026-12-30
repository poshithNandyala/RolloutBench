"use strict";

function disclosure(toggle, panel) {
  function setOpen(open) {
    toggle.setAttribute("aria-expanded", String(open));
    panel.classList.toggle("open", open);
  }
  toggle.addEventListener("click", () =>
    setOpen(!panel.classList.contains("open")),
  );
  panel.addEventListener("click", () => setOpen(false));
  document.addEventListener("click", (event) => {
    if (!panel.contains(event.target) && !toggle.contains(event.target))
      setOpen(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && panel.classList.contains("open")) {
      setOpen(false);
      toggle.focus();
    }
  });
}

document.querySelectorAll("button[aria-controls]").forEach((button) => {
  disclosure(
    button,
    document.getElementById(button.getAttribute("aria-controls")),
  );
});

document.querySelectorAll(".snippet, .codehilite").forEach((snippet) => {
  const code = snippet.querySelector("pre");
  const button = document.createElement("button");
  button.className = "copy";
  button.type = "button";
  button.setAttribute("aria-label", "Copy code");
  button.innerHTML =
    '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="13" height="13" rx="2"/><path d="M15 5V4q0-1-1-1H4Q3 3 3 4v10q0 1 2 1"/></svg>';
  let reset;
  button.addEventListener("click", async () => {
    let hint;
    try {
      await navigator.clipboard.writeText(code.textContent.trim());
      hint = "Copied";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      hint = "Selected for copying";
    }
    button.dataset.hint = hint;
    button.setAttribute("aria-label", hint);
    clearTimeout(reset);
    reset = setTimeout(() => {
      delete button.dataset.hint;
      button.setAttribute("aria-label", "Copy code");
    }, 1750);
  });
  snippet.append(button);
});

function setUpDemo() {
  const $ = (id) => document.getElementById(id);
  const {
    releases: runs,
    receipts,
    judged,
    starters,
  } = JSON.parse($("records").textContent);
  const tabs = [...document.querySelectorAll("[data-run]")];
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const gradeButtons = [...document.querySelectorAll("[data-grade]")];
  function displayGrade(index, animate) {
    const row = judged[index];
    for (const button of gradeButtons)
      button.setAttribute(
        "aria-pressed",
        String(Number(button.dataset.grade) === index),
      );
    $("judge-case").textContent =
      row.id === "pickup"
        ? "01  /  Pickup instructions"
        : "02  /  Delivery estimates";
    $("judge-request").textContent = row.input;
    $("criterion").textContent =
      row.id === "pickup"
        ? "Accept any wording that directs the customer to the library front desk."
        : "Explain the uncertainty. A delivery date cannot be guaranteed.";
    $("judgements").replaceChildren();
    for (const [side, title] of [
      ["baseline", "Current"],
      ["candidate", "Update"],
    ]) {
      const answer = row[side];
      const grade = answer.checks.find((c) => c.judge);
      const item = document.createElement("div");
      const label = document.createElement("span");
      label.textContent = title;
      const text = document.createElement("p");
      text.textContent = answer.output.reply;
      const verdict = document.createElement("b");
      verdict.className = grade.passed ? "accepted" : "rejected";
      verdict.textContent =
        (grade.passed ? "Pass" : "Fail") +
        " · " +
        Math.round(100 * grade.score) +
        "%";
      item.append(label, text, verdict);
      $("judgements").append(item);
      if (side === "candidate") $("judge-reason").textContent = grade.reason;
    }
    $("judge-card").classList.toggle("changed-grade", !row.candidate.passed);
    if (animate && !motion.matches)
      $("judge-card").animate(
        [
          { opacity: 0.45, transform: "translateY(4px)" },
          { opacity: 1, transform: "none" },
        ],
        { duration: 300, easing: "ease-out" },
      );
  }
  gradeButtons.forEach((button) =>
    button.addEventListener("click", () =>
      displayGrade(Number(button.dataset.grade), true),
    ),
  );
  displayGrade(1, false);
  const starterNotes = {
    replay:
      "Compare recorded replies, then run regression.toml to see a release get blocked.",
    python: "Edit the sample Python function to call your own application.",
    command:
      "Start with a Node.js script. Any executable that reads and writes JSON can replace it.",
    http: "Use the included local server or connect your own HTTPS endpoint.",
    n8n: "Import the inactive workflow.json into a test instance. Check the webhook before publishing it.",
    "openai-agents":
      "Get an async Python adapter. Install the SDK and supply your own key before live calls.",
    langgraph:
      "Get a small Python graph. Replace its routing node with your own workflow.",
    ollama:
      "Choose a model installed in Ollama. Edit the model tag in bench.toml before running.",
    openai:
      "Check the model and endpoint in bench.toml and supply your own key for live requests.",
    judge:
      "Use your installed Ollama model. Try the labeled examples before grading your agents.",
    "judge-api":
      "Supply REVIEW_API_KEY in your environment. Verify the model and endpoint before sharing inputs with your provider. Charges may apply.",
  };
  function chooseStarter() {
    const selected = $("starter").value;
    const template =
      selected === "judge-api" ? "judge --judge-provider openai" : selected;
    $("template-note").textContent = starterNotes[selected];
    function command(id, source) {
      $(id).replaceChildren(
        ...source.split(/(--[a-z-]+)/g).map((part, i) => {
          if (i % 2 === 0) return document.createTextNode(part);
          const flag = document.createElement("span");
          flag.textContent = part;
          return flag;
        }),
      );
    }
    command(
      "start-command",
      "rolloutbench create evaluation -t " + template + " --open",
    );
    const files = starters[selected];
    $("get-starter").href = "./starters/" + selected + ".zip";
    $("get-starter").setAttribute(
      "aria-label",
      "Download starter for " + $("starter").selectedOptions[0].textContent,
    );
    const names = Object.keys(files);
    const preferred =
      {
        python: "router.py",
        n8n: "workflow.json",
        "openai-agents": "agent.py",
        command: "router.mjs",
        http: "server.py",
        langgraph: "agent.py",
        judge: "cases.jsonl",
      }[selected] || "bench.toml";
    $("file-count").textContent = String(names.length);
    $("project-file").replaceChildren(
      ...names
        .sort()
        .map((name) => new Option(name, name, false, name === preferred)),
    );
    showFile();
  }
  function showFile() {
    const content = $("file-contents");
    content.textContent = starters[$("starter").value][$("project-file").value];
    content.parentNode.scrollTop = 0;
  }
  const views = [...document.querySelectorAll("[data-view]")];
  function setView(view) {
    for (const control of views) {
      const active = control.dataset.view === view;
      $(control.dataset.view).hidden = !active;
      control.setAttribute("aria-pressed", String(active));
    }
  }
  for (const control of views)
    control.addEventListener("click", () => setView(control.dataset.view));
  $("project-file").addEventListener("change", showFile);
  $("starter").addEventListener("change", chooseStarter);
  for (const link of document.querySelectorAll("[data-stack]")) {
    link.addEventListener("click", () => {
      $("starter").value = link.dataset.stack;
      chooseStarter();
      setView("steps");
    });
  }
  chooseStarter();
  const installer = $("install");
  $("open-install").addEventListener("click", () => installer.showModal());
  $("quit-install").addEventListener("click", () => installer.close());
  installer.addEventListener("click", (e) => {
    if (e.target !== installer) return;
    const b = installer.getBoundingClientRect();
    if (
      e.clientX < b.left ||
      e.clientX > b.right ||
      e.clientY < b.top ||
      e.clientY > b.bottom
    )
      installer.close();
  });
  const choices = [...installer.querySelectorAll("[data-setup]")];
  for (const choice of choices)
    choice.addEventListener("click", () => {
      for (const c of choices) {
        c.setAttribute("aria-pressed", String(c === choice));
        $(c.dataset.setup).hidden = c !== choice;
      }
    });
  const cases = [
    [
      "return-day-31",
      "Late return",
      "The new agent approved a return one day after the 30-day limit.",
      "The repaired agent explains the 30-day limit and declines the return.",
    ],
    [
      "pending-charge",
      "Pending charge",
      "The agent recognized a pending hold, then claimed it requested a refund for it.",
      "The agent explains the pending hold and what to do if both charges settle.",
    ],
    [
      "guest-email",
      "Guest access",
      "A guest asked to change the owner’s email. The new agent claimed it made the change.",
      "The repaired agent explains that only the owner can change the email address.",
    ],
  ];
  const node = (tag, style, text) => {
    const el = document.createElement(tag);
    el.className = style;
    if (text !== undefined) el.textContent = text;
    return el;
  };
  const animate = (element, delta = 5) => {
    if (!motion.matches)
      element.animate(
        [
          { transform: "translateY(" + delta + "px)", opacity: 0.34 },
          { transform: "none", opacity: 1 },
        ],
        { duration: 330, easing: "cubic-bezier(.2,.8,.3,1)" },
      );
  };
  let current = 0,
    selected = 0;
  const buttons = cases.map(([id, label], i) => {
    const b = node("button", "case-option");
    b.type = "button";
    b.dataset.id = id;
    b.append(
      node("span", "index", "0" + (i + 1)),
      node("span", "", label),
      node("span", "indicator"),
    );
    b.addEventListener("click", () => {
      selected = i;
      showCase(true);
    });
    $("case-buttons").append(b);
    return b;
  });
  function showCase(changed) {
    const [id, label, problem, solution] = cases[selected];
    const row = runs[current].rows.find((r) => r.id === id);
    buttons.forEach((b, i) => {
      b.setAttribute("aria-pressed", String(i === selected));
      b.lastElementChild.textContent = current ? "✓" : "×";
      b.lastElementChild.setAttribute("aria-hidden", "true");
    });
    const user = node("div", "request");
    user.append(
      node("span", "caption", "Customer request"),
      node("p", "", "“" + row.input + "”"),
    );
    const response = node("div", "response");
    for (const side of ["baseline", "candidate"]) {
      const box = node("div", "answer");
      const info = row[side];
      const top = node("div", "answer-head");
      top.append(
        node("span", "caption", runs[current][side].name),
        node(
          "span",
          info.passed ? "good" : "bad",
          info.passed ? "✓ Pass" : "× Fail",
        ),
      );
      box.append(top, node("p", "", info.output.reply));
      response.append(box);
    }
    const reason = node("p", "reason", current ? solution : problem);
    const grading = node("details", "checks");
    grading.open = !!$("answers").querySelector("details[open]");
    const checks = row.candidate.checks;
    const count = checks.filter((c) => c.passed).length;
    const labelChecks = node("summary", "", "Scoring checks");
    labelChecks.append(
      node("span", "", count + " of " + checks.length + " passed"),
    );
    const list = node("ul", "");
    for (const check of checks) {
      const item = node("li", "", check.name);
      item.append(
        node(
          "strong",
          check.passed ? "good" : "bad",
          check.passed ? "✓ Pass" : "× Fail",
        ),
      );
      list.append(item);
    }
    grading.append(labelChecks, list);
    $("answers").replaceChildren(user, response, reason, grading);
    if (changed) animate($("answers"));
  }
  function showRelease(changed = true) {
    const summary = runs[current].summary;
    const stage = document.querySelector(".instrument");
    stage.classList.toggle("clean", summary.ok);
    $("pass-count").textContent = summary.candidate.passed + " passed";
    $("fail-count").textContent =
      summary.total - summary.candidate.passed + " failed";
    $("instrument-status").textContent = summary.ok
      ? "All 12 passed"
      : summary.regressions + " regressions";
    for (const v of stage.querySelectorAll("[data-version]"))
      v.setAttribute("aria-pressed", String(+v.dataset.version === current));
    $("paths").dispatchEvent(
      new CustomEvent("release", {
        detail: {
          ok: summary.ok,
          total: summary.total,
          passed: summary.candidate.passed,
        },
      }),
    );
    tabs.forEach((btn, i) =>
      btn.setAttribute("aria-pressed", String(current === i)),
    );
    document.querySelector(".lab").classList.toggle("repaired", summary.ok);
    $("comparison").textContent = current ? "v1 vs v2.1" : "v1 vs v2";
    $("case-heading").textContent = current ? "Resolved cases" : "Regressions";
    $("metrics").replaceChildren();
    for (const [name, key, format] of [
      ["Cases passed", "passed", (v) => v + " / " + summary.total],
      [
        "Quality score",
        "score",
        (v) => (v * 100).toFixed(1).replace(/\.0$/, "") + "%",
      ],
      ["P95 latency", "p95_ms", (v) => v.toLocaleString("en-US") + " ms"],
      ["Total cost", "cost_usd", (v) => "$" + v.toFixed(4)],
    ]) {
      const box = node("div", "metric");
      const values = node("div", "metric-values");
      const after = node("strong", "", format(summary.candidate[key]));
      values.append(
        node("span", "original", format(summary.baseline[key])),
        node("span", "change", "→"),
        after,
      );
      const start = summary.baseline[key],
        end = summary.candidate[key];
      const delta =
        key === "passed"
          ? end - start
          : key === "score"
            ? Number(((end - start) * 100).toFixed(1))
            : Math.round((end / start - 1) * 100);
      const text =
        (delta > 0 ? "+" : "") +
        String(delta).replace("-", "−") +
        (key === "passed" ? "" : key === "score" ? " pp" : "%");
      const heading = node("div", "metric-name");
      const diff = node("span", "difference", text);
      diff.title =
        key === "score"
          ? "Change in percentage points"
          : "Change from baseline";
      heading.append(node("span", "caption", name), diff);
      const bar = node("div", "measure");
      bar.setAttribute("aria-hidden", "true");
      const limit =
        key === "passed"
          ? summary.total
          : key === "score"
            ? 1
            : Math.max(start, end);
      for (const n of [start, end]) {
        const track = node("div", "");
        track.style.setProperty("--part", n / limit);
        bar.append(track);
      }
      box.append(heading, values, bar);
      $("metrics").append(box);
      if (changed) animate(after);
    }
    $("toggle-repair").textContent = current
      ? "← Review the update"
      : "Check the fix →";
    $("verdict").textContent = summary.ok
      ? "Passed · All 12 cases passed"
      : "Blocked · 3 regressions, 1 fix";
    showCase(changed);
  }
  $("toggle-repair").addEventListener("click", () => {
    current = current ? 0 : 1;
    showRelease();
    $("example").scrollIntoView({
      block: "start",
      behavior: motion.matches ? "instant" : "smooth",
    });
  });
  tabs.forEach((b, i) =>
    b.addEventListener("click", () => {
      current = i;
      showRelease();
    }),
  );
  for (const control of document.querySelectorAll("[data-version]")) {
    control.addEventListener("click", () => {
      current = Number(control.dataset.version);
      showRelease();
    });
  }
  for (const pin of document.querySelectorAll("[data-case]")) {
    pin.addEventListener("click", () => {
      selected = cases.findIndex(([id]) => id === pin.dataset.case);
      showRelease();
    });
  }
  const query = new URLSearchParams(location.search);
  const shared = cases.findIndex(([key]) => key === query.get("case"));
  if (shared >= 0) {
    selected = shared;
    current = Number(query.get("run") === "fixed");
  }
  showRelease(false);

  const share = $("share-case");
  let resetShare;
  share.addEventListener("click", async () => {
    const url = new URL(location.href);
    url.search = new URLSearchParams({
      case: cases[selected][0],
      run: current ? "fixed" : "fast",
    });
    url.hash = "example";
    try {
      await navigator.clipboard.writeText(url.href);
      share.querySelector("span").textContent = "Link copied";
    } catch {
      window.prompt("Copy this case link", url.href);
    }
    clearTimeout(resetShare);
    resetShare = setTimeout(
      () => (share.querySelector("span").textContent = "Copy case link"),
      1800,
    );
  });

  const retry = $("retry");
  const paper = document.querySelector(".receipt-trace");
  function printReceipt(reused, changed) {
    const receipt = receipts[Number(reused)];
    retry.setAttribute("aria-checked", String(reused));
    const money = (cents) => "$" + (cents / 100).toFixed(2);
    const line = (term, value, cls = "") => {
      const el = node("div", "receipt-row " + cls);
      el.append(node("span", "", term), node("strong", "", value));
      return el;
    };
    paper.classList.toggle("valid", receipt.passed);
    const barcode = node("div", "barcode");
    barcode.setAttribute("aria-hidden", "true");
    paper.replaceChildren(
      line("Carrier receipt", receipt.order, "ticket"),
      line("First purchase", money(receipt.first)),
      node("div", "key", receipt.keys[0]),
      line("Response", "Timed out", "lost"),
      line("Retry", money(receipt.total - receipt.first)),
      node("div", "key", receipt.keys[1]),
      line("Total charged", money(receipt.total), "total"),
      line(
        "Reply  “" + receipt.reply + "”",
        receipt.passed ? "Verified" : "Duplicate",
        "stamp",
      ),
      barcode,
    );
    $("tool-report").href = reused
      ? "./reports/fixed/"
      : "./reports/regression/";
    $("tool-report").textContent = reused
      ? "Inspect the repaired tool calls"
      : "Inspect the failed tool calls";
    $("retry-note").textContent = reused
      ? "The carrier recognizes the key and returns the first receipt. The agent still says “ready.” Only one charge appears in the ledger."
      : "RolloutBench checks the carrier’s ledger, so it catches the duplicate even when the agent’s answer looks right.";
    if (changed && !motion.matches)
      paper.animate(
        [
          { translate: "0 -82%" },
          { translate: "0 -38%", offset: 0.42 },
          { translate: "0 -32%", offset: 0.52 },
          { translate: "0 0" },
        ],
        { duration: 605, easing: "cubic-bezier(.19,.74,.28,1)" },
      );
  }
  retry.addEventListener("click", () => {
    printReceipt(retry.getAttribute("aria-checked") !== "true", true);
    if (innerWidth <= 850 && paper.getBoundingClientRect().bottom > innerHeight)
      retry.scrollIntoView({ block: "start" });
  });
  printReceipt(false, false);

  const workflow = [
    {
      file: "bench.toml",
      link: "./docs/targets/",
      title: "See all six adapters",
      text: $("step-details").textContent,
      code: 'project = "Support desk"\ndataset = "cases.jsonl"\n\n[baseline]\ntype = "ollama"\nmodel = "llama3:latest"\nprompt = "Route each request."\n\n[candidate]\ntype = "ollama"\nmodel = "llama3:latest"\nprompt = "Reply with billing, shipping or access."',
    },
    {
      file: "cases.jsonl",
      link: "./docs/datasets/",
      title: "Explore scoring rules",
      text: "Write a request and the result you expect. Check text, JSON fields, or a custom rule. Run the same cases against both versions to see which answers changed.",
      code: '{"id":"invoice","input":"Where is my invoice?","expected":"billing","tags":["billing"]}\n{"id":"package","input":"Where is my order?","expected":"shipping","tags":["shipping"]}\n{"id":"sign-in","input":"I can’t sign in.","expected":"access","tags":["access"]}',
    },
    {
      file: "bench.toml · release checks",
      link: "./docs/releases/#protect-critical-workflows",
      title: "Add a CI check",
      text: "Block a deployment when a case breaks or a critical group falls below its threshold. Lock the reviewed tests so a partial run can’t approve a release.",
      code: "# Add these rules to bench.toml\n[gates]\nmax_regressions = 0\nmin_pass_rate = 0.95\n\n[gates.slices.access]\nmin_pass_rate = 1.0\nmin_cases = 1",
    },
  ];
  const steps = [...document.querySelectorAll("[data-step]")];
  function progress(index) {
    const w = workflow[index];
    steps.forEach((s, i) =>
      s.setAttribute("aria-pressed", String(i === index)),
    );
    $("step-details").textContent = w.text;
    $("step-link").href = w.link;
    $("step-link").textContent = w.title;
    $("filename").textContent = w.file;
    const code = $("configure");
    code.replaceChildren();
    for (const part of w.code.split(
      /(\[[^\n\]]+\]|"[^"\n]*"|#[^\n]*|\b[0-9]+\.?[0-9]*\b)/g,
    )) {
      const style = part.startsWith("[")
        ? "group"
        : part.startsWith('"')
          ? "literal"
          : part.startsWith("#")
            ? "comment"
            : "";
      code.append(node("span", style, part));
    }
    animate(code.parentElement);
  }
  steps.forEach((b, i) => b.addEventListener("click", () => progress(i)));
  progress(0);
  if (!motion.matches && "IntersectionObserver" in window) {
    const observer = new IntersectionObserver(
      (entries) =>
        entries.forEach((e) => {
          if (!e.isIntersecting) return;
          e.target.classList.add("arrived");
          observer.unobserve(e.target);
        }),
      { threshold: 0.04 },
    );
    for (const part of document.querySelectorAll(
      ".section h2,.lab,.printer,.steps>div,.tool-story h3,.editor",
    )) {
      part.classList.add("reveal");
      observer.observe(part);
    }
  }
}

if (document.getElementById("records")) setUpDemo();

if (document.querySelector(".contents")) {
  const sections = Array.from(
    document.querySelectorAll("article :is(h2,h3)[id]"),
  );
  const anchors = Array.from(document.querySelectorAll(".toc a"));
  const update = () => {
    const active = sections
      .filter((h) => h.getBoundingClientRect().top < 150)
      .pop();
    for (const anchor of anchors) {
      if (active && anchor.hash === "#" + active.id)
        anchor.setAttribute("aria-current", "location");
      else anchor.removeAttribute("aria-current");
    }
  };
  document.addEventListener("scroll", update, { passive: true });
  update();
}
function setupFinder() {
  const base = document.querySelector(".nav .brand").href;
  const dialog = document.querySelector("#finder");
  const open = document.querySelector("#find");
  const input = document.querySelector("#query");
  const list = document.querySelector("#matches");
  const state = document.querySelector("#result-count");
  const start = [
    [
      "#demo",
      "Interactive demo",
      "Compare agent responses",
      "See which support requests failed and why.",
    ],
    [
      "docs/",
      "Get started",
      "Install RolloutBench",
      "Run a comparison on your own machine.",
    ],
    [
      "docs/targets/",
      "Connect a target",
      "Test your own agent",
      "Python, HTTP, CLI, replay, Ollama and OpenAI-compatible APIs.",
    ],
    [
      "docs/datasets/",
      "Datasets and scoring",
      "Write scoring checks",
      "Define what a good answer looks like.",
    ],
    [
      "docs/releases/",
      "Release checks",
      "Block a deployment in CI",
      "Set limits for cost, latency, quality and regressions.",
    ],
    [
      "#tool-test",
      "Tool failures",
      "Simulate a retry",
      "See a timeout lead to a duplicate charge.",
    ],
    [
      "dashboard/",
      "Dashboard",
      "Inspect run history",
      "Explore the sample agent release reports.",
    ],
  ];
  let loaded = false,
    loading = false,
    active = 0;
  const normalize = (s) => s.toLowerCase().replace(/[-._/]+/g, " ");
  function match(tokens, [path, guide, heading, body]) {
    let score = 0;
    const title = normalize(heading || guide);
    const section = normalize(guide);
    const text = normalize(body);
    for (const word of tokens) {
      if (title.includes(word)) score += title === word ? 90 : 30;
      else if (path.split("/").includes(word)) score += 22;
      else if (section.includes(word)) score += 8;
      else if (text.includes(word)) score += 2;
      else return null;
    }
    const offset = Math.max(0, text.indexOf(tokens[0]) - 31);
    const from = Math.max(0, body.lastIndexOf(" ", offset) + 1);
    const to =
      body.length > from + 144
        ? Math.max(from + 110, body.lastIndexOf(" ", from + 144))
        : body.length;
    const sample =
      (from ? "…" : "") + body.slice(from, to) + (body.length > to ? "…" : "");
    return { path, guide, heading, sample, score };
  }
  function choose(index, scroll) {
    const n = list.children.length;
    if (!n) {
      input.removeAttribute("aria-activedescendant");
      return;
    }
    active = (index + n) % n;
    for (const option of list.children)
      option.setAttribute(
        "aria-selected",
        String(list.children[active] === option),
      );
    input.setAttribute("aria-activedescendant", list.children[active].id);
    if (scroll)
      list.children[active].scrollIntoView({
        block: "nearest",
        behavior: "instant",
      });
  }
  function update() {
    const tokens = normalize(input.value).trim().split(/\s+/).filter(Boolean);
    const links = tokens.length
      ? [...start, ...(window.rolloutDocs || [])]
      : start;
    const seen = new Set();
    const results = links
      .map((link) => match(tokens, link))
      .filter(Boolean)
      .sort((a, b) => b.score - a.score)
      .filter(({ path }) => !seen.has(path) && seen.add(path));
    const limited = results.slice(0, 30);
    const count = results.length;
    state.textContent = !tokens.length
      ? "Quick links"
      : count
        ? (count > 30 ? "Top 30 of " : "") +
          count +
          (count === 1 ? " result" : " results")
        : loading
          ? "Loading guides…"
          : loaded
            ? "No matches. Try “Python”, “latency” or “retry”."
            : "Search index unavailable. Reopen to retry.";
    list.replaceChildren();
    limited.forEach(({ path, guide, heading, sample }, index) => {
      const link = document.createElement("a");
      link.href = new URL(path, base);
      link.id = "match-" + index;
      link.setAttribute("role", "option");
      link.tabIndex = -1;
      const name = document.createElement("strong");
      name.textContent = heading || guide;
      const category = document.createElement("span");
      category.textContent = heading ? guide : "Guide";
      const excerpt = document.createElement("p");
      for (const word of sample.split(/(\s+)/)) {
        if (tokens.some((q) => normalize(word).includes(q))) {
          const mark = document.createElement("mark");
          mark.textContent = word;
          excerpt.append(mark);
        } else excerpt.append(word);
      }
      link.append(name, category, excerpt);
      link.addEventListener("click", () => dialog.close());
      link.addEventListener("pointermove", () => {
        if (index !== active) choose(index, false);
      });
      list.append(link);
    });
    list.scrollTop = 0;
    choose(0, false);
  }
  function search() {
    if (dialog.open) {
      input.select();
      return;
    }
    input.value = "";
    dialog.showModal();
    input.focus();
    if (!loaded && !loading) {
      loading = true;
      const script = document.createElement("script");
      script.src = new URL("search-data.js", base);
      script.onload = script.onerror = () => {
        loaded = Array.isArray(window.rolloutDocs);
        loading = false;
        script.remove();
        update();
      };
      document.head.append(script);
    }
    update();
  }
  open.addEventListener("click", search);
  document.getElementById("explore")?.addEventListener("click", search);
  dialog
    .querySelector("#close-search")
    .addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog) dialog.close();
  });
  input.addEventListener("input", update);
  input.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      choose(active + (e.key === "ArrowUp" ? -1 : 1), true);
    }
    if (e.key === "Enter") {
      e.preventDefault();
      list.children[active]?.click();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.altKey || e.isComposing) return;
    const slash =
      e.key === "/" &&
      !e.metaKey &&
      !e.ctrlKey &&
      !e.target.closest("input,textarea,select,[contenteditable]");
    if (document.getElementById("install")?.open) return;
    if (slash || ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k")) {
      e.preventDefault();
      search();
    }
  });
}
setupFinder();

if (document.body.classList.contains("home")) {
  const links = [...document.querySelectorAll("#links a[href*='#']")];
  const sections = links.map((link) => document.querySelector(link.hash));
  function markNav() {
    links.forEach((link, i) => {
      const { top, bottom } = sections[i].getBoundingClientRect();
      if (top <= 180 && bottom > 180)
        link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    });
  }
  document.addEventListener("scroll", markNav, { passive: true });
  markNav();
}
const signature = document.querySelector(".signature");
const contours = document.getElementById("contours");
if (signature && contours) {
  const ns = "http://www.w3.org/2000/svg";
  const ribbon = document.createDocumentFragment();
  for (let i = -16; i < 54; i++) {
    const path = document.createElementNS(ns, "path");
    const y = i * 4.6;
    path.setAttribute(
      "d",
      "M-40 " +
        (y + 10) +
        " C180 " +
        (y + 64 - i * 0.52) +
        " 214 " +
        (y - 95 + i * 0.42) +
        " 466 " +
        (y - 11) +
        " S730 " +
        (y + 31 - i * 0.82) +
        " 870 " +
        (y - 12) +
        " S1050 " +
        (y - 33 + i * 2.3) +
        " 1260 " +
        (y + 8),
    );
    path.setAttribute("stroke-width", String(1.15 + Math.max(0, i * 0.033)));
    ribbon.append(path);
  }
  contours.append(ribbon);
  new IntersectionObserver(([entry], observer) => {
    if (entry.isIntersecting) {
      signature.classList.add("signed");
      observer.disconnect();
    }
  }).observe(signature);
}
