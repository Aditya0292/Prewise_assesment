# NextGen Lead design decisions

## Scoring and outreach

- Use the synthetic catalogue of websites, business software, ERP, AI automation and integrations. Apply the internal INR 50,000 planning floor. Foreign or unknown currency stays ambiguous without a configured conversion policy. Missing budget stays unknown, and a budget ceiling never becomes a lower bound.
- Score need, budget, intent, timeline, authority and fit out of 100. Hot begins at 75, Warm at 40 and Cold at 0. Preserve raw points and label before a documented Cold override for clear non-buying or out-of-scope intent. Keep consent and safety independent of score.
- Begin evidence confidence at 1.00 and deduct the versioned penalties in `contracts/policy.json`, clamped to 0–1. Exhausted validation uses 0 with provisional scoring and review. Review below 0.70. At 0.70–0.85 (exclusive upper bound), or when key information is missing, consider clarification before ordinary routing. High-confidence Cold leads with a plausible purchase and missing decision-critical facts may clarify. Clear non-buyers park. An eligible Warm lead with need, budget and timeline known can receive a follow-up with authority unknown. An eligible Hot lead with sufficient evidence enters booking.
- Allow one outbound message per decision, six automated messages per lead per rolling 24 hours including replies, one unsolicited reminder in that window, and up to two focused clarification questions in one message per qualification. Enforce the rolling limits across linked channels. Use one 24-hour clarification timer. On expiry rescore known facts and review unresolved uncertainty, completing the clarification cycle without another automatic clarification. Cancel stale timers when a reply arrives.
- Persist suppression immediately. A human request, complaint, legal threat or abuse independently opens internal review. Suppression alone produces no review. Pause, unresolved identity conflicts, human ownership, manipulation, unsafe recipients, exhausted retries, low confidence and exhausted quota block automation. Escalate blockers needing follow-up. Terminal lead states in the policy end the current automated cycle. Later activity can start a new eligible cycle, with existing suppression and human ownership retained until authorized changes.

## Deployment and success measures

| Mode | Dependencies and evidence |
|---|---|
| Offline | Local PostgreSQL and synthetic website, Instagram, model, calendar and delivery adapters. Run tests and demo without provider credentials. |
| Benchmark | Locally configured model credential and authorized usage. Frozen synthetic inputs with simulated delivery and calendar. Compare both variants on identical inputs and report actual usage and known rates. |
| Sandbox | Explicit enablement, approved test destinations and locally configured credentials for each enabled provider. Optional hosted PostgreSQL and trace export need separate configuration and authorization. Provider permissions and evidence remain pending. |

Sales reviewers own sensitive conversations and uncertain delivery. A sales lead monitors Hot recall (correctly identified Hot divided by all labelled Hot leads), speed-to-lead (median elapsed time from durable eligible intake to first confirmed qualifying response, with sample count and nonresponses), and handover acceptance (claimed tasks divided by eligible created tasks in the same cohort). Establish performance targets after collecting the first comparable runs.

Retention planning assumption is 30 days for restricted synthetic conversations and 90 days for redacted audit metadata. Confirm deletion, outstanding review and suppression retention rules before live use. Keep minimal suppression identifiers long enough to honor opt-out even when conversation content expires.

## Risk register

| Owner | Trigger | Recovery or containment |
|---|---|---|
| Intake engineer | Identity conflict or replay with changed content | Preserve evidence, hold automation and send scoped conflict for review |
| Operations reviewer | Opt-out arrives during dispatch | Commit shared suppression, cancel pending work and reconcile in-flight effects |
| Qualification engineer | Model failure, malformed data or unsupported claim | Apply bounded attempts, record a provisional score and route to review |
| Worker operator | Timeout, expired lease or missing provider receipt | Check outcome by idempotency key and move unresolved effects to review |
| Sales reviewer | Slot is stale, unavailable or ambiguous | Refresh verified availability or hand off. Confirm only recorded bookings |
| Evaluation owner | Sparse classes, label leakage or missing model authorization | Freeze labels and group splits, report support, and leave real comparison pending until authorized |
| Project owner | No confirmed receipt time, sandbox access or recording authorization | Track the outstanding dependency. Continue the reproducible local deliverables |
