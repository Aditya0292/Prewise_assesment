# NextGen Lead

**NextGen Lead** is a synthetic lead-qualification and CRM automation system. It accepts website and Instagram-style events, links verified synthetic identities, records consent and safety escalations immediately, qualifies enquiries via schema-validated extraction, scores and routes leads through a LangGraph workflow, and delivers simulated outreach and calendar bookings through a lease-fenced PostgreSQL outbox. See the [architecture](docs/architecture.md) and [build log](docs/build-log.md) for full details.

## Architecture & Workflow

NextGen Lead runs as a **PostgreSQL-backed modular monolith**: a FastAPI HTTP service handles intake and the authenticated reviewer workspace (`/dashboard`), while restartable workers (`app.qualify`, `app.converse`, `app.dispatch`) drain durable PostgreSQL queues.

```mermaid
flowchart TD
    IN[Website & Instagram Webhooks] --> GATE[Validate JSON, Deduplicate & Resolve Verified Identity]
    GATE -->|Payload conflict or disputed ID| ERR[Error Queue / Identity Hold Review]
    GATE -->|Opt-out or urgent complaint/legal/human| SAFE[Persist Suppression / Open Urgent Review]
    GATE -->|Accepted| QUAL[Bounded Qualification: <=3 calls/15s, 1 repair, quote+unit check]
    QUAL -->|Exhausted / policy hold| PROV[Provisional 0-confidence Fallback -> Human Review]
    QUAL -->|Validated facts| SCORE[Deterministic Rubric Scoring + Evidence Confidence]
    SCORE --> ROUTE{Policy & Routing Gate}
    ROUTE -->|Suppressed| PARK[Cancel Pending & Park]
    ROUTE -->|Review / Conf < 0.70 / Human Owned| REV[Human Reviewer Queue & Dashboard]
    ROUTE -->|Incomplete & Eligible| CLAR[Queue 1-2 Clarifying Questions + 24h Timer]
    ROUTE -->|Hot / Warm Eligible| OUTBOX[Commit Decision + Outbox Action Atomically]
    OUTBOX --> WORKER[Delivery Worker: Lease + Recheck Consent/Quota -> Book / Send]
    WORKER -->|Timeout / Unknown outcome| RECON[Reconcile by action_key -> Review if Unresolved]
```

**Stack rationale:** **FastAPI + Pydantic v2** enforce strict ingress and schema validation; **PostgreSQL + Alembic** guarantee atomic intake, identity locking, quota reservation, and outbox lease fencing; **LangGraph** coordinates restartable qualification -> scoring -> routing transitions; and **provider ports** isolate deterministic offline adapters from live OpenAI/Mistral/OpenRouter, Google Calendar, and LangSmith integrations.

## Reviewer Dashboard UI

The authenticated reviewer workspace (`/dashboard`, loopback-only, strict CSP with zero inline scripts/styles and `textContent`-only rendering) provides a dark bento-grid operations view for claiming urgent reviews, inspecting rubric signal breakdowns and exact customer quotes, recording opt-outs, and comparing/promoting threshold policies.

![NextGen Lead Reviewer Dashboard — Desktop](docs/evidence/phase08-dashboard.png)

*(See also the verified [390px mobile screenshot](docs/evidence/phase08-dashboard-mobile.png).)*

## Key Assumptions & Design Defenses

