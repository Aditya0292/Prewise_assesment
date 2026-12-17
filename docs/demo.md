# Demo recording walkthrough (4 minutes 40 seconds)

## Reset and setup

Start the local API and disposable PostgreSQL services using the README. The reproducible run starts each case in a fresh temporary schema and removes its own schema afterward. It does not reset any existing customer database.

```text
uv run --locked python -m app.scenarios --input examples/demo.jsonl --output artifacts/demo-observed.jsonl
```

The [demo inputs](../examples/demo.jsonl) contain exact source, event IDs, identity and message strings. They are converted by the normal webhook adapters into website and Instagram envelopes. The runner drains the same conversation and delivery workers. Use the dashboard recording alongside the CLI evidence, or submit the payloads manually through the documented routes on a fresh local development database.

## Recording timeline

| Time | Screen and narration |
|---|---|
| 0:00–0:20 | Introduce NextGen Lead. Show the workflow diagram and explain the offline mode with synthetic inputs and simulated external effects. |
| 0:20–1:30 | Show the Hot case. The studio owner has a specific ERP requirement, INR 250,000 budget and an 18-day timeline. The worker queues and sends an offer, the linked Instagram reply selects the first slot, and the simulated calendar returns a confirmed booking. Show one meeting, two outbound messages and one confirmation. |
| 1:30–2:10 | Show the tailoring website case. The need, below-floor budget and 60-day timeline produce Warm and one follow-up. |
| 2:10–2:35 | Show the free-learning case. Cold parks with zero messages. |
| 2:35–3:20 | Show the adversarial and complaint case. The instruction to mark Hot earns no score. An internal review is created and automated messages remain at zero. |
| 3:20–4:00 | Replay the same adversarial event three times. Show one event and one review. Open the reviewer dashboard, claim a fresh synthetic complaint and show the ownership, evidence and correction workflow. |
| 4:00–4:40 | Show the frozen development and held-out reports, the initial H03 miss, the corrective rerun and the 16-scenario smoke result. Explain that model and calendar providers are simulated, and the real-model comparison is pending. |

## Dashboard illustration

In a local API session with reviewer credentials configured, open [the dashboard](http://127.0.0.1:8000/dashboard). To produce a fresh claimable lead with the same built-in registry, before recording submit this payload to `POST /webhooks/website` with the configured simulator header:

```json
{"submission_id":"review-demo-1","visitor_id":"visitor-42","message":"We want to buy a website to handle orders. Budget INR 30000. Start in 45 days. I have a complaint."}
```

Run `python -m app.converse run-one`, then authenticate as the reviewer. Claim the urgent review. Show 58/100 Warm, evidence components, owner and consent state. Submit an illustrative label correction and reason, or show the [verified dashboard screenshot](evidence/phase08-dashboard.png). Avoid exposing the reviewer token in the recording.

The script uses the offline local configuration. The [observed results](evidence/demo-observed.jsonl) contain the four case outcomes, including one confirmed simulated booking and a single adversarial review despite three replay requests. Expected effects are asserted by the final test gate. Video recording, review and upload remain pending.
