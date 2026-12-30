# Review releases with your team

Publish a small release summary to a private, self-hosted review page. Keep the full report in your existing CI artifact store. A reviewer can hold a release even when automated checks pass. A human approval can never clear failed checks.

## Configure a private workspace

Use one project and one SQLite database per configuration. Set `project` to the exact name in the evaluation project. Save this example as `team.toml` in a private, writable directory. The member names appear in the review log.

```toml
project = "Support desk"
database = "reviews.sqlite3"
approvals = 1

[members.ci]
role = "publisher"
key_env = "REVIEW_CI"

[members.mira]
role = "reviewer"
key_env = "REVIEW_MIRA"

[members.sam]
role = "viewer"
key_env = "REVIEW_SAM"
```

Give each member a different random token. Use a secret manager to provide the server with the named environment variables, and give each client only its own token. Each token needs 32 to 256 printable ASCII characters without spaces. For a temporary local test, run this command **separately for each identity** in a private terminal.

```sh
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Set the named variables in the server environment. For local development start the loopback server and open `http://127.0.0.1:8787/`.

```sh
rolloutbench workspace serve team.toml
```

## Publish and approve

In a second terminal, set `ROLLOUTBENCH_TOKEN` to the publisher token. Create a passing synthetic report. The last command prints the report location.

```sh
rolloutbench new review-demo
rolloutbench run review-demo/fixed.toml --out evidence --no-html
```

Replace `RUN_ID` with the printed identifier. Run the first two commands, review, then run the gate again.

```sh
rolloutbench workspace publish evidence/RUN_ID/results.json
rolloutbench workspace gate evidence/RUN_ID/results.json
rolloutbench workspace audit RUN_ID
```

1. Publishing sends an allowlist of counts, project and release identifiers, target type, candidate revision, the automated verdict and a SHA-256 digest of the canonical report. The agent inputs, outputs and grader explanations stay with the CI artifact.
2. Sign in to the page with the reviewer token. Check the candidate revision and the report digest against the trusted CI output. Open the actual report in CI before approving. Select **Approve** or **Hold**. A viewer can inspect the latest 40 releases. The audit command shows up to 100 recent decisions on one run.
3. The gate returns 0 only for a matching report, passing automated checks, enough distinct approvals and no outstanding hold. A pending or blocked review returns 1. An invalid report, authorization error, unreachable service or changed evidence returns 2. Require exit code 0 immediately before a [canary](canary.md).

A new decision replaces that person's previous vote. The event history is retained. Removing a reviewer from the configuration and restarting the server removes their vote from the total. Keep member IDs stable and never reassign an existing ID. Publish only original, unfiltered release reports. A repeated publish of the same evidence is safe.

## Deploy on a private network

Use a maintained WSGI server behind an authenticated HTTPS reverse proxy. Set `ROLLOUTBENCH_WORKSPACE` to the absolute path of the private configuration. For example, install [Waitress](https://docs.pylonsproject.org/projects/waitress/en/stable/runner.html) in the same environment and run it on loopback.

```sh
python -m pip install waitress
waitress-serve --listen=127.0.0.1:8787 --call rolloutbench.workspace:application
```

Serve at the origin root. Supply `--url https://reviews.example.org` on the publish, gate and audit commands. Use `--token-env NAME` to read a different environment variable. The review page holds the token in tab memory and sends it in an authorization header. Disable proxy caching, avoid logging headers or bodies and enforce request limits at the proxy.

Protect the database and backups, rotate credentials, and isolate publisher secrets from untrusted project code. The server trusts a publisher to provide accurate summaries. A digest binds decisions to the submitted report and cannot authenticate the producer. Keep policy locks and artifact permissions under separate review. This single-host service uses static member roles and SQLite. Bring your own identity proxy, backups, availability plan and external audit retention for larger teams.
