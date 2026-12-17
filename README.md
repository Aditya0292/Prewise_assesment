# LeadPilot

LeadPilot is a synthetic lead-qualification and CRM assessment project. The offline API accepts website and Instagram-style events, links verified synthetic identities, records consent, qualifies leads, scores and routes conversations, and delivers simulated outreach and calendar bookings through a durable outbox. See the [architecture](docs/architecture.md) and [build log](docs/build-log.md) for scope and progress.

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

## Conversation workflow

Run `uv run --locked python -m app.converse run-one` to qualify and route a pending inbound event, resume a staged qualification, or process one due clarification timer. The command reports the resulting score, state and action intent. See the [scoring and routing guide](docs/routing.md) for the rubric and workflow rules.

## Submission materials

1. [Repository handoff and checklist](docs/submission-checklist.md) and [build log](docs/build-log.md). Local Git history initialized; public repository link pending.
2. [Workflow and failure paths](docs/architecture.md).
3. [Prompt A](prompts/v1/A.txt), [prompt B](prompts/v1/B.txt), [repair](prompts/v1/repair.txt), [schema](prompts/v1/qualification.schema.json) and [design notes](docs/qualification.md).
4. [Scoring rubric](docs/scoring-rubric.md).
5. [Evaluation report and real-model commands](docs/evaluation.md), [offline held-out Markdown](docs/evidence/evaluation/corrected-heldout/report.md), [real-model dev Markdown](docs/evidence/evaluation/benchmark-dev/report.md), [real-model dev JSON](docs/evidence/evaluation/benchmark-dev/report.json), and [benchmark](benchmark/README.md).
6. [Mini PRD](docs/mini-prd.md).
7. [4:40 demo script](docs/demo.md) and [exact synthetic inputs](examples/demo.jsonl). Video pending.
8. [Reflection](docs/reflection.md).

The [30-minute interview walkthrough](docs/walkthrough.md) includes the AI assistance disclosure.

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
