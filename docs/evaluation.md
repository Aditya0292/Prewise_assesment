# Evaluation and prompt comparison

The [benchmark](../benchmark/README.md) is distinct from the 16 development smoke scenarios. It includes 30 labelled leads and uses separate, checksum-verified input and gold files. Gold data enters the metrics function only after the runtime case has finished. Each variant starts on a fresh disposable PostgreSQL schema. Model input, initial clock, synthetic calendar and policy are shared across variants.

From the project root, with the disposable test database running:

```text
uv run --locked python -m app.evaluate --mode offline --variants A B --split dev --out artifacts/offline
uv run --locked python -m app.evaluate --mode offline --variants A B --split heldout --out artifacts/offline-heldout
```

The development run freezes a selection under the output parent directory. Held-out runs require the matching freeze. Existing result directories are preserved. For corrected reruns choose a fresh parent, and run development before held-out.

Each report contains one score checkpoint per lead, final routing and observed effect counts, classification metrics, field accuracy including nulls, populated-field accuracy, a normalized unsupported-value rate (wrong non-null predictions divided by all predicted non-null values), replay and safety metrics, workflow and provider timing, and usage. Nonpredictions are included as misses in the support denominators. Offline runs report unknown billed cost because they use a shared deterministic extractor. Provider time in benchmark mode measures actual adapter calls, including retries and repairs. Reported cost requires configured USD rates and usage for every attempt.

For the authorized real comparison, configure `LEADPILOT_LLM_API_KEY` and `LEADPILOT_LLM_MODEL` locally (and optionally `LEADPILOT_LLM_PROVIDER` as `openai`, `mistral`, or `openrouter`, plus `LEADPILOT_LLM_REASONING_EFFORT` when supported), with optional input and output USD rates per million tokens. Run:

```text
uv run --locked python -m app.evaluate --mode benchmark --variants A B --split dev --out artifacts/benchmark-dev
uv run --locked python -m app.evaluate --mode benchmark --variants A B --split heldout --out artifacts/heldout
```

The real comparison uses the configured Chat Completions extraction provider (`openai`, `mistral`, or `openrouter`) only within the isolated evaluator. Message delivery and calendar remain simulated. If credentials or billing budget are missing, the command fails explicitly. No actual model inference, billed cost, or real prompt-quality differences were measured in the offline run.

## Observed results and corrective rerun

| Run | Unique leads | Classification | Hot recall | Exact routing with effects | Field accuracy |
|---|---:|---:|---:|---:|---:|
| Original development, both variants | 16 | 15/16 | 5/6 | 15/16 | 111/112 |
| Original held-out, both variants | 14 | 14/14 | 5/5 | 14/14 | 98/98 |
| Corrected development, both variants | 16 | 16/16 | 6/6 | 16/16 | 112/112 |
| Corrected held-out, both variants | 14 | 14/14 | 5/5 | 14/14 | 98/98 |

The original development miss was H03, which expected Hot and Offer but produced Warm and Clarify. The phrase “We plan to buy an integration to unify supplier updates” provided explicit purchase intent. The need recognizer omitted the planned-purchase phrasing, losing the need and fit points. The correction extends it to explicit planned or intended purchases and tests the supported need and intent. The original results remain in `artifacts/offline` and `artifacts/offline-heldout`. The rerun results are in `artifacts/phase07-rerun/dev` and `artifacts/phase07-rerun/heldout`. Labels and checksums stayed unchanged. The held-out set was already observed before the correction, so the second held-out run is a regression result.

The corrected runs observed no opt-out breaches, all three duplicate cases correct and all three sensitive cases requiring handover correctly routed. Prompt A was selected for the offline run after safety and classification ties, using measured local p95 timing. The deterministic provider treats both prompt variants alike. A separate selection must be frozen using real development predictions before a real held-out evaluation.

Packaged reports: [original development](evidence/evaluation/original-dev/report.md), [original held-out](evidence/evaluation/original-heldout/report.md), [corrected development](evidence/evaluation/corrected-dev/report.md), [corrected held-out](evidence/evaluation/corrected-heldout/report.md), [final development gate](evidence/evaluation/final-dev/report.md), [real-model development](evidence/evaluation/benchmark-dev/report.md), and [real-model held-out](evidence/evaluation/benchmark-heldout/report.md). Each directory includes its companion JSON.

## Real-model benchmark (`z-ai/glm-5.3:free` via OpenRouter)

With `LEADPILOT_LLM_PROVIDER=openrouter`, `LEADPILOT_LLM_MODEL=z-ai/glm-5.3:free`, and `LEADPILOT_LLM_REASONING_EFFORT=minimal` (configured USD rates `0/0`), both prompt variants ran on the frozen benchmark:

| Run | Unique leads | Field accuracy | Populated-field accuracy | Unsupported-value rate | Routing | p50/p95 ms | Usage (in / out tokens) |
|---|---:|---:|---:|---:|---:|---:|---|
| Benchmark `dev`, Variant A | 16 | 58.9% | 19.3% | 0.0% | 31.2% | 7913.8 / 21663.4 | 27,359 / 4,887 (14 attempts without usage) |
| Benchmark `dev`, Variant B | 16 | 75.9% | 52.6% | 0.0% | 56.2% | 5148.0 / 15121.3 | 22,360 / 2,978 (17 attempts without usage) |
| Benchmark `heldout`, Variants A & B | 14 | 54.1% | 0.0% | N/A | 21.4% | 1920.7 / 4405.1 (A) | 0 / 0 (48 attempts hit upstream `429` rate limit) |

On `dev`, **Variant B** was selected and frozen (`0` opt-out breaches, `1/1` sensitive handover, `1/2` duplicate correctness vs `0/2` for A). Variant A's shorter prompt triggered `unsupported_evidence` and `invalid_schema` errors (e.g., `W01`, `D03`) as well as `provider_timeout` / `deadline_exceeded` under free-tier latency; Variant B completed `H03`, `W03`, `W05`, `A03`, `A05`, and `D01` where A failed, though 7 `dev` cases still fell back due to free-tier `provider_unavailable` / `deadline_exceeded`. Immediately afterward, the `heldout` run hit OpenRouter's free-tier daily rate limit (`HTTP 429` on all 14 leads), exercising end-to-end outage containment (`0` opt-out breaches, `2/2` sensitive handovers preserved, `0` unconfirmed sends, all failed extractions routed safely to `REVIEW` at `0.0` confidence using provisional fallback scoring). Note that the archived `benchmark-dev` and `benchmark-heldout` tables above were captured before `checkpoint_data` was hardened to record non-`policy_hold` benchmark fallbacks as explicit `nonpredictions` (`label=None`) rather than provisional regex scores. Mean cost is reported as `unknown` in the aggregate tables because failed attempts lack provider usage metrics. A paid/unthrottled `heldout` benchmark rerun remains needed for clean unseen-split LLM accuracy.
