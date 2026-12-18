# Submission checklist

| Required item | Status | Material |
|---|---|---|
| 1. Public repository and meaningful commit history | Ready ([GitHub](https://github.com/Aditya0292/Prewise_assesment)) | [README](../README.md), [build log](build-log.md) |
| 2. Workflow diagram with handover and failures | Ready | [Architecture](architecture.md) |
| 3. Versioned prompts, schema and design notes | Ready | [A](../prompts/v1/A.txt), [B](../prompts/v1/B.txt), [repair](../prompts/v1/repair.txt), [schema](../prompts/v1/qualification.schema.json), [qualification](qualification.md) |
| 4. Scoring rubric | Ready | [Scoring](scoring-rubric.md) |
| 5. Evaluation report | Offline + real `dev` A/B benchmark (`z-ai/glm-5.3:free`, Variant B selected); `heldout` hit free-tier `429` rate limit | [Evaluation](evaluation.md), [offline held-out](evidence/evaluation/corrected-heldout/report.md), [real dev MD](evidence/evaluation/benchmark-dev/report.md), [real dev JSON](evidence/evaluation/benchmark-dev/report.json), [real held-out MD](evidence/evaluation/benchmark-heldout/report.md), [data](../benchmark/README.md) |
| 6. Mini PRD | Ready | [PRD](mini-prd.md) |
| 7. Recorded demo | Ready ([Demo video](https://drive.google.com/file/d/1uwSMsIWQYKGIzq-qgBpmxg6JoeUjDqFo/view?usp=sharing)) | [4:40 script](demo.md), [synthetic inputs](../examples/demo.jsonl) |
| 8. Reflection | Ready | [Reflection](reflection.md) |

Public repository URL: https://github.com/Aditya0292/Prewise_assesment. Accessible video URL: https://drive.google.com/file/d/1uwSMsIWQYKGIzq-qgBpmxg6JoeUjDqFo/view?usp=sharing.

## Evidence by rubric requirement

| ID | Evidence or gap |
|---|---|
| R01 | [Architecture](architecture.md), [independent scenario observations](evidence/independent-smoke.jsonl), [demo paths](demo.md) |
| R02 | [Qualification](qualification.md), [routing](routing.md), [scoring](scoring-rubric.md) |
| R03 | [Evaluation](evaluation.md), frozen offline A/B reports, real OpenRouter `dev` A/B report (`B` selected), real `heldout` hit free-tier `429` |
| R04 | [Delivery](delivery.md), [reliability](reliability.md), [fault matrix](evidence/reliability/fault-matrix.json) |
| R05 | [Security](security.md), [fault matrix](evidence/reliability/fault-matrix.json) |
| R06 | [PRD](mini-prd.md), [decisions](decisions.md) |
| R07 | Local reproducibility, [walkthrough and AI disclosure](walkthrough.md), [GitHub repo](https://github.com/Aditya0292/Prewise_assesment), [demo video](https://drive.google.com/file/d/1uwSMsIWQYKGIzq-qgBpmxg6JoeUjDqFo/view?usp=sharing) ready |
| B01 | Live messaging sandbox receipt pending |
| B02 | [Local redacted traces](evidence/phase08-delivery-trace.jsonl), 6 allowlisted stage runs verified in LangSmith project `leadpilot-assessment` |
| B03 | [Qualification](qualification.md), [multilingual tests](../tests/test_p04_qualification.py), [evaluation](evaluation.md) |
| B04 | [Dashboard screenshot](evidence/phase08-dashboard.png), [reviewer workflow](bonus.md) |
| B05 | [Feedback workflow](bonus.md), [tests](../tests/test_p08_bonus.py) |

The archive includes synthetic evidence and source needed for local verification. The private assessment kit is excluded. Run the documented verification command on a disposable test database, review the pending items, and confirm accessibility of the public links before sending them to the evaluator. The actual receipt time and deadline have not been established in this workspace.
