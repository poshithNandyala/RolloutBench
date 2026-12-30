# Contributing to RolloutBench

The easiest way to help is to turn an agent regression into a tiny, reproducible case.
Describe what the agent should have changed, what actually changed, and how to
tell the difference from the tool's state. Use invented data throughout.

## Set up a checkout

Use Python 3.11 or newer. From the repository root, run
`python -m venv .venv`. Activate the environment with
`source .venv/bin/activate` on macOS or Linux, or
`.\.venv\Scripts\Activate.ps1` in PowerShell.

```sh
python -m pip install -e ".[dev]"
python -m pytest -q
rolloutbench new .runs/sample
rolloutbench run .runs/sample/fixed.toml
rolloutbench demo --fixed --out .runs/fixed
```

Open `.runs/fixed/report.html` in a browser. To see the original failure, run
`rolloutbench demo --only "single-parcel::buy_label#1::after"`.
This command intentionally exits with status 1. The agent confirms the order
but pays for two shipping labels.

## Work on a fix

- Start with a test that fails on the original behavior. Build a fresh local
  world for each run. Model external services with fakes and keep the tests
  independent of API keys, network access, model downloads and wall-clock delays.
- For a write, check the clean run and both timeout positions. Test the
  observable outcome, including duplicate side effects. Two correct strategies
  may call different tools to reach that outcome.
- Keep the change focused. If a flag, API or report field changes, update its
  example and explain any compatibility impact in the pull request.

For the release dashboard, edit `web/src/dashboard.ts` and
`rolloutbench/assets/dashboard.css`. For the tool trace viewer, edit
`web/src/report.ts` and `rolloutbench/assets/report.css`.
Use Node.js 24 to regenerate the bundled
script from the locked dependencies.

```sh
cd web
npm ci --ignore-scripts
npm run build
cd ..
```

Commit any updated `rolloutbench/assets/*.js` alongside the TypeScript
source. Re-run the example and check that the HTML works offline, on a narrow
screen and with the keyboard.

For the automated browser check, install Chrome, run both `rolloutbench demo`
(expected exit code 1) and `rolloutbench demo --fixed` from the checkout root,
then run `node web/verify.cjs`. Find the screenshots under `.runs/` for
visual review.

For the release dashboard, run the following from the checkout with Chrome installed.
The first command should exit with code 1. The second should pass. The browser
test verifies the two comparisons, history, imports, filters and mobile layout.

```sh
rolloutbench run .runs/sample/bench.toml --include-values --out .runs/browser
rolloutbench run .runs/sample/fixed.toml --include-values --out .runs/browser
node web/dashboard-check.cjs .runs/browser
```

## Preview the website

With Chrome and Node.js 24 installed, run these commands from the checkout.

```sh
python -m pip install -r site/requirements.txt
npm ci --ignore-scripts --prefix web
python site/build.py
node web/site-check.cjs
python -m http.server 8000 --bind 127.0.0.1 --directory site/dist
```

Open [the local site](http://127.0.0.1:8000/). Edit the templates in
`site/layouts/`, the assets in `site/static/` or the Markdown guides in
`site/` and `docs/`, then rebuild and refresh. The build runs the support desk,
shipping and SQLite examples in a fresh directory. Keep examples free of
private data because public reports include inputs, responses and tool arguments.

Search indexes the guides and their level-two and level-three headings at build
time. Press `/` on the site to check a guide or an anchor after a rename.

The homepage draws one path per support case using Canvas in `site/static/signal.js`. Check the release switch, motion control and reduced-motion preference. All starter files and ZIPs come from the same `project_files` function used by the CLI. Keep all examples synthetic and free of keys.

Geist, Geist Mono and Newsreader are distributed under the SIL Open Font
License. Copies of the licenses are in `site/static/fonts/`.

The offline site build skips binary downloads. To test a mirror locally run
`python site/mirror.py --from-dir PATH_TO_RELEASE_FILES` after building.
Pages downloads the public assets from GitHub Releases and verifies them
against the SHA-256 digests in `site/downloads.json`. Add a version to that
file only after checking the published wheel and portable app. For local verification with multiple versions, place each pair of assets in a subdirectory named for the corresponding tag.

The Pages workflow rebuilds and checks the site for relevant changes on
`main`. Run `node web/site-check.cjs --live` to check the deployed version.

## Before opening a pull request

```sh
python -m ruff check
python -m ruff format --check
python -m mypy rolloutbench
python -m pytest -q
```

Include the smallest reproduction and the tests you ran. Suite files execute
Python code, so review unfamiliar suites before running them. Keep private
prompts, traces, identifiers, credentials and real customer data out of issues
and pull requests. Even a report with values omitted can contain sensitive
case names, tool names or check labels.