- **Deterministic scoring over LLM scoring ([rubric](docs/scoring-rubric.md)):** Need (20), Budget (20, internal ₹50,000 planning floor), Intent (20), Timeline (15), Authority (15), and Fit (10) sum to 0–100 (`HOT >= 75`, `WARM 40–74`, `COLD 0–39`, with explicit Cold override for non-buyers/out-of-scope). Keeping scoring in code prevents prompt-injection score manipulation and repeated-run drift.
- **Independent evidence confidence & consent ([decisions](docs/decisions.md)):** Confidence starts at `1.00` minus penalties (`-0.40` contradiction, `-0.35` unsupported claim, `-0.20` ambiguous intent, `-0.10` uncertain language). Scores `< 0.70` or exhausted extraction go to `HUMAN_REVIEW`; suppression and urgent complaints commit at intake before AI work and override any commercial score.
- **Clarification & outreach cadence ([routing](docs/routing.md)):** Eligible incomplete leads receive at most `1–2` focused questions in one localized message (`en`, `hi`, `mr`, `hi-Latn`, `mr-Latn`) with one `24h` no-reply timer before conservative rescoring/review (preventing infinite follow-up loops). Caps default to `1` message/decision, `6`/lead per rolling 24h across linked channels, and `1` unsolicited reminder/24h.
- **Outbox + lease fencing over request-time sending ([delivery](docs/delivery.md)):** Provider calls run outside DB transactions after rechecking consent, ownership, version, and quota under lead lock; ambiguous crashes reconcile by `action_key` before retrying.
- **Retention & privacy ([security](docs/security.md)):** Synthetic data only; PII/URLs/secrets are redacted before LLM calls, audit exports, and LangSmith traces. Planning assumption is 30-day retention for restricted conversations and 90-day redacted audit retention (automated purge pending).

## Local quickstart

Install Python 3.12, `uv` and Docker with Compose v2. From the project root, copy the local configuration if you are setting up this workspace for the first time.

```powershell
Copy-Item .env.example .env
```

On macOS or Linux use `cp .env.example .env`. The example settings contain credentials for the two disposable loopback services defined in `compose.yaml`. If you already run PostgreSQL locally, you can instead set the two URLs to your separately provisioned development and disposable test instances. Use numeric loopback hosts, explicit ports, and a database and role both named `leadpilot_test` for the test instance.

```text
uv sync --locked
docker compose up -d --wait db test-db
uv run --locked python -m alembic upgrade head
uv run --locked python -m alembic current
uv run --locked python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Open `http://127.0.0.1:8000/health`. A migrated, reachable database returns HTTP 200 with `{"status":"ready","mode":"offline"}`. A database or schema failure returns HTTP 503 with only status and mode. Use Ctrl-C to stop the API, then run `docker compose down`. The development volume persists. The Compose test database uses temporary storage.

## Local intake and replay

Set `LEADPILOT_SIMULATOR_TOKEN` in the local `.env` if it predates Phase 02. The example file supplies a local demo value. Both routes require it in `X-LeadPilot-Simulator-Token` and accept JSON from loopback. They reject live provider requests.

```text
uv run --locked python -m app.replay --source website --payload examples/website.json --times 2
uv run --locked python -m app.replay --source instagram --payload examples/instagram.json --times 2
```

On a fresh development database each command returns HTTP 202 followed by HTTP 200 with the same receipt ID. The website and Instagram receipts differ and link to one lead through the built-in test registry. To send a second genuine message on the same channel, keep the channel identity and choose a new event ID. Reusing an event ID with changed content returns HTTP 409. See the [HTTP contract](docs/contracts.md) for limits and error codes.

## Reviewer access

Configure distinct reviewer bearer tokens with `LEADPILOT_REVIEWER_TOKENS` as shown in `.env.example`. Use the local reviewer token for `GET /reviewer/reviews` and the reviewer routes. See the [security guide](docs/security.md) for ownership rules, version checks, audit fields and configurable rate limits.

## Qualification

After submitting a synthetic event, run `uv run --locked python -m app.qualify run-one` to process one queued event with the offline extractor. See the [qualification guide](docs/qualification.md) for evidence validation, repair limits and the optional synthetic model smoke command.

## Conversation & delivery workflow

Run `uv run --locked python -m app.converse run-one` to qualify and route a pending inbound event, resume a staged qualification, or process one due clarification timer, then run `uv run --locked python -m app.dispatch drain` to deliver eligible queued outreach and simulated calendar bookings. See the [scoring and routing guide](docs/routing.md) and [delivery guide](docs/delivery.md) for rubric, booking, and retry rules.

## Submission materials

