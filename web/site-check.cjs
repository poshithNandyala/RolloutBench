// Exercise the built site at its project subpath. Use --live to check the deployment.
const assert = require("node:assert/strict");
const fs = require("node:fs");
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
        const file = files.get(route.request().url());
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
    await find(".actions a[href='#demo']").click();
    assert.equal(await find("#charge").innerText(), "$15.00");
    for (const fixed of [false, true]) {
      if (fixed) await find("#repair").press("Space");
      assert.equal(
        await find("#repair").getAttribute("aria-checked"),
        String(fixed),
      );
      for (const phase of ["clean", "before", "after"]) {
        await find(`[data-phase="${phase}"]`).click();
        const duplicate = phase === "after" && !fixed;
        assert.equal(
          await find("#charge").innerText(),
          duplicate ? "$15.00" : "$7.50",
        );
        assert.equal(
          await find("#outcome").innerText(),
          duplicate ? "Duplicate charge" : "Charged once",
        );
        assert.equal(
          await find("#events .event").count(),
          phase === "clean" ? 2 : 3,
        );
        assert.equal(await find(".console-bottom code").innerText(), '"ready"');
        assert.equal(
          await find("#full-report").getAttribute("href"),
          fixed ? "./reports/fixed/" : "./reports/regression/",
        );
      }
    }
    await find(".steps .copy").first().click();
    const cmd = await page.evaluate(() => window.copied);
    assert.match(
      cmd,
      /^python -m pip install https:\/\/github\.com\/poshithNandyala\/RolloutBench\/releases\/download\/v([\d.]+)\/rolloutbench-\1-py3-none-any\.whl$/,
    );
    await find("summary").first().press("Enter");
    assert.equal(await find("details[open]").count(), 1);
    await fits(390);
    await find(".menu").click();
    assert.ok(await find("#links").isVisible());
    await page.keyboard.press("Escape");
    assert.ok(await find("#links").isHidden());
    await find(".menu").click();
    await find("#links a[href='./docs/']").click();
    await find(".doc-select").click();
    await page
      .getByRole("link", { name: "Test your agent", exact: true })
      .click();
    await find("article h1").waitFor();
    assert.equal(page.url(), origin + "docs/guide/");

    const links = new Set();
    const ids = new Map();
    for (const url of [
      "",
      "docs/",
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
      `Passed ${live ? "live" : "local"} site checks: 6 demo states, 5 viewport widths, ${links.size} internal links, 3 reports and share image.`,
    );
  } finally {
    await browser.close();
  }
}
check().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
