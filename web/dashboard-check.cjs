// Run after evaluating the two synthetic starter projects. No live credentials or network.
const { chromium } = require("playwright-core");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const fs = require("node:fs");
const assert = require("node:assert/strict");

async function test() {
  const root = path.resolve(process.argv[2] || ".runs/releases");
  const files = fs
    .readdirSync(root)
    .map((folder) => path.join(root, folder, "results.json"))
    .filter((file) => fs.existsSync(file));
  const example = (name) =>
    files.find(
      (file) =>
        JSON.parse(fs.readFileSync(file, "utf8")).candidate.name === name,
    );
  const broken = example("Desk v2 fast"),
    fixed = example("Desk v2.1");
  assert.ok(broken && fixed, "Run the starter and repair first");
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage({
      offline: true,
      viewport: { width: 1350, height: 1000 },
    });
    page.setDefaultTimeout(4500);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("request", (req) => {
      if (!/^(file|data):/.test(req.url())) errors.push(req.url());
    });
    const open = async (file) => {
      await page.goto(pathToFileURL(file).href);
      await page.evaluate(() => document.fonts.ready);
      await page.locator(".trial").first().waitFor();
    };
    const press = (name) =>
      page.getByRole("button", { name, exact: true }).click();
    const fits = async (width) => {
      await page.setViewportSize({ width, height: 900 });
      assert.ok(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
        "overflow at " + width,
      );
    };
    await open(path.join(path.dirname(broken), "report.html"));
    assert.equal(await page.locator(".verdict").innerText(), "Blocked");
    assert.equal(await page.locator(".trial").count(), 12);
    assert.equal(await page.locator(".badge").innerText(), "Regression");
    assert.equal(await page.locator(".figure").first().innerText(), "75%");
    assert.equal(await page.locator(".outputs pre").count(), 2);
    await press("Release checks");
    assert.equal(await page.locator(".gate .red").count(), 2);
    for (const width of [320, 390, 768, 1024, 1366]) await fits(width);
    await press("Release checks");
    await page.locator(".trial").first().press("ArrowDown");
    assert.equal(
      await page.locator(".case-name").innerText(),
      "pending-charge",
    );
    await page.getByLabel("Filter by outcome").selectOption("regression");
    assert.equal(await page.locator(".trial").count(), 3);
    await page.getByLabel("Filter by tag").selectOption("billing");
    assert.equal(await page.locator(".trial").count(), 1);
    await page.getByRole("searchbox").fill("no-such-case");
    await press("Reset filters");
    assert.equal(await page.locator(".trial").count(), 12);
    const input = page.locator('input[type="file"]');
    await input.setInputFiles({
      name: "broken.json",
      mimeType: "application/json",
      buffer: Buffer.from("{}"),
    });
    await page
      .getByRole("alert")
      .filter({ hasText: "Could not open" })
      .waitFor();
    await input.setInputFiles(fixed);
    await page.locator(".verdict.pass").waitFor();
    const select = page.getByLabel("Compare against");
    await select.selectOption({ index: 1 });
    assert.match(await page.locator(".overview").innerText(), /3 fixes/);
    await open(path.join(root, "dashboard.html"));
    await press("Run history");
    await page.keyboard.press("Escape");
    assert.ok(await page.getByRole("dialog").isHidden());
    await press("Run history");
    await page
      .locator(".runrow")
      .filter({ hasText: "Desk v2 fast" })
      .first()
      .click();
    await page.locator(".verdict.block").waitFor();
    assert.deepEqual(errors, []);
    console.log(
      "Offline dashboard verified in Chrome including keyboard, history, import, comparison and filters.",
    );
  } finally {
    await browser.close();
  }
}
test().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
