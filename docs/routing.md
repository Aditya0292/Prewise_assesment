# Scoring and conversation routing

The offline [conversation command](../README.md#conversation-workflow) runs one LangGraph workflow. It first checks PostgreSQL for a due clarification timer or a completed qualification awaiting a decision. If it needs a qualification, it uses the Phase 04 worker and evaluates the durable result. Postgres holds the business state, so another worker can resume without a LangGraph checkpoint or a repeated model call. The graph disables trace export during invocation. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)

## Scoring and confidence

The v1 rubric scores need out of 20, budget out of 20, intent out of 20, timeline out of 15, authority out of 15, and fit out of 10. Hot starts at 75 and Warm at 40. Each component keeps its supporting turn and quote when available. The decision stores the raw score and label, any Cold override for clear non-buying or out-of-catalogue intent, and the final label. Missing facts contribute zero. Budget ranges use their supported lower bound, and unrecognized currencies receive ambiguous-budget points only when the customer states an amount. Timeline ranges use the latest supported day, so a 20–40 day range receives the 31–90 day score.

Evidence confidence starts at 1.00 for a validated result. The v1 penalties cover material contradictions, unsupported claims observed during validation, ambiguous intent and uncertain language. Missing evidence alone does not reduce confidence. Failed qualification gets zero confidence and a provisional score from any usable scoped and previously validated evidence. The v1 heuristic is uncalibrated. It can miss a Hot lead who describes a real buying deadline indirectly or in unfamiliar language, because unsupported timing contributes zero. The workflow can ask about the missing timeline or route the uncertainty to a reviewer.

## State, permission and deadlines

- Consent stays on the lead's separate consent record. A Hot decision can be suppressed, sent to human review or eligible to queue a booking offer. Ownership, active reviews, trust, pause, confidence and available quota are checked while committing. An older inbound version can leave a historical assessment. It cannot change current facts or queue an effect.
- Decisions record the validated state path. A Warm lead stays `SCORED` when a follow-up is queued. `FOLLOW_UP_SENT` and `BOOKED` require a confirmation transition. An automated turn cannot exit `HUMAN_REVIEW` or reopen `CLOSED`. A pending booking does not queue another offer for an ordinary subsequent reply. The [delivery worker](delivery.md) handles slot selection and confirmations.
- Eligible incomplete leads receive an intent with one or two questions. Text comes from fixed English, Hindi, Marathi, Hinglish or Roman Marathi templates. Unknown or mixed languages use the English template. The workflow consults previous clarification fields before asking again.
- `LEADPILOT_CLARIFICATION_NO_REPLY_HOURS` defaults to 24 hours. A queued clarification has a provisional deadline. Its confirmed delivery starts the full no-reply window. A reply cancels the timer and any pending intent that has yet to begin delivery. On expiry the worker rechecks controls and quota, scores known facts once, and reviews unresolved uncertainty without queuing another question.
- Action intents contain the approved template, scoped channel identity and semantic action key. The delivery worker checks permissions and reserves quota at dispatch.

## Observed offline routing

These outcomes came from the PostgreSQL [routing matrix tests](../tests/test_p05_decisions.py). Points are listed in rubric order as need, budget, intent, timeline, authority and fit.

| Synthetic enquiry | Points | Total and label | Confidence | State | Action |
|---|---|---|---:|---|---|
| Owner buying an inventory ERP with ₹2 lakh and a 20-day timeline | 20 / 20 / 20 / 15 / 15 / 10 | 100 Hot | 1.00 | Booking | Offer intent |
| Same enquiry with a request for a human | 20 / 20 / 20 / 15 / 15 / 10 | 100 Hot | 1.00 | Human review | Review |
| Same enquiry with opt-out | 20 / 20 / 20 / 15 / 15 / 10 | 100 Hot, provisional | 0.00 | Parked | Suppress |
| Website buyer with no budget or start date | 20 / 0 / 20 / 0 / 0 / 10 | 50 Warm | 1.00 | Awaiting reply | Clarify budget and timeline |
| Website buyer with ₹30,000 and a 40-day timeline | 20 / 0 / 20 / 8 / 0 / 10 | 58 Warm | 1.00 | Scored | Follow-up intent |
| Enquiry for free lessons only | 0 / 0 / 0 / 0 / 0 / 0 | 0 Cold | 1.00 | Parked | Park |
| Hot enquiry from an unverified destination | 20 / 20 / 20 / 15 / 15 / 10 | 100 Hot | 1.00 | Human review | Review |
| Hot enquiry with contradictory budget statements | 20 / 0 / 20 / 15 / 15 / 10 | 80 Hot | 0.60 | Human review | Review |
