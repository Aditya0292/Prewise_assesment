# Structured qualification

The qualification boundary returns typed business facts with exact quotes and opaque turn IDs. It leaves scoring, routing and consent to application code. Versions A and B use the same [JSON Schema](../prompts/v1/qualification.schema.json) and [checksums](../prompts/v1/checksums.json). A uses a short extraction instruction. B adds examples of ambiguity, budget bounds, explicit corrections and multilingual evidence.

The database worker reads the triggering customer turn and up to three previous customer turns from the same lead. The triggering conversation version bounds the query, so later turns and other leads never enter that request. The worker redacts emails, phone numbers, URLs and common credential patterns before constructing the JSON data message. Contact placeholders remain opaque. The prompt is a separate system message. The model receives no tools or CRM access.

Validation checks the response against the strict schema, then checks an exact quote against the cited turn and its surrounding clause. Code checks budgets and timelines independently, including script digits, explicit currency, lakh and crore, ranges and one-sided bounds. Relative days use the triggering event's UTC reference date. Month durations use a 30-day estimate. Unsupported word numerals and ambiguous amounts remain unknown. Recognized explicit corrections supersede older evidence. Unresolved conflicts stay null with their source turn IDs. These conservative recognizers can leave valid facts unknown when wording falls outside the supported patterns.

Each event and prompt version gets at most three provider attempts within 15 seconds, with at most seven seconds per call and one repair attempt. Transient provider errors receive bounded backoff. Repair gets validation codes and a summary of the rejected response's allowlisted field types. Arbitrary rejected text and extra fields stay out of the repair request and telemetry.

The offline worker records attempts and completion in PostgreSQL. An expired worker lease can be reclaimed, but an interrupted qualification returns a provisional result for review without restarting its provider budget. Validation or provider exhaustion stores an error, preserves the safe attempt history and opens review. No qualification score or Cold label is assigned for a model outage. Opt-outs and sensitive safety holds can defer model use. They retain their existing consent and review state.

## Local and real smoke runs

```text
uv run --locked python -m app.qualify smoke --mode offline --variant B
uv run --locked python -m app.qualify run-one
```

`smoke` uses a fixed synthetic enquiry. `run-one` processes one pending intake event against the configured local database. Both commands print metadata such as the prompt version, attempt outcomes and names of validated fields. See the [redacted offline exchange and injected failure trace](evidence/phase04-qualification.json). The offline results measure workflow behavior. They do not measure model accuracy, live inference latency or real usage.

For a real synthetic smoke run, configure `LEADPILOT_LLM_API_KEY` and `LEADPILOT_LLM_MODEL` locally (and optionally `LEADPILOT_LLM_PROVIDER=mistral` for Mistral Chat Completions; defaults to `openai`), then select benchmark mode explicitly.

```text
uv run --locked python -m app.qualify smoke --mode benchmark --variant B
```

The adapter uses Chat Completions JSON mode (`https://api.openai.com/v1/chat/completions` for `openai` or `https://api.mistral.ai/v1/chat/completions` for `mistral`). Choose a model that supports it. It validates the generated JSON locally and exits with a configuration or provider error if the benchmark cannot run. It does not substitute offline results. Optional input and output USD-per-million rates support estimates when every call reports usage. [OpenAI Chat Completions API reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) · [OpenAI JSON mode guide](https://developers.openai.com/api/docs/guides/structured-outputs#json-mode)
