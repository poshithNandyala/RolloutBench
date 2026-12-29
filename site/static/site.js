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
  const runs = JSON.parse($("records").textContent);
  const tabs = [...document.querySelectorAll("[data-run]")];
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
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
    $("answers").replaceChildren(user, response, reason);
    if (changed) animate($("answers"));
  }
  function showRelease(changed = true) {
    const summary = runs[current].summary;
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
      box.append(node("span", "caption", name), values);
      $("metrics").append(box);
      if (changed) animate(after);
    }
    $("verdict").textContent = summary.ok
      ? "Passed · All 12 cases passed"
      : "Blocked · 3 regressions, 1 fix";
    showCase(changed);
  }
  tabs.forEach((b, i) =>
    b.addEventListener("click", () => {
      current = i;
      showRelease();
    }),
  );
  for (const pin of document.querySelectorAll(".pin")) {
    pin.addEventListener("click", () => {
      current = 0;
      selected = cases.findIndex(([id]) => id === pin.dataset.case);
      showRelease();
    });
  }
  showRelease(false);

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
      ".section h2,.lab,.receipt-trace,.steps>div,.tool-story h3,.editor",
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