1. [Repository handoff and checklist](docs/submission-checklist.md) and [build log](docs/build-log.md) ([GitHub repository](https://github.com/Aditya0292/Prewise_assesment)).
2. [Workflow and failure paths](docs/architecture.md).
3. [Prompt A](prompts/v1/A.txt), [prompt B](prompts/v1/B.txt), [repair](prompts/v1/repair.txt), [schema](prompts/v1/qualification.schema.json) and [design notes](docs/qualification.md).
4. [Scoring rubric](docs/scoring-rubric.md).
5. [Evaluation report and real-model commands](docs/evaluation.md), [offline held-out Markdown](docs/evidence/evaluation/corrected-heldout/report.md), [real-model dev Markdown](docs/evidence/evaluation/benchmark-dev/report.md), [real-model dev JSON](docs/evidence/evaluation/benchmark-dev/report.json), and [benchmark](benchmark/README.md).
6. [Mini PRD](docs/mini-prd.md).
7. [4:40 demo script](docs/demo.md), [exact synthetic inputs](examples/demo.jsonl), and [recorded walkthrough video](https://drive.google.com/file/d/1uwSMsIWQYKGIzq-qgBpmxg6JoeUjDqFo/view?usp=sharing).
8. [Reflection](docs/reflection.md).

The [30-minute interview walkthrough](docs/walkthrough.md) includes the AI assistance disclosure: AI coding assistance was used to design, implement, test, and document the repository under human-reviewed contracts, local PostgreSQL integration tests, and independent scenario verification.

## Checks

Run the complete [verification and reliability gate](docs/reliability.md) with `uv run --locked python -m app.verify --out artifacts/verification` using a disposable test database.

See the [delivery guide](docs/delivery.md) for the offline outbox worker, booking walkthrough, retry controls and independent scenario command.

The [evaluation guide](docs/evaluation.md) documents the labelled dataset, offline comparison, selection freeze and real-model command.

Open the [reviewer workspace](http://127.0.0.1:8000/dashboard) while the API is running. Configure reviewer and policy administrator IDs in `.env` first. See the [Phase 08 guide](docs/bonus.md) for dashboard, feedback and trace-export instructions.

Run with the test database available. Tests validate the database name, role and address before creating a uniquely named schema. Integration tests remove only the schemas they create and report a setup error if the test database cannot be used.

```text
uv run --locked python -m pytest -q tests/test_p01_foundation.py
uv run --locked python -m pytest -q tests/test_p02_ingestion.py
uv run --locked python -m pytest -q tests/test_p03_security.py
uv run --locked python -m pytest -q tests/test_p04_qualification.py
uv run --locked python -m pytest -q tests/test_p05_decisions.py
uv run --locked python -m pytest -q tests/test_p06_actions.py
uv run --locked python -m pytest -q tests/test_p07_evaluation.py
uv run --locked python -m pytest -q tests/test_p08_bonus.py
uv run --locked python -m pytest -q tests/test_p09_hardening.py
uv run --locked python -m pytest -q tests/test_p10_submission.py
uv run --locked python -m pytest -q -ra --strict-markers
uv run --locked python -m ruff check .
uv run --locked python -m ruff format --check .
```

`LEADPILOT_MODE` defaults to `offline`. `LEADPILOT_DATABASE_URL` configures the local application database and `LEADPILOT_TEST_DATABASE_URL` selects the isolated test service. `LEADPILOT_LIVE_ENABLED` defaults to false. The runtime accepts offline mode only and restricts PostgreSQL to loopback. The isolated evaluator supports benchmark mode with configured `openai`, `mistral`, or `openrouter` credentials; see [evaluation](docs/evaluation.md) for the real-model `dev` comparison (`z-ai/glm-5.3:free`, Variant B selected) and the `heldout` free-tier `429` rate-limit containment run. Hosted database, external messaging delivery, and live calendar operations remain unverified; redacted LangSmith trace export (`B02`) was verified in project `leadpilot-assessment`. The simulator and reviewer tokens, administrator IDs, automation pause, rate limits, clarification timer and optional model settings are documented in [.env.example](.env.example). Keep local credentials outside the submission archive.

## License & Evaluation Terms

Copyright (c) 2026 Aditya (`@Aditya0292`). All rights reserved. See [LICENSE](LICENSE): evaluators may view, clone, and run this repository locally for technical assessment, while commercial, production, or internal business use requires separate written authorization from the author.
