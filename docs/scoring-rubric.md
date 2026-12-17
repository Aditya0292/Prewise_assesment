# NextGen Lead scoring rubric v1

The six signals contribute up to 100 points. Only independently validated customer evidence supplies the values.

| Signal | Points |
|---|---|
| Need | 0 absent, 10 general service interest, 20 specific business outcome |
| Budget | 0 missing or confirmed below ₹50,000, 10 ambiguous currency/bounds, 20 supported INR amount or lower bound at least ₹50,000 |
| Intent | 0 absent/non-buyer, 10 exploration, 20 purchase or proposal request |
| Timeline | 0 unknown or beyond 90 days, 8 for 31–90 days, 15 for immediate or 1–30 days |
| Authority | 0 unknown/other, 8 recommender, 15 decision-maker |
| Fit | 0 clear out-of-catalogue, 5 uncertain, 10 clear match |

**Classification** — Cold 0–39, Warm 40–74, Hot 75–100. Clear non-buying or recognized out-of-scope requests may receive a Cold override. The raw score and rationale remain recorded. The catalogue includes websites, business software, ERP, automations and integrations. The planning floor is a synthetic business assumption.

**Confidence** starts at 1.00. Deduct 0.40 for material contradictions, 0.35 for unsupported critical claims, 0.20 for ambiguous intent and 0.10 for uncertain language. A fallback has confidence zero. This is an uncalibrated evidence-quality heuristic.

**Routing** — suppression and safety signals take precedence. Human ownership, unresolved identity, unsafe recipient, open review, pause or confidence below 0.70 blocks automated outreach. Eligible incomplete or uncertain leads may receive one or two focused questions. The no-reply window is 24 hours by default. Eligible Hot leads may receive a booking offer, Warm leads a follow-up and Cold leads park. Confirmed booking requires a provider receipt. One message per decision, six per lead per rolling 24 hours and one unsolicited reminder per 24 hours are the default caps.

The policy is versioned in [policy.json](../contracts/policy.json). An administrator can explicitly promote an improved threshold candidate after approved feedback comparison. [Scoring implementation](../app/decisions/scoring.py) · [Routing guide](routing.md)
