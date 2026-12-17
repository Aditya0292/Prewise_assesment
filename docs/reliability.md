# Reliability and recovery

## Reproduction

Use a disposable PostgreSQL instance with the documented test database and role. The verification command creates isolated schemas, applies the full migration chain, runs all tests, validates the independent scenario checker against a missing-row mutation and clean output, generates the offline development report, and runs the bounded load and fault tests.

```text
uv run --locked python -m app.verify --out artifacts/phase09-verification
```

Choose a new output directory for subsequent runs. CI runs the same command against ephemeral PostgreSQL. The original assessment kit is excluded from the public repository. Where the private checker is absent, CI runs the public integration suite and frozen synthetic benchmark.

The isolated batch contains 40 distinct verified leads and 10 exact replays. One and five workers process the same inputs independently, using real database transactions and a durable simulated messenger. Intake latency measures the elapsed time of individual requests through normal normalization and intake persistence. Worker-step latency covers qualification/routing and at most one delivery. Queue age measures creation to final acknowledgement of successful jobs. Serial profiling includes execution on the calling thread. No external API is used.

## Recovery runbook

| Incident | Recovery |
|---|---|
| Pending due job | Confirm the current schema, worker mode and pause flag. Run `python -m app.converse run-one` and `python -m app.dispatch drain` as appropriate. |
| Worker exits after provider acceptance | Allow its lease to expire. Restart the worker. It reconciles by stable action key, and uncertain results go to review. |
| Definite transient rejection | Wait for the recorded retry deadline. The worker uses bounded backoff. An eligible terminal failure can be reopened using `python -m app.dispatch replay ACTION_UUID`. |
| Uncertain delivery | Inspect the redacted action and provider receipt. Verify the provider outcome before deciding on a manual recovery. |
| Failed migration | Stop workers, inspect the revision with `python -m alembic current`, and inspect the masked failure. Restore a known backup if needed and verify migrations against a disposable copy before reopening service. |
| Model outage | The bounded attempt journal preserves errors. NextGen Lead records provisional assessment and review. Keep dispatch restrictions in effect. |
| Trace sink outage | Repair permissions or the trace destination. Operational state is durable in PostgreSQL and continues without the trace sink. |
| Concurrent reviewer takeover | Refresh the lead version and queue; only the winning owner may update the lead. |

## Trust boundaries and configuration

The default mode is offline. Real model execution requires the explicit benchmark entry point, credentials, and a disposable test database. The regular dispatcher selects the simulator. Reviewer APIs require scoped bearer authentication and never expose the database credential to the browser. The prompt manifest and dependency lock are versioned. Trace payloads are allowlisted and private raw conversation data remains in scoped CRM records.

Local Compose database owners are privileged bootstrap roles intended for developer and test setup. For a deployed instance, use separate migration and runtime logins. Run [runtime-role.sql](../scripts/runtime-role.sql) as the migration owner in the intended database, provision a dedicated login using your secret manager and grant membership in the runtime role. The role grants CRM DML and read-only migration revision access, and denies schema creation and superuser privileges. Use the migration owner URL only for migration operations and configure the API and worker with the runtime login. This role configuration was verified by granting it to an ephemeral role within a rollback-only transaction on the isolated PostgreSQL test cluster. Hosted database deployment remains unverified.

A secret-pattern scan of tracked/staged files across source, tests, docs, examples and configuration templates showed zero matches. Keep private kit files, local credentials, provider receipts and generated traces outside public submission.

## Measured local batch

Both runs completed 50 requests, 40 distinct leads and events, 40 model calls, 40 decisions and 40 confirmed simulated sends. Both ended with zero pending jobs and zero orphaned decisions.

| Measurement | One worker | Five workers |
|---|---:|---:|
| Total elapsed | 2,818 ms | 2,281 ms |
| Intake p50 | 8.11 ms | 12.78 ms |
| Intake p95 | 9.41 ms | 202.87 ms |
| Worker-step p50 | 57.76 ms | 46.37 ms |
| Worker-step p95 | 61.83 ms | 104.05 ms |
| Maximum successful job age | 2,390 ms | 1,883 ms |

The Windows local run used Python 3.12 and native PostgreSQL 17.12 with deterministic extraction and simulated delivery. The serial run included cProfile overhead. Five workers reduced total elapsed time by about 19%, while the intake and worker-step tail latencies increased. The profile showed the LangGraph workflow and SQL execution dominating cumulative time. This single small batch does not justify a production throughput claim or a speculative optimization. No performance-related code change was made.

Raw results and serial profile are at `artifacts/phase09-verification/reliability/performance.json` and `profile.txt`. The fault matrix in the same directory records observed counts for the scenario-based failures and assertion-backed outcomes for the additional integration fault checks.
