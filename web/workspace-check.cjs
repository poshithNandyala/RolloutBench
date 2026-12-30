// Test only synthetic reports and disposable, loopback-only access tokens.
const { chromium } = require("playwright-core");
const { spawn } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const { createInterface } = require("node:readline");
const { once } = require("node:events");
const assert = require("node:assert/strict");
const server = String.raw`
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from wsgiref.simple_server import make_server
from rolloutbench import evaluate
from rolloutbench.workspace import Workspace, _summary
import os, sys
with TemporaryDirectory() as folder:
    root=Path(folder)
    cfg=root/"team.toml"
    cfg.write_text('''project="Support desk"
[members.ci]
role="publisher"
key_env="TEST_PUBLISHER"
[members.mira]
role="reviewer"
key_env="TEST_REVIEWER"
''')
    app=Workspace(cfg)
    report=evaluate("rolloutbench/assets/starter/fixed.toml").write(root,html=False)
    app.perform("Bearer "+os.environ["TEST_PUBLISHER"],dict(op="publish",summary=_summary(report)))
    with make_server("127.0.0.1",0,app) as httpd:
        Thread(target=httpd.serve_forever,daemon=True).start()
        print(httpd.server_port,flush=True)
        sys.stdin.readline()
        httpd.shutdown()
`;

async function main() {
  const reviewer = randomBytes(32).toString("hex");
  const child = spawn(process.env.PYTHON || "python", ["-c", server], {
    env: {
      ...process.env,
      TEST_PUBLISHER: randomBytes(32).toString("hex"),
      TEST_REVIEWER: reviewer,
    },
    windowsHide: true,
    stdio: ["pipe", "pipe", "inherit"],
  });
  const lines = createInterface({ input: child.stdout });
  try {
    const [port] = await Promise.race([
      once(lines, "line"),
      once(child, "exit").then(() => {
        throw Error("Workspace exited before startup");
      }),
    ]);
    const browser = await chromium.launch({
      channel: "chrome",
      headless: true,
    });
    try {
      const page = await browser.newPage();
      const errors = [];
      page.on("pageerror", (e) => errors.push(e.message));
      page.setDefaultTimeout(6000);
      await page.goto("http://127.0.0.1:" + Number(port) + "/");
      await page.locator("#token").fill(reviewer);
      await page.getByRole("button", { name: "Sign in" }).click();
      await page.getByText("Needs review", { exact: true }).waitFor();
      await page.getByRole("button", { name: "Approve", exact: true }).click();
      await page.getByText("Approved", { exact: true }).waitFor();
      await page.setViewportSize({ width: 360, height: 760 });
      await page.getByRole("button", { name: "Hold", exact: true }).click();
      await page.getByText("On hold", { exact: true }).waitFor();
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
        true,
      );
      assert.equal(
        await page.evaluate(() => localStorage.length + sessionStorage.length),
        0,
      );
      assert.equal((await page.content()).includes(reviewer), false);
      await page.getByRole("button", { name: "Sign out" }).click();
      await page.locator("#token:visible").waitFor();
      assert.equal(await page.locator("#token").inputValue(), "");
      assert.deepEqual(errors, []);
      console.log(
        "Workspace verified on loopback. Approval, hold, sign-out and mobile layout passed.",
      );
    } finally {
      await browser.close();
    }
  } finally {
    lines.close();
    child.stdin.end();
  }
}
main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
