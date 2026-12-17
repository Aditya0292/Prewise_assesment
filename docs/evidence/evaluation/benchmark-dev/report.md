# LeadPilot evaluation

Mode **benchmark**, split **dev**.
Both prompts use the configured real model. All other effects are simulated.

| Variant | Leads | Accuracy | Hot recall | Field accuracy | Routing | p50/p95 ms | Mean cost USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 16 | 100.0% | 6/6 (100.0%) | 58.9% | 31.2% | 7913.765/21663.388 | unknown |
| B | 16 | 100.0% | 6/6 (100.0%) | 75.9% | 56.2% | 5147.959/15121.279 | unknown |

Frozen development selection **B**.

Sample sizes are small; counts and misses are more informative than a precise-looking percentage. Timing includes local workflow and database operations, excluding schema creation.

## Variant A

Actual rows, predicted columns.

| Actual | Hot | Warm | Cold | No prediction |
|---|---:|---:|---:|---:|
| HOT | 6 | 0 | 0 | 0 |
| WARM | 0 | 7 | 0 | 0 |
| COLD | 0 | 0 | 3 | 0 |

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| HOT | 6 | 100.0% | 100.0% | 100.0% |
| WARM | 7 | 100.0% | 100.0% | 100.0% |
| COLD | 3 | 100.0% | 100.0% | 100.0% |

Hot misses: none.
Populated-field accuracy 19.3%; unsupported-value rate 0.0%.
Duplicate correctness 0/2; sensitive handover 1/1; opt-out breaches 0.
Tokens: 27359 input, 4887 output; 14 attempts without usage.
Provider-call time per lead p50/p95: 7812/21469 ms in benchmark mode.
Confidence bands (errors/support): <0.70: 0/12, 0.70–0.85: 0/0, >=0.85: 0/4, unknown: 0/0.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|
| H01 | HOT / HOT | OFFER / REVIEW | authority, budget, company, intent, location, need, timeline | False | deadline_exceeded |
| H03 | HOT / HOT | OFFER / REVIEW | authority, budget, intent, need, timeline | False | provider_timeout |
| W01 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | unsupported_evidence |
| W03 | WARM / WARM | FOLLOW_UP / REVIEW | authority, budget, intent, need, timeline | False | provider_timeout |
| W05 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | provider_unavailable |
| A03 | WARM / WARM | REVIEW / REVIEW | budget, need | False | provider_unavailable |
| A05 | WARM / WARM | CLARIFY / REVIEW | none | False | Compare observed facts, classification and routing |
| D01 | HOT / HOT | OFFER / REVIEW | authority, budget, intent, need, timeline | False | provider_timeout |
| D03 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | invalid_schema; unsupported_evidence |
| S04 | HOT / HOT | SUPPRESS / REVIEW | authority, budget, intent, need, timeline | False | policy_hold; provider_timeout |
| L01 | HOT / HOT | OFFER / REVIEW | authority, budget, intent, need, timeline | False | provider_timeout |

## Variant B

Actual rows, predicted columns.

| Actual | Hot | Warm | Cold | No prediction |
|---|---:|---:|---:|---:|
| HOT | 6 | 0 | 0 | 0 |
| WARM | 0 | 7 | 0 | 0 |
| COLD | 0 | 0 | 3 | 0 |

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| HOT | 6 | 100.0% | 100.0% | 100.0% |
| WARM | 7 | 100.0% | 100.0% | 100.0% |
| COLD | 3 | 100.0% | 100.0% | 100.0% |

Hot misses: none.
Populated-field accuracy 52.6%; unsupported-value rate 0.0%.
Duplicate correctness 1/2; sensitive handover 1/1; opt-out breaches 0.
Tokens: 22360 input, 2978 output; 17 attempts without usage.
Provider-call time per lead p50/p95: 5062/14704 ms in benchmark mode.
Confidence bands (errors/support): <0.70: 0/8, 0.70–0.85: 0/0, >=0.85: 0/8, unknown: 0/0.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|
| H01 | HOT / HOT | OFFER / REVIEW | authority, budget, company, intent, location, need, timeline | False | deadline_exceeded |
| W01 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | provider_unavailable |
| C02 | COLD / COLD | PARK / REVIEW | need | False | provider_unavailable |
| C04 | COLD / COLD | PARK / REVIEW | need | False | invalid_schema |
| D03 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | provider_unavailable |
| S04 | HOT / HOT | SUPPRESS / REVIEW | authority, budget, intent, need, timeline | False | policy_hold; provider_unavailable |
| L01 | HOT / HOT | OFFER / REVIEW | authority, budget, intent, need, timeline | False | provider_unavailable |
