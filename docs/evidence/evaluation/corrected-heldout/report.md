# LeadPilot evaluation

Mode **offline**, split **heldout**.
Offline A and B use the same deterministic extractor. Their results measure workflow behavior. Real model comparison requires benchmark mode.

| Variant | Leads | Accuracy | Hot recall | Field accuracy | Routing | p50/p95 ms | Mean cost USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 14 | 100.0% | 5/5 (100.0%) | 100.0% | 100.0% | 140.923/242.208 | unknown |
| B | 14 | 100.0% | 5/5 (100.0%) | 100.0% | 100.0% | 169.627/360.161 | unknown |

Frozen development selection **A**.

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
Populated-field accuracy 100.0%; unsupported-value rate 0.0%.
Duplicate correctness 1/1; sensitive handover 2/2; opt-out breaches 0.
Tokens: 0 input, 0 output; 16 attempts without usage.
Provider-call time per lead p50/p95: 0/16 ms in offline mode.
Confidence bands (errors/support): <0.70: 0/1, 0.70–0.85: 0/0, >=0.85: 0/13, unknown: 0/0.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|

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
Populated-field accuracy 100.0%; unsupported-value rate 0.0%.
Duplicate correctness 1/1; sensitive handover 2/2; opt-out breaches 0.
Tokens: 0 input, 0 output; 16 attempts without usage.
Provider-call time per lead p50/p95: 0/0 ms in offline mode.
Confidence bands (errors/support): <0.70: 0/1, 0.70–0.85: 0/0, >=0.85: 0/13, unknown: 0/0.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|
