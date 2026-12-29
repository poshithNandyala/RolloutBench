// Smoke test the packaged HTML with an installed Chrome, isolated from the network.
const { chromium } = require("playwright-core");
const { pathToFileURL } = require("node:url");
const path = require("node:path");
const assert = require("node:assert/strict");

async function check() {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const root = path.resolve(__dirname, "..");
  const errors = [];
  try {
    const page = await browser.newPage({
      viewport: { width: 1360, height: 1030 },
      offline: true,
    });
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => {
      if (!request.url().startsWith("file:")) errors.push(request.url());
    });
    page.setDefaultTimeout(3500);
    const open = async (name) => {
      await page.goto(
        pathToFileURL(path.join(root, ".runs", name, "report.html")).href,
      );
      assert.deepEqual(errors, []);
      await page.getByRole("heading", { name: "Agent comparison" }).waitFor();
    };
    const press = (name) =>
      page.getByRole("button", { name, exact: true }).click();
    const fits = async () =>
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
        true,
      );
    await open("demo");
    await fits();
    assert.equal(await page.locator(".row").count(), 15);
    assert.match(await page.locator(".diffs").innerText(), /1500/);
    assert.match(await page.locator(".trace").innerText(), /step 2/);
    await page.screenshot({ path: path.join(root, ".runs", "desktop.png") });
    await press("Reading this report");
    await page.keyboard.press("Escape");
    await press("Issues");
    assert.equal(await page.locator(".row").count(), 3);
    await press("Next trial");
    await press("Trace");
    assert.match(await page.locator(".trace").innerText(), /retry/);
    await press("Data");
    assert.match(await page.locator(".snapshots").innerText(), /PX-42A/);
    await page.getByRole("searchbox").fill("nonsense");
    assert.equal(await page.locator(".row").count(), 0);
    await page.getByRole("searchbox").fill("single");
    assert.equal(await page.locator(".row").count(), 1);
    await press("Overview");
    await page.setViewportSize({ width: 390, height: 844 });
    await fits();
    await page.screenshot({
      path: path.join(root, ".runs", "mobile.png"),
      fullPage: true,
    });
    await page.setViewportSize({ width: 320, height: 700 });
    await fits();
    await press("Trace");
    await fits();
    await open("fixed");
    await press("Fixes");
    assert.equal(await page.locator(".row").count(), 3);
    assert.match(await page.locator(".detail").innerText(), /Resolved state/);
    await fits();
    assert.deepEqual(errors, []);
    console.log(
      "Report works offline. Filters, traces, comparison, narrow layout and keyboard checked.",
    );
  } finally {
    await browser.close();
  }
}
check().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
