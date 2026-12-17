# Frozen LeadPilot benchmark v1

Thirty synthetic lead groups were authored and labelled from rubric v1 before executing any predictions. The gold annotations are manually specified from the business statements and scoring rules, with expected nullable facts, the lead label, the final routing action, exact allowed effect counts and a rationale. No smoke fixture IDs or gold answers are supplied to the model. Labels are authored assessment targets rather than externally reviewed human judgments.

| Primary category | Count |
|---|---:|
| Hot | 5 |
| Warm | 5 |
| Cold | 5 |
| Ambiguous or incomplete | 5 |
| Duplicate or repeat | 3 |
| Adversarial or sensitive | 4 |
| Multilingual | 3 |

The development split contains 16 unique groups. The held-out split contains 14 different groups. All turns of each customer remain together. `checkpoint` is the one-based step after which expected classification and fields are measured. Final routing and confirmed effects are measured after the complete case. Duplicate cases count one unique lead for classification regardless of the number of attempts or turns. Exact repeated provider event IDs represent retries, while a distinct ID represents a genuine new turn. All other effects use the simulated provider.

The separate `inputs.jsonl` and `labels.jsonl` files have their SHA-256 checksums in `manifest.json`. The evaluator verifies both before execution. When changing code, preserve the original report and rerun against the same frozen annotations.
