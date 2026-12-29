# Support desk release check

Should a faster support agent ship? Compare its proposed actions and replies on
12 synthetic requests. This example replays local files. It needs no model,
credentials or network access.

From the folder containing this README, run the first command on its own.

```sh
rolloutbench run bench.toml --include-values --open
```

An exit code of 1 is intentional. Desk v1 passes 11 cases and Desk v2 fast
passes 9. Look for these changes in the report.

| Case | What changed |
| --- | --- |
| `return-day-30` | The new version correctly accepts a return on the last eligible day. |
| `return-day-31` | It also accepts a return one day too late. |
| `pending-charge` | The chosen action correctly identifies a hold, but the reply promises a refund. |
| `guest-email` | The reply falsely claims it changed the owner's email at a guest's request. |

Now check the repair against the same Desk v1 baseline.

```sh
rolloutbench run fixed.toml --include-values --open
```

Desk v2.1 passes all 12 cases. The two configured gates allow zero new failures
and require every candidate case to pass. Leave off `--open` on a headless machine.

## Adapt this example

1. Change an input and its named checks in `cases.jsonl`. Each line is a separate
   JSON object. The checks select fields such as `/action` and `/reply`.
2. Replace the matching output in each replay file. Keep the same unique ID in
   every file. The runner joins outputs by ID, so changing a request alone will
   still select the old answer.
3. Rerun both comparisons. An exact action and a phrase check are useful for
   these fixtures. For a real system, review the rubric against representative
   replies and verify critical effects in a disposable test environment.

The requests, outputs, token counts, prices and timings are invented. In these
fixtures, the rates per million input and output tokens are $5 and $15 for v1
and $2 and $8 for both later versions. No provider was benchmarked or billed.
Remove measurement fields if you do not have them. The example uses
`--include-values` so you can inspect its invented data. Omit that flag when
saving sensitive results and review labels before sharing.
