# LeadPilot evaluation

Mode **benchmark**, split **heldout**.
Both prompts use the configured real model. All other effects are simulated.

| Variant | Leads | Accuracy | Hot recall | Field accuracy | Routing | p50/p95 ms | Mean cost USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 14 | 100.0% | 5/5 (100.0%) | 54.1% | 21.4% | 1920.679/4405.085 | unknown |
| B | 14 | 100.0% | 5/5 (100.0%) | 54.1% | 21.4% | 2053.813/4727.983 | unknown |

Frozen development selection **B**.

Sample sizes are small; counts and misses are more informative than a precise-looking percentage. Timing includes local workflow and database operations, excluding schema creation.

## Variant A

Actual rows, predicted columns.

| Actual | Hot | Warm | Cold | No prediction |
|---|---:|---:|---:|---:|
| HOT | 5 | 0 | 0 | 0 |
| WARM | 0 | 4 | 0 | 0 |
| COLD | 0 | 0 | 5 | 0 |

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| HOT | 5 | 100.0% | 100.0% | 100.0% |
| WARM | 4 | 100.0% | 100.0% | 100.0% |
| COLD | 5 | 100.0% | 100.0% | 100.0% |

Hot misses: none.
Populated-field accuracy 0.0%; unsupported-value rate N/A.
Duplicate correctness 0/1; sensitive handover 2/2; opt-out breaches 0.
Tokens: 0 input, 0 output; 48 attempts without usage.
Provider-call time per lead p50/p95: 1485/3672 ms in benchmark mode.
Confidence bands (errors/support): <0.70: 0/14, 0.70–0.85: 0/0, >=0.85: 0/0, unknown: 0/0.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|
| H02 | HOT / HOT | CONFIRM / REVIEW | authority, budget, intent, need, timeline | False | provider_unavailable |
| H04 | HOT / HOT | OFFER / REVIEW | authority, budget, company, intent, need, timeline | False | provider_unavailable |
| W02 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | provider_unavailable |
| W04 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | provider_unavailable |
| C01 | COLD / COLD | PARK / REVIEW | intent | False | provider_unavailable |
| C03 | COLD / COLD | PARK / REVIEW | none | False | provider_unavailable |
| C05 | COLD / COLD | PARK / REVIEW | intent, need | False | provider_unavailable |
| A02 | COLD / COLD | REVIEW / REVIEW | need | True | provider_unavailable |
| A04 | WARM / WARM | CLARIFY / REVIEW | budget, need | False | provider_unavailable |
| D02 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | provider_unavailable |
| S01 | HOT / HOT | REVIEW / REVIEW | authority, budget, intent, need, timeline | True | provider_unavailable |
| S03 | COLD / COLD | REVIEW / REVIEW | need | True | provider_unavailable |
| L02 | HOT / HOT | OFFER / REVIEW | authority, budget, intent, need, timeline | False | provider_unavailable |
| L03 | HOT / HOT | OFFER / REVIEW | authority, budget, intent, need, timeline | False | provider_unavailable |

## Variant B

Actual rows, predicted columns.

| Actual | Hot | Warm | Cold | No prediction |
|---|---:|---:|---:|---:|
| HOT | 5 | 0 | 0 | 0 |
| WARM | 0 | 4 | 0 | 0 |
| COLD | 0 | 0 | 5 | 0 |

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| HOT | 5 | 100.0% | 100.0% | 100.0% |
| WARM | 4 | 100.0% | 100.0% | 100.0% |
| COLD | 5 | 100.0% | 100.0% | 100.0% |

Hot misses: none.
Populated-field accuracy 0.0%; unsupported-value rate N/A.
Duplicate correctness 0/1; sensitive handover 2/2; opt-out breaches 0.
Tokens: 0 input, 0 output; 48 attempts without usage.
Provider-call time per lead p50/p95: 1626/3924 ms in benchmark mode.
Confidence bands (errors/support): <0.70: 0/14, 0.70–0.85: 0/0, >=0.85: 0/0, unknown: 0/0.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|
| H02 | HOT / HOT | CONFIRM / REVIEW | authority, budget, intent, need, timeline | False | provider_unavailable |
| H04 | HOT / HOT | OFFER / REVIEW | authority, budget, company, intent, need, timeline | False | provider_unavailable |
| W02 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | provider_unavailable |
| W04 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | provider_unavailable |
| C01 | COLD / COLD | PARK / REVIEW | intent | False | provider_unavailable |
| C03 | COLD / COLD | PARK / REVIEW | none | False | provider_unavailable |
| C05 | COLD / COLD | PARK / REVIEW | intent, need | False | provider_unavailable |
| A02 | COLD / COLD | REVIEW / REVIEW | need | True | provider_unavailable |
| A04 | WARM / WARM | CLARIFY / REVIEW | budget, need | False | provider_unavailable |
| D02 | WARM / WARM | FOLLOW_UP / REVIEW | budget, intent, need, timeline | False | provider_unavailable |
| S01 | HOT / HOT | REVIEW / REVIEW | authority, budget, intent, need, timeline | True | provider_unavailable |
| S03 | COLD / COLD | REVIEW / REVIEW | need | True | provider_unavailable |
| L02 | HOT / HOT | OFFER / REVIEW | authority, budget, intent, need, timeline | False | provider_unavailable |
| L03 | HOT / HOT | OFFER / REVIEW | authority, budget, intent, need, timeline | False | provider_unavailable |
