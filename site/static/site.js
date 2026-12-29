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
  const records = JSON.parse(document.getElementById("records").textContent);
  const selector = document.querySelectorAll("[data-phase]");
  const repair = document.getElementById("repair");
  const events = document.getElementById("events");
  const outcome = document.getElementById("outcome");
  const text = document.getElementById("explain");
  const link = document.getElementById("full-report");
  const printer = document.querySelector(".paper");
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const money = new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
  });
  const format = (cents) => money.format(cents / 100);
  let phase = "after",
    fixed = false;

  function replay() {
    printer.classList.remove("playing");
    if (motion.matches) return;
    void printer.offsetHeight;
    printer.classList.add("playing");
  }
  document.querySelector(".replay").addEventListener("click", replay);
  replay();

  function show() {
    selector.forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.phase === phase)),
    );
    repair.setAttribute("aria-checked", String(fixed));
    const record = records[fixed ? "fixed" : "broken"][phase];
    const first = record.events[0];
    const charge = document.getElementById("charge");
    charge.textContent = format(record.price);
    outcome.classList.toggle("fail", !record.passed);
    outcome.textContent = record.passed ? "Charged once" : "Duplicate charge";
    const rows = record.events.map((event, i) => {
      const timeout = event.result.startsWith("timeout");
      const row = document.createElement("div");
      row.className = "event" + (timeout ? " timeout" : "");
      const details = document.createElement("div");
      const name = document.createElement("code");
      const description = document.createElement("span");
      const amount = document.createElement("b");
      name.textContent = event.name;
      if (event.name === "send_notice") {
        description.textContent = "Customer notified";
        amount.textContent = "Sent";
      } else {
        if (timeout)
          description.textContent =
            event.result === "timeout_after"
              ? "Reply lost after payment"
              : "Timed out before payment";
        else if (!i) description.textContent = "Payment confirmed";
        else
          description.textContent =
            event.key === first.key
              ? "Retried with the same key"
              : "Retried with a new key";
        amount.textContent = (event.amount ? "+" : "") + format(event.amount);
      }
      details.append(name, description);
      row.append(details, amount);
      return row;
    });
    events.replaceChildren(...rows);
    document.querySelector(".console-bottom code").textContent = JSON.stringify(
      record.reply,
    );
    link.href = fixed ? "./reports/fixed/" : "./reports/regression/";
    const descriptions = {
      clean:
        "The first call succeeded. There was no retry, so both versions paid once.",
      before:
        "The first attempt never reached the carrier. The retry made the only payment, so either key works here.",
      after: fixed
        ? "The carrier recognized the original key and returned the first purchase. The retry added no charge."
        : "The carrier charged once, but the reply was lost. The retry used a new key, so the carrier charged again.",
    };
    text.textContent =
      descriptions[phase] + " The total is " + format(record.price) + ".";
    if (!motion.matches)
      events.animate(
        [
          { opacity: 0.45, transform: "translateY(4px)" },
          { opacity: 1, transform: "none" },
        ],
        { duration: 180 },
      );
  }
  selector.forEach((b) =>
    b.addEventListener("click", () => {
      phase = b.dataset.phase;
      show();
    }),
  );
  repair.addEventListener("click", () => {
    fixed = !fixed;
    show();
  });
  show();
}

if (document.querySelector("#records")) setUpDemo();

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
