# Thirty-minute technical walkthrough

| Time | Topic | Evidence |
|---|---|---|
| 0–4 min | Problem, customer/reviewer experience and product measures | [Mini PRD](mini-prd.md) |
| 4–9 min | Intake, identity and database transactions | [Architecture](architecture.md), `app/intake.py` |
| 9–14 min | Model boundary, score, confidence and routing | [Rubric](scoring-rubric.md), `app/qualification/`, `app/decisions/` |
| 14–20 min | Live local replay of Hot booking and adversarial cases | [Demo](demo.md) |
| 20–24 min | Consent, reviewer takeover and uncertain delivery | [Security](security.md), [Reliability](reliability.md) |
| 24–28 min | Original evaluation failure, correction and limitations | [Evaluation](evaluation.md) |
| 28–30 min | Questions and next steps | [Reflection](reflection.md) |

## Questions to rehearse

1. **What makes two webhook requests the same?** The unique source/event key identifies a delivery. The matching canonical fingerprint returns the prior receipt. A different fingerprint creates a conflict. See `app/intake.py`.
2. **How can two channels share a lead?** The simulator supplies verified keys from a trusted registry. Claimed contacts alone never authorize a merge. See `app/identity.py`.
3. **Why validate a real quote?** A cited amount can still have wrong units or bounds. Independent parsers reject unsupported values. See `app/qualification/numbers.py` and `evidence.py`.
4. **Can a Hot lead receive zero messages?** Score measures commercial evidence. Consent, ownership and active review separately control action eligibility. See `app/decisions/routing.py`.
5. **What happens if the model fails three times?** The durable attempt journal records the failure, creates review and produces a provisional assessment at zero confidence. See `app/qualification/worker.py`.
6. **How is a provider acceptance recovered after a crash?** The worker uses a semantic action key, a start marker and the provider lookup. Unresolved cases go to review. See `app/effects/worker.py`.
7. **How is a meeting protected from double booking?** The provider rechecks availability and PostgreSQL claims the slot before creation, with confirmation only after receipt. See `app/effects/store.py`.
8. **What is the remaining consent race?** Opt-out can arrive after the last committed permission check and before provider acceptance. Record the receipt and suppress future work. See [delivery](delivery.md).
9. **Why did H03 fail initially?** Planned purchase intent was recognized, but a need was missed. The original reports remain and the corrected run retained the labels. See [evaluation](evaluation.md).
10. **How can feedback change the rubric?** Approved corrections become development regressions; a candidate comparison and explicit administrator promotion are needed. Older decisions and policy versions remain. See `app/feedback.py`.

## Five decisions to defend

- Database outbox plus lease fencing.
- Deterministic scoring with separate evidence confidence and consent.
- Verified identity keys independent of event replay keys.
- Bounded repair and conservative fallback.
- Frozen evaluation and controlled feedback promotion.

The implementation and evidence were prepared with AI coding assistance. Before the interview, personally verify setup and the demonstrated paths, read the scorer and worker transactions, and explain the original H03 failure in your own words. Human review of the candidate's walkthrough and a recorded video are pending. No live-model performance or provider success is claimed.
