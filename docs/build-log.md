# Build log

## 2026-12-17 · Phase 00 · PASS

Extracted and byte-verified all 21 files under `leadpilot-kit/`. The workspace began with the ZIP and its combined guide and has no Git metadata. The kit stayed separate from the new design files. Application scaffolding begins in phase 01.

| Changed paths | Evidence |
|---|---|
| `docs/architecture.md`, `docs/contracts.md` | Workflow and failure paths, trust and state ownership, HTTP and data contracts, booking and opt-out walkthroughs |
| `docs/acceptance.md`, `docs/decisions.md` | All 12 rubric IDs mapped to evidence, assumptions, mode dependencies and risk register |
| `contracts/policy.json`, `tests/test_p00_contracts.py` | Versioned weights, thresholds, routing priorities and limits checked alongside examples and traceability |
| `docs/build-log.md` | Phase receipt and handoff |

| Check | Observed result |
|---|---|
| `python -B -m unittest discover -s tests -p 'test_p00_*.py' -v` | 4 passed, 0 failed, 0 skipped (Python 3.12.7) |
| `python -B leadpilot-kit/checks/test_verify.py` | 4 passed, 0 failed, 0 skipped. These are checker self-tests on artificial observations. |
| Compare extracted files with ZIP using Python `zipfile` | All 21 paths and contents matched. No nested archives. |
| Manual workflow and policy walkthrough | Both intake channels, CRM, retries, failure and human handover present. For a Hot lead with a queued offer who opts out and requests a human before dispatch, the design records suppression, creates one internal task, and blocks the offer. Expected effects are zero outbound sends and zero bookings. |

The design uses a database outbox with a dispatch-time policy check. This lets committed work survive a process restart and blocks queued work after an opt-out. It adds a worker, leases and reconciliation for uncertain provider outcomes. A provider can still accept an in-flight effect after the final check, so the worker must record or reconcile that outcome and block further automation.

All examples are synthetic and all checks are local. Model performance, runtime booking and dispatch, and live providers remain untested. The receipt timestamp is unknown. Validate the scoring and retention assumptions and close the credential and authorization dependencies during the relevant phases.

**Interview question** — Why can a Hot lead have zero outbound sends?

The label measures commercial fit. Suppression controls automated outreach independently. The system respects the opt-out and retains the internal handover so a reviewer can handle the request within policy.

**Suggested commit** `docs: define LeadPilot design and acceptance contracts`

**Next phase** 01 Foundation (`../leadpilot-kit/phases/01-foundation.md`) establishes the runnable app, database schema and isolated test setup.

## 2026-12-17 · Phase 01 · PASS

Built the offline FastAPI service and initial PostgreSQL revision `0001_foundation`. The schema covers CRM records, consent, reviews, durable jobs, meetings, error records and feedback. Added typed ports, deterministic provider fakes, tests, CI configuration and a locked Python 3.12 environment.

| Changed paths | Evidence |
|---|---|
| `app/` | Offline settings, UTC clock, UUID defaults, typed provider ports and fakes, and HTTP readiness |
| `alembic.ini`, `migrations/` | Initial schema, status checks, foreign keys, explicit event/action uniqueness and job/identity indexes |
| `pyproject.toml`, `uv.lock`, `.env.example`, `.gitignore` | Reproducible environment and safe local defaults |
| `compose.yaml`, `.github/workflows/checks.yml`, `README.md` | Separate local databases, ephemeral CI PostgreSQL and quickstart |
| `tests/conftest.py`, `tests/test_p01_foundation.py`, `tests/test_p00_contracts.py` | Guarded transaction tests, network guard and rubric checks that also run without the private reference kit |

| Check | Observed result |
|---|---|
| `uv sync --locked` | Installed 32 packages into a fresh Python 3.12.7 virtual environment |
| `python -m pytest -q tests/test_p01_foundation.py` | 17 passed, 0 failed, 0 skipped |
| `python -m pytest -q -ra --strict-markers` | 21 passed and 12 rubric subtests passed, 0 failed, 0 skipped |
| `python -m ruff check .` and `python -m ruff format --check .` | Both passed |
| `python -m alembic upgrade head`, `python -m alembic current`, and HTTP GET `/health` | Native local Uvicorn returned 503 on the fresh database and 200 after migration. Alembic reported `0001_foundation (head)`. API and database processes stopped after the check. |
| `python -B leadpilot-kit/checks/test_verify.py` | 4 checker self-tests passed, 0 failed, 0 skipped |

The transaction suite used native PostgreSQL 17.12 in its own workspace-local instance, targeting the designated `leadpilot_test` database and role. Tests compare a repeated upgrade with a separately recreated schema and prove rollback and uniqueness with independent sessions. A loopback URL and verified database identity gate every temporary schema. This keeps tests close to the real transaction semantics at the cost of starting a PostgreSQL service.

Database transactions and HTTP requests were real local operations. Model, calendar and message delivery used synthetic fakes. Docker was unavailable on this host, so the Compose and GitHub Actions files received YAML checks and the quickstart was exercised with portable PostgreSQL. Container startup and the hosted CI job remain unverified. CRM intake, provider credentials and live modes remain future work.

**Interview question** — Where does event idempotency hold if two workers race?

