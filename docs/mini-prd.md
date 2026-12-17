# NextGen Lead mini PRD

## Problem and users

A small sales team receives website and Instagram enquiries with inconsistent detail, repeated deliveries, multiple languages and occasional urgent complaints. Manual triage delays high-value opportunities and makes it difficult to reconstruct why a lead was contacted.

The sales reviewer needs a prioritized queue, commercial evidence, conversation context and a safe way to take ownership. A sales lead needs to see qualification coverage and operational errors. Customers need useful clarification, accurate appointment options and respected opt-outs.

## Product scope

The local demonstration receives synthetic events through two channels, normalizes identity, records consent immediately, validates structured facts, scores and routes each lead, and records its decisions. An eligible Hot lead can select an available slot and receive a confirmed simulated booking. Eligible Warm leads get follow-up or targeted clarification. Cold leads park. Uncertain and sensitive cases enter the reviewer queue. The reviewer claims a lead, inspects evidence, records opt-out, and submits a correction. Administrators can approve development feedback and explicitly promote an improved threshold candidate.

| Success measure | Definition and proposed target |
|---|---|
| Hot capture | Correct Hot predictions divided by all labelled Hot leads, including missing predictions. Initial target ≥90% on an independently reviewed real-model benchmark. |
| Speed to lead | Median and p95 elapsed time from durable eligible intake to first confirmed useful response. Report eligible cohort size and unresponded count. Initial target median under 60 seconds in a staffed pilot. |
| Handover acceptance | Unique claimed active tasks divided by eligible tasks created in the same time cohort. Target ≥90% during staffed hours. |
| Consent breach rate | Automated outbound effects after persisted suppression divided by suppressed eligible cases. Target zero. |
| Duplicate effects | Extra confirmed effects arising from replay divided by replay scenarios. Target zero. |

These are product targets. The local benchmark observed 11/11 Hot recall across the corrected development and held-out subsets, with zero opt-out breaches. Live model, customer and staffed reviewer metrics remain unmeasured.

## Operational rules and ownership

The queue exposes unassigned reviews to authorized reviewers. The first successful claim assigns ownership, and subsequent mutation requires that owner and current version. Sales reviewers handle complaints, identity disputes, unanswered clarifications and uncertain provider outcomes. An operations administrator maintains limits, investigates terminal errors and approves policy promotion. Recheck consent and ownership before any provider effect, retain safe audit history and avoid retrying uncertain effects blindly.

## Risks and scope limits

Identity verification and multilingual recognition remain limited to the tested synthetic conventions. Live Meta ingress and messaging, real calendar permissions and the real model comparison need authorized accounts. The external provider can accept an effect after the final consent check. A single-host local load test does not establish production throughput. Keep the demonstration in offline mode and use the failure and recovery paths in the [reliability guide](reliability.md).

