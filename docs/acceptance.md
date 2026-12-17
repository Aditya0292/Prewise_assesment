# Assessment acceptance

## Requirements and evidence targets

The [submission checklist](submission-checklist.md) records ready evidence and pending external deliverables.

| ID | Phases | Expected test | Deliverable | Evidence path |
|---|---|---|---|---|
| R01 | 00–06 | Trace both channels through qualification, CRM, routing and the human and failure paths | Workflow and integrated scenarios | `docs/architecture.md`, `docs/evidence/independent-smoke.jsonl` |
| R02 | 04–05 | Reject unsupported quotes, repair invalid output, exercise scoring boundaries and advance the no-reply timer | Typed prompt pack and repeatable scoring | `tests/test_p04_qualification.py`, `tests/test_p05_decisions.py` |
| R03 | 07 | Reconcile a hand-calculated confusion matrix and run both real variants on frozen labelled leads | Comparison and analysis of missed Hot leads | `docs/evidence/evaluation/benchmark-dev/report.json` (`dev` real A/B complete; unthrottled `heldout` rerun pending) |
| R04 | 01–06, 09 | Restart a claimed action, replay a cross-channel event, and fail a calendar create without confirmation | Durable CRM, routing and recovery | `tests/test_p06_actions.py`, `docs/evidence/reliability/fault-matrix.json` |
| R05 | 03–06, 09 | Block manipulation, queued sends after opt-out and over-cap sends, and check redaction canaries | Guardrails and safe audit | `tests/test_p03_security.py`, `docs/evidence/reliability/fault-matrix.json` |
| R06 | 00, 10 | Review user roles, denominator definitions and operational handover against demo cases | Mini PRD and risk register | `docs/mini-prd.md`, `docs/decisions.md` |
| R07 | 01–10 | Run the quickstart from a clean checkout and verify all submission links and demo length | README, history, disclosure and recorded walkthrough | `README.md`, `docs/submission-checklist.md` |
| B01 | 08 | Validate a signed sandbox receipt and verify an allowlisted successful provider effect | Real Instagram or WhatsApp sandbox evidence | `docs/bonus.md` (live sandbox receipt pending) |
| B02 | 08 | Check exported traces for private canaries and tolerate exporter failure | Redacted LangSmith or Langfuse trace | `docs/evidence/phase08-delivery-trace.jsonl` (6 allowlisted runs verified in LangSmith project `leadpilot-assessment`) |
| B03 | 04, 08 | Compare paired multilingual inputs and assert localized routing templates | Language results by case and language | `docs/bonus.md`, `tests/test_p04_qualification.py` |
| B04 | 08 | Authenticate, inspect a lead, claim a review, correct and refresh | Reviewer dashboard | `tests/test_p08_bonus.py`, `docs/evidence/phase08-dashboard.png` |
| B05 | 08 | Correct a case, compare before and after, and require approval before promotion | Reviewed policy feedback loop | `docs/bonus.md`, `tests/test_p08_bonus.py` |

The benchmark needs at least 30 distinct synthetic leads across the specified primary categories, additional events for repeats, disjoint development and held-out identities, and two comparable variants. Report accuracy, confusion, class support and precision/recall, Hot misses, field/routing/duplicate correctness, latency, cost and failures. Keep the kit's 16 integration scenarios outside the benchmark. The handoff in phase 10 covers the eight submission items from the rubric and tests the four demo categories. Use `docs/submission-checklist.md` to record the repository and video links when they exist.

## Assumptions to validate

- The synthetic service catalogue, INR planning floor, score bands, confidence heuristic and contact cadence are proposed operating rules. See [design decisions](decisions.md).
- Use deterministic adapters for local acceptance. Real model comparison and provider evidence require actual runs in the corresponding modes. The configured modes must be visible in reports and the reviewer dashboard.
- The assessment clock starts at receipt. The supplied material specifies a 48-hour window. The actual receipt timestamp is unavailable in this workspace.