PostgreSQL enforces uniqueness on source and provider event ID across sessions. Phase 02 can handle the losing insert as an identical replay or a payload conflict after checking the committed event. The database constraint protects the invariant through either path.

**Suggested commit** `feat: add offline service and PostgreSQL foundation`

**Next phase** 02 Ingestion (`../leadpilot-kit/phases/02-ingestion.md`) adds the two intake adapters, durable event processing, identity resolution and replay handling.

## 2026-12-17 · Phase 02 · PASS (offline)

Implemented the website form and Instagram-style DM routes. Added strict JSON validation, a streamed 16 KiB body limit, local simulator authentication, event receipts, cross-channel identity resolution and a replay CLI. Schema revision `0002_ingestion` adds verified identity links, identity holds and uniqueness checks for intake jobs and replay conflict audits.

| Changed paths | Evidence |
|---|---|
| `app/webhooks.py`, `app/intake.py`, `app/identity.py`, `app/jobs.py`, `app/main.py` | Request validation, durable intake, identity resolution and transactional job leases |
| `app/db.py`, `migrations/versions/0002_ingestion.py` | Verified link and hold schema, partial uniqueness, readiness at current revision |
| `app/replay.py`, `app/settings.py`, `.env.example`, `examples/`, `README.md`, `docs/contracts.md` | Local replay through the real HTTP routes and documented trust rules |
| `tests/test_p02_ingestion.py`, `tests/test_p01_foundation.py`, `tests/conftest.py` | Integration coverage for new intake behavior and continued verification of the original revision |

| Check | Observed result |
|---|---|
| `python -m pytest -qs tests/test_p02_ingestion.py` | 10 passed, 0 failed, 0 skipped. Counts below came from the database. |
| `python -m pytest -q -ra --strict-markers` | 31 passed and 12 rubric subtests passed, 0 failed, 0 skipped |
| `python -m ruff check .` and `python -m ruff format --check .` | Both passed |
| `python -m alembic upgrade 0001_foundation`, `python -m alembic upgrade head`, `python -m alembic current` | A disposable local database advanced to `0002_ingestion (head)`. Readiness returned HTTP 200. |
| `python -m app.replay --source <channel> --payload examples/<channel>.json --times 2` | Uvicorn returned HTTP 202 then 200 for each channel, with stable receipt IDs. Smoke counts matched the cross-channel test. |
| `python -B leadpilot-kit/checks/test_verify.py` | 4 checker self-tests passed. Full workflow smoke checks are due in Phase 06. |

| Local PostgreSQL 17.12 scenario | Leads | Inbound events | Customer messages | Intake jobs | Outbound jobs |
|---|---:|---:|---:|---:|---:|
| One website event replayed ten times concurrently and ten times serially | 1 | 1 | 1 | 1 | 0 |
| Website and Instagram events for one verified synthetic identity | 1 | 2 | 2 | 2 | 0 |
| One disputed event after creating two separate leads | 2 | 3 | 2 | 2 | 0 |

PostgreSQL arbitrates retries using the unique source/event key. A single transaction commits the event, associated history and intake job, so a failed write leaves the receipt unissued and safe to retry. Verified keys and scoped channel identities are protected with ordered transaction locks. This adds coordination for concurrent turns that share an identity. When verified keys disagree, intake keeps the disputed event restricted and holds affected leads out of intake processing until review. A replay with changed content leaves the original event intact and records one error.

PostgreSQL and the local HTTP smoke were real. Both channel envelopes, fixture registry contacts and provider tests were synthetic. Signed stale and unsigned real-shaped requests were rejected at the offline boundary. Live Meta signature and freshness verification remains pending until a real provider adapter is added. Outbound processing remains disabled. The native test services and Uvicorn were stopped after verification.

**Interview question** — Why does the replay key use the event ID rather than the lead ID or message text?

A lead may send the same text twice and can switch channels. The source and event ID identify the delivery, while trusted identity keys resolve the customer independently. This preserves legitimate turns and prevents retries from creating duplicate jobs.

**Suggested commit** `feat: add offline webhook intake and idempotent identity resolution`

**Next phase** 03 Security (`../leadpilot-kit/phases/03-security.md`) adds consent enforcement, privacy controls and action policy.

## 2026-12-17 · Phase 03 · PASS (offline)

Implemented deterministic safety checks at intake, persistent cross-channel opt-out and independent urgent review. Added authenticated reviewer queue, claim, lead detail, opt-out and redacted audit routes. The effect gate denies unknown actions and checks current lead state before atomically reserving quota. Schema revision `0003_security` adds ingress counters and durable effect reservations.

| Changed paths | Evidence |
|---|---|
| `app/safety.py`, `app/consent.py`, `app/identity.py`, `app/intake.py` | Multilingual safety checks and transactional suppression, work cancellation and review deduplication |
| `app/action_policy.py`, `app/reservations.py`, `app/intake_rate.py`, `migrations/versions/0003_security.py` | Deny-by-default policy, effect quota and fixed-window intake limits |
| `app/reviewer.py`, `app/privacy.py`, `app/main.py`, `app/webhooks.py`, `app/settings.py`, `app/db.py`, `.env.example` | Scoped authentication and ownership, redacted exports and errors, runtime settings and readiness |
| `tests/test_p03_security.py`, `docs/security.md`, `docs/contracts.md`, `README.md` | Scenario coverage, threat-to-test mapping, retention assumptions and operating instructions |

