// Exercise the built site at its project subpath. Use --live to check the deployment.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { createHash } = require("node:crypto");
const path = require("node:path");
const { chromium } = require("playwright-core");

const origin = "https://poshithnandyala.github.io/RolloutBench/";
const live = process.argv.includes("--live");
const dist = path.resolve(__dirname, "../site/dist");

// Only files in the build output are visible to the local test browser.
function assets(dir) {
  const files = new Map();
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      for (const [url, name] of assets(file)) files.set(url, name);
    } else if (entry.isFile()) {
      const relative = path.relative(dist, file).split(path.sep).join("/");
      files.set(origin + relative.replace(/index\.html$/, ""), file);
    }
  }
  return files;
}

async function check() {
  const errors = [];
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage({
      reducedMotion: "reduce",
      viewport: { width: 1440, height: 980 },
    });
    page.setDefaultTimeout(live ? 20000 : 5000);
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("response", (response) => {
      if (response.status() >= 400) errors.push(response.url());
    });
    if (!live) {
      const files = assets(dist);
      await page.route("**/*", (route) => {
        const file = files.get(route.request().url().split("?")[0]);
        if (!file)
          return route.fulfill({ status: 404, body: "Unknown resource" });
        return route.fulfill({ path: file });
      });
    }
    await page.addInitScript(() => {
      // Capture the exact command without touching anyone's clipboard.
      Object.defineProperty(navigator, "clipboard", {
        value: {
          async writeText(value) {
            window.copied = value;
          },
        },
      });
    });
    const open = async (url = "") => {
      const response = await page.goto(origin + url);
      assert.equal(response.status(), 200, origin + url);
      await page.evaluate(() => document.fonts.ready);
    };
    const fits = async (width) => {
      await page.setViewportSize({ width, height: 900 });
      const excess = await page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth,
      );
      assert.ok(
        excess <= 0,
        `${page.url()} extends ${excess}px past ${width}px`,
      );
    };
    const find = (selector) => page.locator(selector);
    await open();
    const motion = find("#motion");
    assert.equal(await motion.getAttribute("aria-label"), "Play animation");
    await motion.press("Space");
    assert.equal(await motion.getAttribute("aria-label"), "Pause animation");
    await motion.click();
    assert.ok(await find(".hero.paused").count());
    const canvasData = () =>
      find("#paths").evaluate((c) => c.toDataURL().slice(-1800));
    const first = await canvasData();
    await find('[data-version="1"]').click();
    assert.equal(await find("#pass-count").innerText(), "12 passed");
    assert.equal(await find("#instrument-status").innerText(), "All 12 passed");
    assert.match(await find("#verdict").innerText(), /Passed/);
    assert.notEqual(await canvasData(), first);
    await find("#toggle-repair").click();
    assert.match(await find("#verdict").innerText(), /Blocked/);
    assert.equal(await find("#fail-count").innerText(), "3 failed");
    await find("#open-install").click();
    await find("#portable .copy").click();
    assert.equal(
      await page.evaluate(() => window.copied),
      "python rolloutbench.pyz start",
    );
    await find('[data-setup="pip"]').click();
    await find("#pip .copy").click();
    assert.match(
      await page.evaluate(() => window.copied),
      /\.zip\nrolloutbench start$/,
    );
    await find('[data-setup="installed"]').click();
    await find("#installed .copy").click();
    assert.equal(
      await page.evaluate(() => window.copied),
      "rolloutbench start",
    );
    await page.keyboard.press("Escape");
    assert.ok(await find("#install").isHidden());
    await find(".actions a[href='#demo']").click();
    assert.equal(page.url(), origin + "#demo");
    const cases = ["return-day-31", "pending-charge", "guest-email"];
    for (const [index, id] of cases.entries()) {
      const pin = find('[data-case="' + id + '"]');
      if (index === 1) await fits(390);
      if (index === 2) await fits(1024);
      await find('[data-version="0"]').click();
      await pin.click();
      assert.equal(page.url(), origin + "#example");
      assert.equal(
        await find('.case-option[aria-pressed="true"]').getAttribute("data-id"),
        id,
      );
      const original = await find("#answers .request").innerText();
      const failure = await find("#answers .answer")
        .last()
        .locator("p")
        .innerText();
      for (const repaired of [false, true]) {
        if (repaired) await find('[data-run="1"]').press("Space");
        assert.equal(
          await find('[data-run="1"]').getAttribute("aria-pressed"),
          String(repaired),
        );
        assert.equal(
          await find(".metric strong").first().innerText(),
          repaired ? "12 / 12" : "9 / 12",
        );
        assert.match(
          await find("#verdict").innerText(),
          repaired ? /Passed/ : /Blocked/,
        );
        assert.equal(await find("#answers .answer").count(), 2);
        assert.equal(await find("#answers .request").innerText(), original);
        assert.equal(
          await find("#answers .answer .bad").count(),
          repaired ? 0 : 1,
        );
        if (repaired)
          assert.notEqual(
            await find("#answers .answer").last().locator("p").innerText(),
            failure,
          );
      }
    }
    await find(".checks summary").click();
    assert.ok(await find(".checks li").first().isVisible());
    assert.equal(await find(".checks li .bad").count(), 0);
    await find('[data-run="0"]').click();
    assert.ok((await find(".checks li .bad").count()) > 0);
    await find("#share-case").click();
    const shared = await page.evaluate(() => window.copied);
    assert.equal(shared, origin + "?case=guest-email&run=fast#example");
    await find(".case-option").first().click();
    assert.match(await find("#answers .request").innerText(), /headphones/);
    await open(shared.slice(origin.length));
    assert.equal(
      await find('.case-option[aria-pressed="true"]').getAttribute("data-id"),
      "guest-email",
    );
    await find('[data-run="1"]').click();
    await find("#share-case").click();
    const fixedLink = await page.evaluate(() => window.copied);
    await open(fixedLink.slice(origin.length));
    assert.equal(
      await find('.case-option[aria-pressed="true"]').getAttribute("data-id"),
      "guest-email",
    );
    assert.match(await find("#verdict").innerText(), /Passed/);
    for (const [index, fragment] of [
      "[candidate]",
      "sign-in",
      "[gates.slices.access]",
    ].entries()) {
      await find('[data-step="' + index + '"]').click();
      await find(".editor .copy").click();
      assert.ok((await page.evaluate(() => window.copied)).includes(fragment));
    }
    for (const reuse of [false, true, false]) {
      if ((await find("#retry").getAttribute("aria-checked")) !== String(reuse))
        await find("#retry").press("Space");
      const keys = await find(".receipt-trace .key").allTextContents();
      assert.equal(keys[0] === keys[1], reuse);
      assert.equal(
        await find(".receipt-trace .total strong").innerText(),
        reuse ? "$7.50" : "$15.00",
      );
      assert.match(await find(".stamp").innerText(), /ready/);
      assert.equal(
        await find("#tool-report").getAttribute("href"),
        reuse ? "./reports/fixed/" : "./reports/regression/",
      );
    }
    await find('[data-grade="0"]').click();
    assert.match(
      await find("#judge-reason").innerText(),
      /guarantees delivery/,
    );
    assert.equal(await find("#judgements .rejected").count(), 1);
    await find('[data-grade="1"]').click();
    assert.equal(await find("#judgements .accepted").count(), 2);
    const starters = await find("#records").evaluate(
      (el) => JSON.parse(el.textContent).starters,
    );
    const fileLinks = [];
    await find('[data-stack="langgraph"]').click();
    assert.equal(await find("#starter").inputValue(), "langgraph");
    for (const choice of Object.keys(starters)) {
      await find("#starter").selectOption(choice);
      await find("#quickstart .copy").nth(1).click();
      assert.equal(
        await page.evaluate(() => window.copied),
        "rolloutbench create evaluation -t " +
          (choice === "judge-api" ? "judge --judge-provider openai" : choice) +
          " --open",
      );
      assert.equal(
        await find("#sample-command").innerText(),
        "rolloutbench doctor evaluation",
      );
      await find('[data-view="files"]').click();
      const file = await find("#project-file").inputValue();
      assert.equal(
        await find("#file-contents").textContent(),
        starters[choice][file],
      );
      await find("#project-file").selectOption("bench.toml");
      assert.equal(
        await find("#file-contents").textContent(),
        starters[choice]["bench.toml"],
      );
      const url = await find("#get-starter").evaluate((el) => el.href);
      const relative = "starters/" + choice + ".zip";
      assert.equal(url, origin + relative);
      const data = live
        ? await (await page.request.get(url)).body()
        : fs.readFileSync(path.join(dist, relative));
      assert.equal(data.slice(0, 2).toString(), "PK");
      fileLinks.push(url);
      await find('[data-view="steps"]').click();
    }
    await find(".steps .copy").first().click();
    const cmd = await page.evaluate(() => window.copied);
    assert.match(
      cmd,
      /^python -m pip install https:\/\/github\.com\/poshithNandyala\/RolloutBench\/archive\/refs\/tags\/v[\d.]+\.zip$/,
    );
    await find("#faq summary").first().press("Enter");
    assert.equal(await find("details[open]").count(), 1);
    await fits(390);
    await find(".menu").click();
    assert.ok(await find("#links").isVisible());
    await page.keyboard.press("Escape");
    assert.ok(await find("#links").isHidden());
    await find(".menu").click();
    await find("#links a[href='./docs/']").click();
    await find(".doc-select").click();
    await find('#doc-links a[href="./targets/"]').click();
    await find("article h1").waitFor();
    assert.equal(page.url(), origin + "docs/targets/");

    await page.keyboard.press("/");
    await page.waitForFunction(() => Array.isArray(window.rolloutDocs));
    const links = new Set(
      await page.evaluate(
        (root) => window.rolloutDocs.map(([path]) => new URL(path, root).href),
        origin,
      ),
    );
    await find("#query").fill("ollama");
    assert.equal(
      await find("#match-0").getAttribute("href"),
      origin + "docs/ollama/",
    );
    await page.keyboard.press("ArrowDown");
    assert.equal(
      await find("#query").getAttribute("aria-activedescendant"),
      "match-1",
    );
    await page.keyboard.press("ArrowUp");
    await page.keyboard.press("Enter");
    await page.waitForURL(origin + "docs/ollama/");
    await find("#find").click();
    await find("#query").fill("noresultsfoundxyz");
    assert.equal(await find("#matches a").count(), 0);
    await page.keyboard.press("Escape");
    assert.ok(await find("#finder").isHidden());
    const ids = new Map();
    for (const url of fileLinks) ids.set(url, []);
    for (const url of [
      "",
      "docs/",
      "docs/onboarding/",
      "docs/judges/",
      "docs/traces/",
      "docs/distributed/",
      "docs/load/",
      "docs/workspace/",
      "docs/canary/",
      "docs/releases/",
      "docs/targets/",
      "docs/datasets/",
      "docs/examples/",
      "docs/guide/",
      "docs/ollama/",
      "docs/sqlite/",
      "docs/method/",
    ]) {
      await open(url);
      assert.equal(
        await find('link[rel="canonical"]').getAttribute("href"),
        origin + url,
      );
      assert.equal(await find("h1").count(), 1);
      for (const width of [320, 390, 768, 1024, 1440]) await fits(width);
      for (const href of await find("a").evaluateAll((as) =>
        as.map((a) => a.href),
      )) {
        if (href.startsWith(new URL(origin).origin)) links.add(href);
      }
      ids.set(
        page.url(),
        await find("[id]").evaluateAll((ns) => ns.map((n) => n.id)),
      );
    }
    for (const [report, count] of [
      ["regression", 15],
      ["fixed", 15],
      ["sqlite", 3],
    ]) {
      await open("reports/" + report + "/");
      ids.set(page.url(), []);
      await page.getByRole("heading", { name: "Agent comparison" }).waitFor();
      assert.equal(await find(".row").count(), count);
      if (report === "regression") {
        assert.match(await find(".diffs").innerText(), /1500/);
        await page.getByRole("button", { name: "Issues", exact: true }).click();
        assert.equal(await find(".row").count(), 3);
      }
      await fits(390);
    }
    await open("dashboard/judge/");
    ids.set(page.url(), []);
    assert.equal(await find(".trial").count(), 2);
    assert.match(await find("body").innerText(), /llama3:latest/);
    await fits(390);
    await open("dashboard/");
    ids.set(page.url(), []);
    assert.equal(await find(".trial").count(), 12);
    assert.equal(await find(".verdict").innerText(), "Blocked");
    await page.getByText("Run history", { exact: true }).first().click();
    await find(".runrow").filter({ hasText: "Desk v2.1" }).click();
    assert.equal(await find(".verdict").innerText(), "Passed");
    await fits(390);
    const pins = require("../site/downloads.json");
    for (const [tag, assets] of Object.entries(pins)) {
      for (const [name, sha] of Object.entries(assets)) {
        const relative = "downloads/" + tag + "/" + name;
        const url = origin + relative;
        const file = path.join(dist, relative);
        if (live || fs.existsSync(file)) {
          const data = live
            ? await (await page.request.get(url)).body()
            : fs.readFileSync(file);
          assert.equal(
            createHash("sha256").update(data).digest("hex"),
            sha,
            relative,
          );
        }
        ids.set(url, []);
      }
    }
    for (const link of links) {
      const [url, id] = link.split("#");
      assert.ok(ids.has(url), `Unknown page ${url}`);
      if (id)
        assert.ok(
          ids.get(url).includes(decodeURIComponent(id)),
          `Missing target ${link}`,
        );
    }
    await open("share.png");
    assert.deepEqual(
      await find("img").evaluate((i) => [i.naturalWidth, i.naturalHeight]),
      [1200, 630],
    );
    assert.deepEqual(errors, []);
    console.log(
      `Passed ${live ? "live" : "local"} site checks: release visualization, installer, ${fileLinks.length} starter variants, 6 demo states, shared cases, both retries, search, dashboard history, 3 workflow examples, 5 viewport widths, ${links.size} internal links, 3 reports and share image.`,
    );
  } finally {
    await browser.close();
  }
}
check().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
