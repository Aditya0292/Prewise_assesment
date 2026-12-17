# Phase 08 bonus evidence

| Feature | Implementation | Evidence and status |
|---|---|---|
| Observability | Local allowlisted JSONL sink and explicit LangSmith exporter | Six linked stages in [redacted delivery trace](evidence/phase08-delivery-trace.jsonl). Local verified, remote export contract mocked, and 6 allowlisted runs exported and verified in LangSmith project `leadpilot-assessment`. |
| Multilingual | Paired English, Hindi, Marathi, Hinglish and Roman Marathi inputs and approved offer templates | Five local delivery scenarios passed. Mixed-script opt-out and regional complaint passed. |
| Reviewer dashboard | Local browser UI backed by scoped reviewer APIs | Edge browser verified login, claim, filter, detail, correction, approval, promotion, refresh and mobile layout. [Desktop screenshot](evidence/phase08-dashboard.png) and [mobile screenshot](evidence/phase08-dashboard-mobile.png). |
| Feedback | Versioned correction, administrator approval, development regression and candidate threshold comparison | Synthetic comparison improved from 0/1 to 1/1 approved correction with zero measured regressions. Explicit promotion changed subsequent scores and retained the old policy and decision. |
| Live channel | Offline Instagram webhook contract | Invalid signed request rejected and duplicate simulator receipt verified. Live service is unavailable. There is no authorized Meta sandbox account, webhook verification secret or approved destination in this workspace. |

## Reviewer workspace

Apply database migrations and start the local API as described in the README. Configure reviewer credentials in `.env`, using a reviewer UUID as the key in `LEADPILOT_REVIEWER_TOKENS`. Add the UUID to `LEADPILOT_POLICY_ADMIN_IDS` to enable approval and promotion. Open `http://127.0.0.1:8000/dashboard` and authenticate with the reviewer token. The token stays in browser memory during the session.

The queue includes unclaimed reviews and reviews owned by the signed-in user. Claim an item to inspect its lead and existing decision. The dashboard exposes the lead's score components and conversation, owner, consent, failures and correction history only after ownership checks. It also displays aggregate synthetic evaluation results, current rubric and data freshness. The browser renders customer text as text, with no HTML interpretation.

## Feedback example

The synthetic reviewer claimed a Warm lead scored at 58, proposed Hot with a recorded reason and submitted the correction. The correction remained pending and the active v1 policy and original decision stayed intact. The administrator approved the correction, creating a development regression containing its numeric score, override and expected label. A candidate with Warm minimum 40 and Hot minimum 55 was compared against the current policy. The comparison recorded one corrected case, from 0/1 to 1/1, and no regressions among the approved cases. An explicit administrator promotion activated the candidate; the old policy remained available for audit. A subsequent identical commercial profile was classified Hot using the promoted version. Consent and ownership checks still determine action permission.

The comparison currently covers approved feedback regressions, which are stored separately from the frozen Phase 07 benchmark, and is deliberately small. It does not establish improvement across unseen leads. A promotion requires a fresh comparison, a strict improvement and no regression among the approved cases. No new policy or correction is automatically applied to the held-out set.

## Redacted trace export

The application emits allowlisted stage names, opaque correlation UUIDs, timestamp, status, elapsed time, optional token counts and selected policy signals. Extraction and validation records use the measured bounded-attempt duration. Global LangGraph raw tracing is disabled. Logs omit prompts, raw model responses, message bodies, emails, contact refs and credentials. The local sink writes `artifacts/traces.jsonl` and may be redirected using `LEADPILOT_TRACE_PATH`. Sink failures do not interrupt lead processing.

```text
uv run --locked python -m app.trace_export --input artifacts/traces.jsonl --out artifacts/redacted-traces.jsonl
```

The exporter re-applies the field/value allowlist. An explicitly authorized LangSmith export accepts `--langsmith-project` and requires `LANGSMITH_API_KEY` in the local environment; 6 allowlisted stage runs (`leadpilot.input_gate`, `extraction`, `validation`, `scoring`, `routing`, `delivery`) were exported and verified in LangSmith project `leadpilot-assessment`. The local sink is diagnostic and does not replace the durable PostgreSQL audit history.

## Multilingual results

All five paired examples preserved INR 200,000, a 20-day timeline, decision-maker authority and purchase intent. All received a Hot label and one localized simulated offer. This is selected-case coverage of the supported recognizers. Unsupported or mixed language codes use English templates, so additional dialects and ambiguous phrases need broader evaluation.