| Check | Observed result |
|---|---|
| `python -m pytest -q tests/test_p03_security.py` | 34 passed, 0 failed, 0 skipped |
| `python -m pytest -q -ra --strict-markers` | 65 passed and 12 rubric subtests passed, 0 failed, 0 skipped |
| `python -m ruff check .` and `python -m ruff format --check .` | Both passed |
| `python -m alembic upgrade 0002_ingestion`, `python -m alembic upgrade head`, `python -m alembic current` | Disposable native PostgreSQL 17.12 advanced to `0003_security (head)` |
| Local Uvicorn smoke | Readiness 200, intake 202, unauthenticated queue 401, authorized claim 200, persisted suppression and allowlisted audit fields verified |
| `python -B leadpilot-kit/checks/test_verify.py` | 4 checker self-tests passed, 0 failed, 0 skipped |

A linked Instagram opt-out cancelled a queued website offer and left its Hot decision in history. Two genuine complaints produced one active internal review. The review was visible before a simulated model timeout, and model permission flags could not restore consent. Ownership tests verified one winner under concurrent claims and no disclosure to the other reviewer. Ten competing reservations for the same decision produced one reservation. Six messages across linked identities exhausted the lead quota until rollover. The full [threat-to-test table](security.md#threat-to-test-mapping) includes the redaction canaries, limit tests and pending checks.

The lead row lock serializes quota reservation, ownership and consent mutations. This provides a consistent policy snapshot and adds contention on busy leads. Reservations count toward quota when made. The pause is configured per process and must match across API and worker deployments. PostgreSQL and loopback HTTP were real. All lead data and model behavior were synthetic. Provider dispatch, ambiguous delivery reconciliation and the final consent recheck at the provider boundary remain pending in Phase 06. Retention periods are documented assumptions. Automated deletion remains pending. Verification processes were stopped.

**Interview question** — What happens when a Hot lead opts out and asks for a human?

Intake records suppression and cancels pending outreach across linked channels. It independently opens an internal review and preserves the original Hot assessment. The reviewer can see the request while automation remains blocked.

**Suggested commit** `feat: enforce consent, reviewer scope, and action quotas`

**Next phase** 04 Qualification (`../leadpilot-kit/phases/04-qualification.md`) adds structured extraction, evidence validation and bounded repair.

## 2026-12-17 · Phase 04 · PASS (offline and mocked provider transport)

Built a provider-neutral qualification boundary with A and B prompt variants, a generated strict schema and a separate repair prompt. Qualification normalizes representative English, Hindi, Marathi, Hinglish and Roman Marathi enquiries and validates each returned fact against scoped customer evidence. Alembic revision `0004_qualification` persists the attempt journal, validated facts and provisional outcomes.

| Changed paths | Evidence |
|---|---|
| `app/qualification/`, `app/runtime.py`, `app/qualify.py` | Scoped and redacted context, multilingual evidence and number checks, bounded extraction and repair, offline worker and configurable OpenAI adapter |
| `prompts/v1/` | Versioned A, B and repair prompts, generated JSON Schema and reproducible SHA-256 checksums |
| `migrations/versions/0004_qualification.py`, `app/db.py`, `app/consent.py`, `app/privacy.py` | Fenced attempt persistence, additive review signals and safe audit events |
| `tests/test_p04_qualification.py`, `pyproject.toml`, `uv.lock`, `.env.example` | Validation, scope, failure, migration integration and mock transport tests plus local configuration |
| `docs/evidence/phase04-qualification.json`, `docs/qualification.md`, `README.md` | Redacted successful exchange, injected timeout trace and smoke commands |

| Check | Observed result |
|---|---|
| `python -m pytest -q tests/test_p04_qualification.py` | 45 passed, 0 failed, 0 skipped |
| `python -m pytest -q -ra --strict-markers` | 110 passed and 12 rubric subtests passed, 0 failed, 0 skipped |
| `python -m ruff check .` and `python -m ruff format --check .` | Both passed |
| `python -m alembic upgrade 0003_security`, `python -m alembic upgrade head`, `python -m alembic current` | Disposable native PostgreSQL 17.12 advanced to `0004_qualification (head)` |
| Local Uvicorn and `python -m app.qualify run-one` | HTTP accepted a Marathi enquiry. The worker persisted INR 250,000 and a 20-day timeline in one offline call. A second run found no pending job. |
| `python -m app.qualify smoke --mode offline --variant A` and variant B | Both validated the synthetic enquiry in one attempt. No billed usage reported. |
| `python -B leadpilot-kit/checks/test_verify.py` | 4 checker self-tests passed, 0 failed, 0 skipped |

The worker uses the triggering conversation version to scope retrieval, then caps context at four customer turns. It stores precise, redacted evidence only after an independent semantic check. Unsupported facts and conflicts remain unknown. This reduces unsupported claims at the cost of abstaining on valid phrasing outside the deterministic recognizers. An ordinary synthetic case used one call. Invalid JSON received at most one repair, while three injected timeouts produced one durable error and a provisional result at confidence zero. Reclaiming an interrupted lease retained its attempt history and avoided sending another provider request. None of these outcomes assigned a lead label.

The [redacted exchange and timeout trace](evidence/phase04-qualification.json) use synthetic inputs and a fixed timer. PostgreSQL transactions and loopback HTTP were real. The OpenAI adapter used a mocked HTTP transport for wire format, usage and error tests. A live provider call and measured model performance remain pending. The single-case benchmark command requires an explicitly configured model and credentials and does not substitute offline results. Local verification processes were stopped.

**Interview question** — Why check the amount after the model quotes a real customer turn?

An exact quote proves where the text came from. It cannot prove the model interpreted that quote correctly. LeadPilot independently parses the amount, units, currency and bounds, so a valid citation cannot turn a 2.5 lakh upper limit into a confirmed 250,000 budget.

**Suggested commit** `feat: validate multilingual qualification and bound model repair`

**Next phase** 05 Decisions (`../leadpilot-kit/phases/05-decisions.md`) adds scoring, LangGraph routing and conversation state transitions.

## 2026-12-17 · Phase 05 · PASS (offline)

Implemented rubric v1 scoring, version-checked conversation transitions and a LangGraph workflow that resumes from completed qualification runs or due clarification timers in PostgreSQL. Decisions retain component points and evidence, raw and final labels, override, confidence factors, state path and the policy outcome. The staged qualification is the restart boundary. This avoids a repeated model call after a worker restart and leaves a completed qualification waiting for the next decision worker if the process stops between stages.

| Changed paths | Evidence |
|---|---|
| `app/decisions/`, `app/converse.py`, `app/jobs.py`, `app/qualification/` | Score and confidence calculation, fact merging, state transitions, decision graph, offline worker and restart boundary |
| `migrations/versions/0005_decisions.py`, `app/db.py`, `app/settings.py`, `.env.example` | Decision checkpoints, facts versions, durable timers, migrated consent and configurable no-reply window |
| `app/intake.py`, `app/identity.py`, `app/consent.py`, `app/reviewer.py`, `app/privacy.py`, `app/reservations.py` | Reply and hold cancellation, ownership, audit events, atomic quota checks and binding of approved action intents |
| `pyproject.toml`, `uv.lock`, `tests/test_p05_decisions.py`, `docs/routing.md`, `README.md` | Locked LangGraph dependency, scenario tests, eight measured routing outcomes and input/output commands |

| Check | Observed result |
|---|---|
| `python -m pytest -qs tests/test_p05_decisions.py` | 30 passed, 0 failed, 0 skipped |
| `python -m pytest -q -ra --strict-markers` | 140 passed and 12 rubric subtests passed, 0 failed, 0 skipped |
| `python -m ruff check .` and `python -m ruff format --check .` | Both passed |
| `python -m alembic upgrade 0004_qualification`, `python -m alembic upgrade head`, `python -m alembic current` | Disposable native PostgreSQL 17.12 advanced to `0005_decisions (head)`. The upgrade preserved a legacy opt-out as separate persisted consent. |
| Local Uvicorn and `python -m app.converse run-one` | Local HTTP accepted a synthetic enquiry. The graph scored it Hot at 100, moved it to Booking and saved one pending offer. The next run was idle and no meeting existed. |
| `python -B leadpilot-kit/checks/test_verify.py` | 4 checker self-tests passed, 0 failed, 0 skipped |

The [offline routing matrix](routing.md#observed-offline-routing) records eight inputs, component points, confidence, state and action. The tests also confirmed that a Marathi correction preserved other facts, older concurrent replies could not overwrite the current budget, ownership prevented automated review exit, and the six-message quota stopped the next outreach intent. A valid reply cancelled the outstanding clarification timer. A silent lead expired once without another question.

The 24-hour default starts when a clarification intent is queued in Phase 05. Phase 06 still needs to align the timer with confirmed delivery and exercise final consent and quota checks against provider dispatch. Score and language coverage remain heuristic. Indirect timing language may leave a real Hot lead below the threshold and trigger clarification or review. PostgreSQL and loopback HTTP were real. All leads and qualification calls were synthetic. Booking offers and follow-ups remained queued intents. The verification processes were stopped.

**Interview question** — Why did two leads with a score of 100 take different paths?

The score reflects commercial evidence. The routing policy checks current consent, identity, ownership and safety independently. A qualified buyer can therefore receive a booking offer intent, enter human review or have outreach suppressed under the same rubric.

**Suggested commit** `feat: score leads and persist LangGraph conversation decisions`

**Next phase** 06 Actions (`../leadpilot-kit/phases/06-actions.md`) implements controlled dispatch, scheduling and recovery for the queued intents.

## 2026-12-17 · Phase 06 · PASS (offline and mocked Google transport)

Implemented the leased outbox worker, localized messages, stored slot offers, booking and confirmation, customer-requested cancellation and rescheduling, bounded retries, reconciliation and safe operator replay. Revision `0006_effects` adds dispatch journals, booking-offer snapshots, calendar slot claims and durable simulated provider receipts.

| Changed paths | Evidence |
|---|---|
| `app/effects/`, `app/dispatch.py`, `app/scenarios.py` | Fenced worker, retry and replay, simulated providers, Google Calendar adapter and isolated scenario runner |
| `app/decisions/`, `app/reservations.py`, `app/consent.py`, `app/action_policy.py`, `app/qualification/evidence.py` | Slot selection, scheduling, cancellation, pre-dispatch authority, action binding and factual recognition used by the smoke suite |
| `app/db.py`, `migrations/versions/0006_effects.py`, `pyproject.toml`, `uv.lock` | Provider receipt and booking schema, current readiness revision and pinned cross-platform timezone data |
| `tests/test_p06_actions.py`, `docs/delivery.md`, `docs/routing.md`, `docs/security.md`, `README.md` | Integration and fault-injection coverage, operating commands and residual delivery risk |

| Check | Observed result |
|---|---|
| `python -m pytest -q tests/test_p06_actions.py` | 16 passed, 0 failed, 0 skipped |
| `python -m pytest -q -ra --strict-markers` | 156 passed and 12 rubric subtests passed, 0 failed, 0 skipped |
| `python -m ruff check .`, `python -m ruff format --check .`, `uv lock --check --offline` | All passed |
| `python -m alembic upgrade 0005_decisions`, `python -m alembic upgrade head`, `python -m alembic current` | Disposable PostgreSQL advanced to `0006_effects (head)` |
| Independent CLI process smoke | Separate conversation and delivery processes handled an offer, slot selection, simulated booking and confirmation, then reported an empty queue |
| `python -m app.scenarios --input leadpilot-kit/checks/events.jsonl --output artifacts/observed.jsonl` | 16 isolated cases, 21 unique inbound events, 8 message dispatch starts and 2 calendar dispatch starts |
| `python leadpilot-kit/checks/verify.py artifacts/observed.jsonl` | 16 rows checked, 0 discrepancies. The checker rejected a missing row and an injected outbound effect on the opt-out case. |
| `python leadpilot-kit/checks/test_verify.py` | 4 checker self-tests passed |

The scenario suite confirmed eight messages, including one booking confirmation, and one booking. The second calendar dispatch failed and produced review without confirmation. There were six reviews and two terminal errors across all scenarios. The [delivery guide](delivery.md) describes the commands and the authorization boundary. The scenario output is under `artifacts/observed.jsonl`.

Provider calls run outside the database transaction. A durable start marker distinguishes a definite rejection from an uncertain outcome, and the worker reconciles uncertain effects by action key. This favors review over duplication if a provider cannot confirm the result. A database write failure after provider acceptance recovered the existing receipt with no second send. A booking accepted before an opt-out was recorded after recovery with no further confirmation message. The remaining race is between the final permission check and provider acceptance. A separate calendar user can also change availability between a FreeBusy check and event creation.

PostgreSQL and the CLI processes were real and local. All messages and bookings used the durable simulator. The Google Calendar adapter passed mocked HTTP tests. No live calendar was exercised. The test database instances were stopped after verification.

**Interview question** — What happens if the provider accepts a send and the worker dies before acknowledging it?

The next worker sees the durable start marker and looks up the provider receipt using the same action key. It records an existing receipt once. If the outcome remains uncertain, it opens review without issuing another send.

**Suggested commit** `feat: deliver outbox actions with booking and fenced recovery`

**Next phase** 07 Evaluation (`../leadpilot-kit/phases/07-evaluation.md`) measures the workflow against an independently labelled synthetic benchmark.

## 2026-12-17 · Phase 07 · PASS (offline), BLOCKED (required real model comparison)

Created a frozen 30-lead synthetic benchmark before running predictions, with 16 development and 14 held-out groups and all seven primary-category minimums. Each lead has a predeclared checkpoint, nullable field targets, a score label, final action, exact effect counts and rationale. Gold files remain separate from model inputs. The evaluator runs A and B through isolated PostgreSQL schemas, the qualification and LangGraph workers, the delivery simulator, and a common metrics function.

| Changed paths | Evidence |
|---|---|
| `benchmark/` | Separate input and label files, SHA-256 manifest and labelling methodology |
| `app/evaluate.py`, `app/evaluation.py`, `app/scenarios.py` | Frozen data verification, replay and checkpoint runner, metrics and reports |
| `app/qualification/worker.py`, `app/decisions/workflow.py`, `app/qualification/evidence.py` | Variant-specific qualification and isolated benchmark execution, planned-purchase extraction correction |
| `tests/test_p07_evaluation.py`, `docs/evaluation.md`, `README.md` | Metric denominator checks, leak and checksum checks, repeatability, failure analysis and commands |

| Check | Observed result |
|---|---|
| `python -m pytest -q tests/test_p07_evaluation.py` | 9 passed, 0 failed, 0 skipped |
| `python -m pytest -q -ra --strict-markers` | 165 passed and 12 rubric subtests passed, 0 failed, 0 skipped after the correction |
| `python -m ruff check .` and `python -m ruff format --check .` | Both passed |
| `python -m app.evaluate --mode offline --variants A B --split dev --out artifacts/offline` and analogous held-out run | Both variants classified 15/16 development leads and 14/14 held-out leads correctly. Original reports preserved. |
| Corrected development and held-out evaluation in `artifacts/phase07-rerun/{dev,heldout}` | Both variants classified and routed 16/16 development and 14/14 held-out leads correctly, with 210/210 normalized business field matches per variant. |
| `python -m app.scenarios --input leadpilot-kit/checks/events.jsonl --output artifacts/phase07-rerun/smoke-observed.jsonl` and independent checker | 16 rows, 0 discrepancies after the correction |
| `python -m app.evaluate --mode benchmark --variants A B --split dev --out artifacts/benchmark-dev` | BLOCKED. Exited 2 with `Set LEADPILOT_LLM_API_KEY for benchmark mode`. No network model call was made. |

The original development Hot miss was H03. The phrase “We plan to buy” was recognized as purchase intent but not as a need, so it lost need and fit points. The extraction recognizer was extended for planned and intended purchases, with a focused regression. Development Hot recall improved from 5/6 to 6/6. Held-out Hot recall remained 5/5. The original held-out report was already observed before correction and the second held-out result is a regression check. No labels changed. The corrected tests recorded 3/3 duplicate cases correct, 3/3 sensitive handovers correct and zero opt-out breaches. See the [evaluation guide](evaluation.md) for the failure analysis and artifact paths.

Offline A/B share the deterministic extractor. Selection A was frozen from the development run using safety, Hot recall, precision and local timing. Actual model performance and cost cannot be inferred from these fixture results; the small sample and known supported phrasing limit generalization. PostgreSQL execution was real and local, all model and external effects simulated. The evaluator supports benchmark mode with the real model provider and simulated effects, but real usage and prices remain unknown. The test service was stopped.

Pending real comparison commands after configuring the model and authorized API access:

```text
python -m app.evaluate --mode benchmark --variants A B --split dev --out artifacts/benchmark-dev
python -m app.evaluate --mode benchmark --variants A B --split heldout --out artifacts/heldout
```

**Interview question** — How do you prevent replay cases and missing predictions from inflating Hot recall?

One predeclared checkpoint gives each lead one classification observation. Retries contribute to separate event and effect checks. Hot recall uses every gold Hot lead in the denominator, including model failures and nonpredictions.

**Suggested commit** `feat: evaluate frozen synthetic leads with independent gold annotations`

**Next phase** 08 Bonus (`../leadpilot-kit/phases/08-bonus.md`) adds observability, dashboard, feedback and optional live channel evidence. Real benchmark evidence remains outstanding.

## 2026-12-17 · Phase 08 · PASS (local), live bonuses unavailable

Implemented safe local trace emission across six workflow stages and an explicit allowlisted LangSmith export. Added an authenticated responsive reviewer workspace and a correction-to-policy workflow that retains original decisions, requires approval, compares approved development regressions and explicitly promotes a new threshold version. Revision `0007_bonus` creates the policy and regression tables and seeds rubric v1.

| Changed paths | Evidence |
|---|---|
| `app/telemetry.py`, `app/trace_export.py`, `app/intake.py`, `app/webhooks.py`, `app/qualification/worker.py`, `app/decisions/workflow.py`, `app/effects/worker.py` | Allowlisted local traces and guarded export, no workflow interruption on sink failure |
| `app/dashboard.py`, `app/dashboard_assets/`, `app/main.py`, `app/reviewer.py` | Authenticated dashboard, owner-scoped details, evaluation aggregate, review and correction actions |
| `app/feedback.py`, `app/decisions/scoring.py`, `app/decisions/store.py`, `app/settings.py`, `app/privacy.py`, `app/db.py`, `migrations/versions/0007_bonus.py`, `.env.example` | Versioned policy comparison, approval and explicit promotion, persisted active rubric |
| `app/safety.py`, `tests/test_p08_bonus.py`, `docs/bonus.md`, `README.md` | Mixed-script opt-out, five-language offer regression, reviewer and export security checks |

| Check | Observed result |
|---|---|
| `python -m pytest -q tests/test_p08_bonus.py` | 9 passed, 0 failed, 0 skipped, including focused rerun after browser adjustments |
| `python -m pytest -q -ra --strict-markers` | 174 passed and 12 rubric subtests passed, 0 failed, 0 skipped |
| `python -m ruff check .`, `python -m ruff format --check .`, `node --check app/dashboard_assets/dashboard.js` | All passed |
| Local Microsoft Edge browser with Playwright | Login, claim, safe text rendering, state filter, correction, approval, comparison, promotion, refresh and 390px mobile width passed. No page errors. |
| `python -m app.trace_export --input docs/evidence/phase08-delivery-trace.jsonl --out artifacts/phase08-redacted-export.jsonl` | Six allowlisted trace records exported locally |

The [bonus evidence table](bonus.md) distinguishes verified local, simulated and unavailable capabilities. The [dashboard screenshot](evidence/phase08-dashboard.png), [mobile screenshot](evidence/phase08-dashboard-mobile.png) and [redacted trace](evidence/phase08-delivery-trace.jsonl) are retained. The synthetic feedback comparison improved from 0/1 to 1/1 after administrator approval and explicit threshold promotion, with no regressions among approved corrections. The original decision and rubric remained available. This represents a small development feedback example, so it provides no claim of generalization or improved live model accuracy.

All five paired languages preserved the selected business facts and produced localized simulated offers. The mixed-script opt-out and Marathi complaint were recognized. Invalid live signatures and duplicate simulator receipts passed contract checks. No real Instagram or WhatsApp sandbox was available and no live LangSmith export was performed. PostgreSQL, local browser and application were real. All qualification and outbound effects used synthetic data. Phase 07 real model comparison also remains blocked by absent credentials.

**Interview question** — How can reviewers improve scoring without silently modifying the evaluation target?

Corrections reference the original decision and reviewer. Approval creates an independent development regression. Candidates are compared on approved regressions and require explicit administrator promotion. The prior policy, decisions and frozen held-out benchmark remain available unchanged.

**Suggested commit** `feat: add redacted traces, reviewer dashboard and approved feedback policies`

**Next phase** 09 Hardening (`../leadpilot-kit/phases/09-hardening.md`) covers fault injection, concurrency and clean-start verification.

## 2026-12-17 · Phase 09 · PASS (offline)

Added a repeated reply/timeout race test and stale qualification after human takeover test. Implemented the isolated 50-request load comparison, profile and fault matrix. Added a single CI/local verification command and a restricted runtime database role template.

| Changed paths | Evidence |
|---|---|
| `app/hardening.py`, `tests/test_p09_hardening.py` | Serial and concurrent workload, outcome assertions and fault checks |
| `app/verify.py`, `.github/workflows/checks.yml` | End-to-end verification, corrupted checker rejection and offline benchmark |
| `scripts/runtime-role.sql`, `docs/reliability.md`, `README.md` | Restricted database role and recovery procedures |

| Check | Observed result |
|---|---|
| `python -m pytest -q tests/test_p09_hardening.py` | 4 passed, including three repetitions of the timeout/reply race |
| `python -m app.verify --out artifacts/phase09-verification` | Completed successfully. Cumulative suite 178 passed and 12 subtests passed, Ruff passed. |
| Corrupted and clean independent scenarios | Missing-row mutation rejected (15 rows, one discrepancy); clean 16 rows, zero discrepancies |
| Offline development evaluation | Both deterministic variants matched 16/16 labels, 6/6 Hot, 112/112 fields and 16/16 routing targets |
| Fault matrix | Eight faults checked. The scenario cases had zero pending jobs; five focused integration fault tests each passed. |
| `uv lock --check --offline` | Passed |
| Runtime role verification | Disposable role had CRM insert access, read-only migration revision, no schema CREATE and no superuser, database creation or role creation privileges |

The [performance measurements](reliability.md#measured-local-batch) recorded 40 confirmed simulated sends from 50 requests, including ten exact replays, with zero pending jobs or orphan decisions in both runs. One worker took 2,818 ms and five took 2,281 ms. The concurrent run had higher p95 latency. The serial profile included profiling overhead. No throughput tuning was justified by the single small sample. Raw matrix, profile and metrics are under `artifacts/phase09-verification/reliability`.

The new tests verified that timeout and reply racing cannot produce another clarification cycle, and that a qualification response returning after human ownership takeover cannot stage outreach. Recovery tests repeated provider-acceptance reconciliation, lease reclaim, transient rejection, trace failure and reviewer claim concurrency. No real external provider or hosted CI was exercised. Because the workspace has no Git repository, a path-only source secret-pattern scan substituted for tracked/staged inspection. The restricted database role was verified locally in a rollback-only transaction, and the disposable database service was stopped.

**Interview question** — Why did five workers improve elapsed time while p95 latency increased?

Concurrent processing overlaps database and workflow operations but also raises contention and scheduling delay for some requests. The batch finished faster overall, while individual operations at the tail waited longer. Both measurements matter when deciding worker count.

**Suggested commit** `test: harden concurrency and verify offline workflow end to end`

**Next phase** 10 Submission (`../leadpilot-kit/phases/10-submission.md`) packages the results, documents and demo. Live model comparison remains outstanding.

## 2026-12-17 · Phase 10 · PASS (offline deliverables & local Git), PENDING (live model run, public repo, video)

Completed the Phase 10 submission package, fixed the `B01` evidence-path regression in `docs/acceptance.md`, initialized the local Git repository on branch `main` with clean logical commits (excluding `.env`, `.local/`, `artifacts/`, `leadpilot-kit/`, and `/*.docx`), verified all internal documentation links and secret-pattern scans, and passed the full end-to-end verification (`app.verify` and `examples/demo.jsonl`). Public repository push/URL, demo video recording/URL, and authorized live-model benchmarking remain pending candidate action or credentials.

| Changed paths | Evidence |
|---|---|
| `README.md`, `docs/submission-checklist.md`, `docs/acceptance.md`, `docs/reliability.md`, `.gitignore` | Quickstart, environment docs, all 8 required submission items mapped, all 12 rubric IDs linked to evidence paths or explicit gaps, and employer `.docx` brief excluded from tracking |
| `docs/mini-prd.md`, `docs/scoring-rubric.md`, `docs/reflection.md`, `docs/walkthrough.md` | Users, denominator definitions, rubric v1 summary, limitations/latency/cost reflection, 30-minute walkthrough, 10 interview Q&As, 5 decisions and AI disclosure |
| `docs/demo.md`, `examples/demo.jsonl`, `docs/evidence/demo-observed.jsonl` | 4:40 timed demo script and deterministic synthetic payloads covering Hot booking, Warm follow-up, Cold park, and adversarial/complaint replay |
| `tests/test_p10_submission.py`, `docs/build-log.md` | End-to-end execution of the 4 demo paths against PostgreSQL, report/artifact consistency checks, and final Phase 10 receipt |
| `app/qualification/provider.py`, `.env.example`, `tests/test_p04_qualification.py`, `docs/qualification.md`, `docs/evaluation.md` | Added configurable `LEADPILOT_LLM_PROVIDER` (`openai` or `mistral`) and mock-transport tests; live Mistral smoke (`mistral-small-latest`) returned HTTP 402 (`billing_no_api_budget_configured`), leaving `app.evaluate --mode benchmark` blocked until an active funded LLM API key is configured |
| `docs/bonus.md`, `docs/acceptance.md`, `docs/submission-checklist.md`, `README.md` | Verified `B02` live LangSmith export (`python -m app.trace_export --input docs/evidence/phase08-delivery-trace.jsonl --out artifacts/phase08-langsmith-export.jsonl --langsmith-project leadpilot-assessment`): 6 allowlisted stage runs (`input_gate`, `extraction`, `validation`, `scoring`, `routing`, `delivery`) confirmed in LangSmith |
| `app/qualification/provider.py`, `docs/evaluation.md`, `docs/reflection.md`, `docs/evidence/evaluation/benchmark-{dev,heldout}/` | Added `openrouter` provider support (slash-safe `MODEL_NAME` and optional `reasoning_effort`). Verified real `dev` A/B comparison with `z-ai/glm-5.3:free` (`reasoning_effort=minimal`, `$0` free tier): Variant B selected (`75.9%` vs `58.9%` field accuracy, `56.2%` vs `31.2%` routing, `5,148 ms` vs `7,914 ms` p50, `0` opt-out breaches); `heldout` hit OpenRouter free-tier `429` rate limit and safely routed all 14 leads to `REVIEW` |
| `app/evaluate.py`, `app/qualification/`, `app/safety.py`, `app/telemetry.py`, `app/reviewer.py`, `tests/` | Post-audit hardening: benchmark provisional fallbacks (`!= policy_hold`) now count as `nonpredictions`; schema repair receives allowlisted Pydantic codes and supports quoted paraphrased text fields; `detect_safety` inspects full-message quotes and quoted legal/abuse/manipulation cues; `local_sink` serializes concurrent writes with `threading.Lock`; policy admins can approve corrections across reviewers. Full gate: `191 passed, 12 subtests passed`, Ruff clean |

| Check | Observed result |
|---|---|
| `python -m app.verify --out artifacts/phase10-verification` | Completed successfully against local PostgreSQL 17.12 (`127.0.0.1:55435`): `ruff check .` & `ruff format --check .` passed (97 files), `183 passed, 12 subtests passed`, corrupted checker rejected (15 rows, 1 discrepancy), clean checker passed (16 rows, 0 discrepancies), offline dev evaluation (16/16 per variant), and 50-request serial/concurrent hardening batch (40 sends, 0 pending, 0 orphan decisions) |
| `python -m app.scenarios --input examples/demo.jsonl --output artifacts/phase10-demo-observed.jsonl` | 4 cases, 1 calendar attempt, 3 message attempts; output matched `docs/evidence/demo-observed.jsonl` byte-for-byte |
| `python leadpilot-kit/checks/test_verify.py` | 4 checker self-tests passed |
| Markdown link and tracked-file secret scan | 0 broken local links across `README.md` and `docs/*.md`; 0 secret pattern hits |
| Local Git history (`git status --short`, `git log --oneline`) | Initialized on `main` with clean logical commits; private kit, `.env`, `.local/`, `artifacts/`, and `/*.docx` excluded |

The Phase 10 documentation separates reproducible offline evidence from pending external dependencies rather than claiming simulated results as live provider proof. Keeping `docs/acceptance.md` compliant with the Phase 00 regex check required retaining a concrete local doc reference (`docs/bonus.md`) alongside the pending live-sandbox status. Public GitHub push, GitHub Actions remote verification, recorded demo video URL, and `LEADPILOT_LLM_API_KEY` for `app.evaluate --mode benchmark` remain pending external credentials or authorization.

**Interview question** — Why keep separate offline and benchmark evaluation entries instead of treating the 30/30 offline result as model validation?

The offline extractor uses shared deterministic rules across prompt variants A and B, so it validates intake, scoring, routing, recovery, and reporting invariants rather than LLM prompt accuracy or API cost. Real prompt comparison requires running `python -m app.evaluate --mode benchmark` with configured model credentials.

**Suggested commit** `docs: finalize LeadPilot submission guide, demo script, and walkthrough`

**Next step** Configure optional `LEADPILOT_LLM_API_KEY` / `LEADPILOT_LLM_MODEL` to run the authorized benchmark comparison if desired, add a GitHub remote and push `main` to a public repository, record the 4:40 demo video, and add both public URLs to `docs/submission-checklist.md`.
