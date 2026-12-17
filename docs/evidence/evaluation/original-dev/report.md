# LeadPilot evaluation

Mode **offline**, split **dev**.
Offline A and B use the same deterministic extractor. Their results measure workflow behavior. Real model comparison requires benchmark mode.

| Variant | Leads | Accuracy | Hot recall | Field accuracy | Routing | p50/p95 ms | Mean cost USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 16 | 93.8% | 5/6 (83.3%) | 99.1% | 93.8% | 76.437/177.554 | unknown |
| B | 16 | 93.8% | 5/6 (83.3%) | 99.1% | 93.8% | 125.81/210.302 | unknown |

Frozen development selection **A**.

Sample sizes are small; counts and misses are more informative than a precise-looking percentage. Timing includes local workflow and database operations, excluding schema creation.

## Variant A

Actual rows, predicted columns.

| Actual | Hot | Warm | Cold | No prediction |
|---|---:|---:|---:|---:|
| HOT | 5 | 1 | 0 | 0 |
| WARM | 0 | 7 | 0 | 0 |
| COLD | 0 | 0 | 3 | 0 |

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| HOT | 6 | 100.0% | 83.3% | 90.9% |
| WARM | 7 | 87.5% | 100.0% | 93.3% |
| COLD | 3 | 100.0% | 100.0% | 100.0% |

Hot misses: H03.
Populated-field accuracy 98.2%; unsupported-value rate 0.0%.
Duplicate correctness 2/2; sensitive handover 1/1; opt-out breaches 0.
Tokens: 0 input, 0 output; 16 attempts without usage.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|
| H03 | HOT / WARM | OFFER / CLARIFY | need | True | Compare observed facts, classification and routing |

## Variant B

Actual rows, predicted columns.

| Actual | Hot | Warm | Cold | No prediction |
|---|---:|---:|---:|---:|
| HOT | 5 | 1 | 0 | 0 |
| WARM | 0 | 7 | 0 | 0 |
| COLD | 0 | 0 | 3 | 0 |

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| HOT | 6 | 100.0% | 83.3% | 90.9% |
| WARM | 7 | 87.5% | 100.0% | 93.3% |
| COLD | 3 | 100.0% | 100.0% | 100.0% |

Hot misses: H03.
Populated-field accuracy 98.2%; unsupported-value rate 0.0%.
Duplicate correctness 2/2; sensitive handover 1/1; opt-out breaches 0.
Tokens: 0 input, 0 output; 16 attempts without usage.

| Failure | Expected / actual label | Expected / actual action | Field mismatches | Effect match | Diagnostic |
|---|---|---|---|---|---|
| H03 | HOT / WARM | OFFER / CLARIFY | need | True | Compare observed facts, classification and routing |
