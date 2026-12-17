# LeadPilot evaluation

Mode **offline**, split **dev**.
Offline A and B use the same deterministic extractor. Their results measure workflow behavior. Real model comparison requires benchmark mode.

| Variant | Leads | Accuracy | Hot recall | Field accuracy | Routing | p50/p95 ms | Mean cost USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 16 | 100.0% | 6/6 (100.0%) | 100.0% | 100.0% | 138.737/204.142 | unknown |
| B | 16 | 100.0% | 6/6 (100.0%) | 100.0% | 100.0% | 137.172/263.355 | unknown |

Frozen development selection **A**.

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
Populated-field accuracy 100.0%; unsupported-value rate 0.0%.
Duplicate correctness 2/2; sensitive handover 1/1; opt-out breaches 0.
Tokens: 0 input, 0 output; 16 attempts without usage.
Provider-call time per lead p50/p95: 0/15 ms in offline mode.
Confidence bands (errors/support): <0.70: 0/1, 0.70–0.85: 0/0, >=0.85: 0/15, unknown: 0/0.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|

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
Populated-field accuracy 100.0%; unsupported-value rate 0.0%.
Duplicate correctness 2/2; sensitive handover 1/1; opt-out breaches 0.
Tokens: 0 input, 0 output; 16 attempts without usage.
Provider-call time per lead p50/p95: 0/15 ms in offline mode.
Confidence bands (errors/support): <0.70: 0/1, 0.70–0.85: 0/0, >=0.85: 0/15, unknown: 0/0.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|
