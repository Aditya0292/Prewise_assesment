# Evaluation and prompt comparison

The [benchmark](../benchmark/README.md) is distinct from the 16 development smoke scenarios. It includes 30 labelled leads and uses separate, checksum-verified input and gold files. Gold data enters the metrics function only after the runtime case has finished. Each variant starts on a fresh disposable PostgreSQL schema. Model input, initial clock, synthetic calendar and policy are shared across variants.

From the project root, with the disposable test database running:

```text
uv run --locked python -m app.evaluate --mode offline --variants A B --split dev --out artifacts/offline
uv run --locked python -m app.evaluate --mode offline --variants A B --split heldout --out artifacts/offline-heldout
```

The development run freezes a selection under the output parent directory. Held-out runs require the matching freeze. Existing result directories are preserved. For corrected reruns choose a fresh parent, and run development before held-out.

Each report contains one score checkpoint per lead, final routing and observed effect counts, classification metrics, field accuracy including nulls, populated-field accuracy, a normalized unsupported-value rate (wrong non-null predictions divided by all predicted non-null values), replay and safety metrics, workflow and provider timing, and usage. Nonpredictions are included as misses in the support denominators. Offline runs report unknown billed cost because they use a shared deterministic extractor. Provider time in benchmark mode measures actual adapter calls, including retries and repairs. Reported cost requires configured USD rates and usage for every attempt.

For the authorized real comparison, configure `LEADPILOT_LLM_API_KEY` and `LEADPILOT_LLM_MODEL` locally (and optionally `LEADPILOT_LLM_PROVIDER=mistral` instead of default `openai`), with optional input and output USD rates per million tokens. Run:

```text
uv run --locked python -m app.evaluate --mode benchmark --variants A B --split dev --out artifacts/benchmark-dev
uv run --locked python -m app.evaluate --mode benchmark --variants A B --split heldout --out artifacts/heldout
```

The real comparison uses the configured Chat Completions extraction provider (`openai` or `mistral`) only within the isolated evaluator. Message delivery and calendar remain simulated. If credentials or billing budget are missing, the command fails explicitly. No actual model inference, billed cost, or real prompt-quality differences were measured in the offline run.

## Observed results and corrective rerun

| Run | Unique leads | Classification | Hot recall | Exact routing with effects | Field accuracy |
|---|---:|---:|---:|---:|---:|
| Original development, both variants | 16 | 15/16 | 5/6 | 15/16 | 111/112 |
| Original held-out, both variants | 14 | 14/14 | 5/5 | 14/14 | 98/98 |
| Corrected development, both variants | 16 | 16/16 | 6/6 | 16/16 | 112/112 |
| Corrected held-out, both variants | 14 | 14/14 | 5/5 | 14/14 | 98/98 |

The original development miss was H03, which expected Hot and Offer but produced Warm and Clarify. The phrase “We plan to buy an integration to unify supplier updates” provided explicit purchase intent. The need recognizer omitted the planned-purchase phrasing, losing the need and fit points. The correction extends it to explicit planned or intended purchases and tests the supported need and intent. The original results remain in `artifacts/offline` and `artifacts/offline-heldout`. The rerun results are in `artifacts/phase07-rerun/dev` and `artifacts/phase07-rerun/heldout`. Labels and checksums stayed unchanged. The held-out set was already observed before the correction, so the second held-out run is a regression result.

The corrected runs observed no opt-out breaches, all three duplicate cases correct and all three sensitive cases requiring handover correctly routed. Prompt A was selected for the offline run after safety and classification ties, using measured local p95 timing. The deterministic provider treats both prompt variants alike. A separate selection must be frozen using real development predictions before a real held-out evaluation.

Packaged reports: [original development](evidence/evaluation/original-dev/report.md), [original held-out](evidence/evaluation/original-heldout/report.md), [corrected development](evidence/evaluation/corrected-dev/report.md), [corrected held-out](evidence/evaluation/corrected-heldout/report.md), and [final development gate](evidence/evaluation/final-dev/report.md). Each directory includes its companion JSON.
