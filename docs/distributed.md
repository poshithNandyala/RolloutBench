# Split a release evaluation across workers

Use `shard` to run part of a trusted project on one machine and `merge` to decide whether the complete release passes. Each worker runs both versions for its assigned trials. Your CI system schedules the workers and transports their files. No shared database or scheduler is required.

## Try it offline

These commands run the supplied replay data through two local workers. Use a fresh project directory and run ID. The example uses the repaired candidate.

```sh
rolloutbench new worker-example
rolloutbench lock worker-example/fixed.toml --out worker-example/fixed.lock.json
rolloutbench shard worker-example/fixed.toml --run-id demo-01 --total 2 --index 0 --lock worker-example/fixed.lock.json
rolloutbench shard worker-example/fixed.toml --run-id demo-01 --total 2 --index 1 --lock worker-example/fixed.lock.json
rolloutbench merge worker-example/fixed.toml --run-id demo-01 --total 2 --lock worker-example/fixed.lock.json --no-html
```

Only the merge produces a release report. Shard exit code 0 means evidence was saved or verified. The worker also records failed checks and target errors. The merge returns 0 for a pass, 1 for a policy block, and 2 for invalid or incomplete evidence. **Make merge the required CI check.**

## CI workflow

1. Give all jobs the same reviewed checkout, installed package version, [dataset](datasets.md), target configuration, repeat count and lock. Use a fresh run ID for each evaluation, such as a CI run number plus its attempt number. Pin external model versions where available.
2. Launch a matrix of zero-based worker indices. For four workers use `--total 4` and indices 0 through 3. Each worker owns every fourth trial pair in dataset order, starting at its index. The number of workers cannot exceed the number of cases multiplied by the repeat count.
3. Each job writes one file under `.runs/shards/RUN_ID`. Override that directory with `shard --out parts`. Upload each `part-*.json` file separately. Collect them in **one flat directory** without extra JSON files. Keep filenames unchanged.
4. Run `merge --parts parts` with the same project, run ID, total, lock and any repeat override. The default report root is `.runs/releases`. Use `merge --out reports` to change it. Omit `--no-html` to include an offline report.

The merger checks every assigned case and trial in order, verifies labels, weights and scores against the local rubric, then reconstructs tags and pair outcomes. It computes global percentiles, costs, consistency and tag gates from all trials together. It never averages worker percentiles. A small worker cannot independently approve a release. Filtered suites and saved baselines are unavailable in this workflow.

Use `--jobs` on each worker to limit local concurrent trial pairs. With four workers at two jobs each, up to eight pairs can be active. The merged `jobs` field is the sum of these configured worker limits. State must be independent across cases. File-backed replays and stateless targets work well. A stateful local agent can behave differently when separate processes each have their own state.

## Trust and retries

Workers and the merger prepare the same trusted project. Both need access to local adapters, grader files and any environment variables required for configuration. The merger makes no model or judge requests. Trusted Python modules still execute their import-time code during preparation.

Parts omit inputs, outputs, expected values and judge reasoning. IDs, check names, target names, policy labels and measurements remain visible. Use non-sensitive labels and restrict artifact access.

By default, a checksum detects accidental corruption. Anyone able to replace the artifact can recompute that checksum. For a shared secret integrity check, set a high-entropy key of at least 32 bytes in a protected environment variable on workers and the merger. Pass `--key-env ROLLOUTBENCH_PART_KEY` to **every** command that writes or merges parts. Mixing keyed and unkeyed parts or changing the key fails verification. A party holding the key can produce new evidence. Use trusted workers, protected CI policy and a separately reviewed lock. Never give secrets to untrusted project code.

Workers reserve an index before executing targets and publish the finished file atomically. Repeating the identical command with `--resume` verifies and reuses an existing complete artifact, including any failed trials. It refuses damaged or stale evidence. If a process is killed, a `.pending` reservation can remain. Confirm that the original worker has stopped before clearing its reservation. An interrupted partition may have issued requests before it stopped. Rerunning it can incur new charges or duplicate effects. Use disposable or idempotent staging tools. Choose a fresh run ID to deliberately repeat the entire evaluation.

## Python API

```python
from rolloutbench.distributed import merge_shards, run_shard

project = "worker-example/fixed.toml"
for index in range(2):
    run_shard(project, run_id="demo-02", index=index, total=2, out="parts")

report = merge_shards(project, run_id="demo-02", total=2, parts="parts")
report.assert_passed()
```
