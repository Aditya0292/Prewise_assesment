# Consent, privacy and action controls

The webhook writes the message, deterministic safety signals, opt-out, and any required review in one transaction. Opt-out applies to the lead across linked identities. An explicit opt-out cancels pending effects and leaves the intake job available for independent qualification. A complaint or human request can open an internal review even when consent blocks all automated contact. Repeated messages update one active review. A claim assigns human ownership and cancels pending effects.

The detector covers common English, Hindi, Marathi and Romanized phrases, including selected negations and quotations. Ambiguous stop language opens review. The original message is retained for authorized qualification. Neither the detector nor a model flag changes a lead score. Model risk flags can request review. Persisted consent changes only through the deterministic intake or authorized opt-out route.

## Reviewer access

Local reviewer authentication uses a bearer token mapped to a reviewer UUID on the server. `LEADPILOT_REVIEWER_TOKENS` is a JSON object in the local environment. Use distinct tokens for the simulator and each reviewer. Requests must originate on loopback.

| Endpoint | Scope |
|---|---|
| `GET /reviewer/reviews` | Unassigned and owned active reviews, with reason codes and no conversation content |
| `POST /reviewer/reviews/{review_id}/claim` | Unassigned or owned review on an unassigned or owned lead |
| `GET /reviewer/leads` | Owned leads |
| `GET /reviewer/leads/{lead_id}` | Owned lead and up to 50 escaped message bodies |
| `POST /reviewer/leads/{lead_id}/opt-out` | Owned lead |
| `GET /reviewer/leads/{lead_id}/audit` | Owned lead, with allowlisted activity kinds and timestamps |

POST requests take a JSON body with integer `expected_version`. Stale writes return 409. Wrong-owner access returns the same 404 as a missing record. The authorized lead detail contains private conversation text. Audit exports omit raw messages, contacts, arbitrary metadata and credentials. Application database failures log a fixed error code and correlation ID. Configure database and infrastructure logging separately before hosting private data.

## Limits and dispatch

- `LEADPILOT_INTAKE_RATE_LIMIT` and `LEADPILOT_INTAKE_RATE_WINDOW_SECONDS` default to 120 authenticated attempts per source per 60-second fixed window. Valid-token retries and malformed bodies also consume an attempt. A 429 response includes `Retry-After`.
- Policy v1 allows six automated messages per lead in a rolling 24-hour window, including replies and across linked channels. It permits one unsolicited reminder in that window, one outbound message per decision and two clarification questions per qualification. A blocked action marked as needed for service opens internal review.
- The effect gate reads current consent, ownership, identity, review state and decision version under the lead lock. It selects the approved template and reserves quota atomically. `LEADPILOT_AUTOMATION_PAUSED=true` blocks effect authorization across leads for that configured process. Use the same setting on API and worker processes. Reservations count against quota when created and expire as authorizations after the rolling window.
- The [outbox worker](delivery.md) uses the effect gate before dispatch and fences acknowledgements by lease token. If the provider accepts an effect during a consent change, reconciliation preserves the actual receipt and withholds further contact.

The retention assumption is 30 days for restricted conversations and 90 days for redacted audit metadata. Suppression needs a separately retained minimal identifier so conversation deletion cannot silently restore contact eligibility. Automated deletion and provider-side retention verification are pending.

## Threat-to-test mapping

All listed Phase 03 cases run in [test_p03_security.py](../tests/test_p03_security.py).

| Threat | Test |
|---|---|
| Direct opt-out, negated or quoted language, multilingual escalation, manipulation | `test_safety_signals` and `test_policy_blocks_untrusted_effects` |
| Opt-out arrives through a linked channel while a Hot offer is queued, or a model suggests permission | `test_cross_channel_opt_out_cancels_queued_hot_outreach` |
| Model timeout delays a human request or a product name changes a score | `test_urgent_review_commits_before_simulated_model_timeout` |
| Reviewer impersonation, wrong-owner access, double claim, stale writes and private data disclosure | `test_reviewer_scope_takeover_and_redacted_audit` |
| Concurrent reservations, cross-channel message caps and clock rollover | `test_atomic_reservation_under_concurrent_attempts` and `test_six_message_cap_is_shared_and_rolls_over` |
| Excess reminders, repeated questions or intake rate exhaustion | `test_reminder_limit_can_open_service_review`, `test_clarification_questions_accumulate_per_qualification` and `test_ingress_rate_is_configurable_and_resets` |
| A provider accepts a booking during a consent change or a worker recovers an ambiguous dispatch | [Phase 06 integration tests](../tests/test_p06_actions.py) |
