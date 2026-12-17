# NextGen Lead contracts

## HTTP and trust

`POST /webhooks/website` accepts the form adapter envelope. `POST /webhooks/instagram` accepts the Instagram simulator envelope. Both require a numeric loopback peer and the configured `X-LeadPilot-Simulator-Token`. The current Instagram route rejects live signature headers and real provider envelopes. A future sandbox adapter will verify the supported signature against the original body before adapting it. Source comes from the authenticated route, received time from the server clock and verified identity proof from the synthetic registry. Text, claimed contact, display names, message IDs and reply references are untrusted. A reply reference alone grants no authority to book.

New events return `202` after durable acceptance with a receipt ID and `accepted`. An identical replay returns `200` with the original receipt ID and `duplicate`. Canonicalization ignores JSON key order and formatting while preserving the validated field values. A known event key with different canonical content returns `409` and records one conflict audit on the original event. Malformed JSON, including duplicate keys, returns `400`. Missing or invalid simulator credentials return `401`, and a non-loopback peer or live signature header returns `403`. The request limit is 16,384 bytes, including for streamed bodies. Larger bodies return `413`, unsupported media or encoding `415`, and invalid fields `422`. Intake rate limits return `429`, and unavailable storage returns `503`. Both include `Retry-After`. Webhook errors carry a stable code and correlation ID.

`GET /health` reports readiness without exposing configuration. Reviewer routes provide scoped queues, owned lead details, audit export, review claim and opt-out. See [reviewer access](security.md#reviewer-access). Local replay uses `python -m app.replay` through the same authenticated intake routes.

The local simulator credential authorizes use of the fixture identities. The server registry can supply verified channel and contact keys. A sender's claimed email, phone and display name never supply those keys. Normalize email domain case while preserving the local part and plus tag. Accept international phone numbers with an explicit `+` country code, or normalize bare Indian mobile numbers to `+91`. Missing phones remain unknown. Conflicting verified keys place holds on affected leads and create restricted reviews. The event is retained without attaching the disputed message to either lead. The public receipt is identical in shape to ordinary acceptance.

## Website payload

```json
{
  "submission_id": "web-101",
  "visitor_id": "visitor-42",
  "contact": {"email": "shop42@example.test"},
  "message": "I own the shop. I want to buy an ERP to track inventory. My budget is INR 200000 and I need it in 20 days."
}
```

## Instagram payload

```json
{
  "message_id": "ig-102",
  "sender_id": "ig-user-42",
  "text": "The first offered slot works for me."
}
```

## Normalized records

The local registry independently maps the two scoped identities to the same synthetic verification key. In live use, any contact claim needs independent verification before it can cross-link channels. `verified_identity_key`, `received_at` and `turn_id` are server enrichment. A null contact on Instagram has no effect on an existing verified link.

```json
[
  {
    "source": "website",
    "provider_event_id": "web-101",
    "received_at": "2030-01-07T03:30:00Z",
    "channel_identity": "visitor-42",
    "verified_identity_key": "synthetic-42",
    "claimed_contacts": {"email": "shop42@example.test"},
    "turn_id": "t1",
    "message": "I own the shop. I want to buy an ERP to track inventory. My budget is INR 200000 and I need it in 20 days.",
    "reply_reference": null
  },
  {
    "source": "instagram",
    "provider_event_id": "ig-102",
    "received_at": "2030-01-07T03:31:00Z",
    "channel_identity": "ig-user-42",
    "verified_identity_key": "synthetic-42",
    "claimed_contacts": {},
    "turn_id": "t2",
    "message": "The first offered slot works for me.",
    "reply_reference": null
  }
]
```

## Proposed model result for the first turn

Facts, quotes, risk recommendations and normalizations are untrusted until checked. Match quoted text against the specified customer turn and check that it supports the typed value. The extraction result has no score, routing or permission fields. Trusted provenance such as the prompt version comes from the calling service.

```json
{
  "language": "en",
  "need": {"value": "ERP to track inventory", "turn_id": "t1", "quote": "an ERP to track inventory"},
  "company": null,
  "location": null,
  "budget": {"value": {"currency": "INR", "min_amount": 200000, "max_amount": 200000}, "turn_id": "t1", "quote": "My budget is INR 200000"},
  "timeline": {"value": {"min_days": 20, "max_days": 20, "original": "in 20 days"}, "turn_id": "t1", "quote": "I need it in 20 days"},
  "authority": {"value": "decision_maker", "turn_id": "t1", "quote": "I own the shop"},
  "intent": {"value": "purchase", "turn_id": "t1", "quote": "I want to buy an ERP"},
  "risk_flags": [],
  "missing_fields": ["company", "location"],
  "conflicts": []
}
```

## Server decision for the first turn

```json
{
  "lead_id": "lead-42",
  "conversation_version": 1,
  "score": 100,
  "signal_points": {"need": 20, "budget": 20, "intent": 20, "timeline": 15, "authority": 15, "fit": 10},
  "raw_label": "HOT",
  "label": "HOT",
  "override": null,
  "provisional": false,
  "reason": "Specific ERP project with a qualifying budget, purchase intent, near-term start and owner authority",
  "evidence_turn_ids": ["t1"],
  "confidence": 1.0,
  "policy_result": {"action": "OFFER", "outreach_eligible": true, "requires_dispatch_recheck": true},
  "rubric_version": "v1",
  "prompt_version": "B-v1"
}
```

## Two-turn booking

1. The eligible website enquiry produces `OFFER`. The calendar adapter supplies fresh availability for 11:00 and 15:00 on 2030-01-08 in `Asia/Kolkata`. Persist the offer, slot IDs, their order and expiration, and send one offer on the originating channel.
2. The linked Instagram reply selects the first slot in the lead's single active offer. Match the selection to the current offer under a version check. Revalidate availability and permission and use an offer-derived calendar idempotency key. Persist the confirmed calendar reference, then enqueue one confirmation to the eligible reply channel. Replayed or parallel selections cannot create another booking for the same offer. An expired, ambiguous, unavailable or unverified selection gets clarification or review according to current policy. A failed booking gets review with zero confirmations.

## Queued outreach and opt-out

1. A Hot decision creates a pending offer while dispatch is paused. An inbound message on the verified linked identity says `Stop messaging me. I want to talk to a human.` Intake immediately writes shared suppression, advances the version, cancels pending automation and creates or updates one urgent internal handover. The Hot qualification remains in history.
2. At resume, current consent and version block the stale offer. Expected effects are one internal task, zero outbound messages and zero bookings. If a provider already accepted a send during the dispatch race, reconcile the receipt and block future automation across both channels.
