# NextGen Lead architecture

NextGen Lead helps sales reviewers identify qualified enquiries, handle sensitive conversations, and follow up across website and Instagram. The demo defaults to synthetic records and local adapters. One FastAPI process and one independently restartable worker share PostgreSQL. LangGraph coordinates bounded qualification and branching. SQLAlchemy and Alembic manage the relational schema and migrations. The runtime configuration restricts PostgreSQL to local loopback. A hosted PostgreSQL or Supabase deployment remains unverified.

```mermaid
flowchart TD
    W[Website form] --> I[Validate webhook and persist event]
    G[Instagram adapter] --> I
    I -->|Invalid envelope| X[Reject with safe error]
    I --> C[(PostgreSQL CRM and work queues)]
    C --> R[Resolve identity and record safety signals]
    R -->|Urgent or disputed| H[Internal human review and audit]
    R --> Q[Run bounded qualification]
    Q --> M[Tool-free extraction model]
    M --> V[Validate structured facts and evidence]
    V -->|Invalid| E[Bounded retry or repair]
    E -->|Exhausted| H
    E -->|Budget remains| M
    E -->|Exhausted| P[Provisional score with no outbound action]
    V -->|Valid| S[Score and apply routing policy]
    R -->|Risk limits extraction| P
    P --> C
    S -->|Park or suppress| C
    S -->|Review needed| H
    S -->|Outbound work allowed| O[Commit decision and outbox atomically]
    H --> C
    O --> C
    O --> D[Worker leases job and rechecks current policy]
    D -->|Blocked or stale| C
    D -->|Eligible| A[Message or calendar adapter]
    A -->|Confirmed| C
    A -->|Failure or unknown outcome| F[Retry known failures or reconcile unknown outcomes]
    F -->|Safe retry| D
    F -->|Unresolved| H
    A -->|New customer reply| I
```

## LangGraph execution workflow

Inside the conversation worker, `ConversationWorkflow` (`app/decisions/workflow.py`) compiles a bounded `StateGraph(GraphState)` with `tracing_context(enabled=False)` so raw private evidence never leaves the host automatically. `GraphState` stays ephemeral (`work`, `inputs`, `assessment`, `route`, `result`), while PostgreSQL checkpoints every durable state transition.

```mermaid
flowchart TD
    START(["START: invoke work=None\ntracing_context enabled=False"]) --> LOAD

    subgraph LG["ConversationWorkflow StateGraph(GraphState)"]
        LOAD["Node: load\nDecisionStore.next_work(now)\n1. Check clarification_timers: WAITING and due_at <= now -> kind=timeout\n2. Else check qualification_runs: routed_at IS NULL and state in VALIDATED, FALLBACK -> kind=qualification"]

        LOAD -->|"work exists (timer due or run ready)"| UPDATE_FACTS
        LOAD -->|"work is None"| QUALIFY

        subgraph QUALIFY_BOX["Node: qualify (QualificationWorker.run_next)"]
            QUALIFY["Claim PROCESS_INBOUND job\nserial_per_lead=True, include_holds=True"] --> Q_BEGIN["_begin(lease) on qualification_runs\n- Matching context_digest -> reuse completed run\n- Changed digest -> context_changed fallback\n- Reclaimed RUNNING row -> worker_interrupted fallback\n- _policy_hold: identity_hold, SUPPRESSED, or abuse/legal review"]
            Q_BEGIN --> Q_CTX["load_context() -> scoped_context()\nMAX_TURNS=4, PRIOR_CHARS=600, CURRENT_CHARS=4000, redact_text()"]
            Q_CTX --> Q_LLM["Qualifier.qualify()\nMAX_ATTEMPTS=3, ATTEMPT_SECONDS=7.0, DEADLINE_SECONDS=15.0\nMax 1 repair, MAX_OUTPUT_CHARS=12000\nvalidate_response() + schema_codes() + candidates()"]
            Q_LLM --> Q_FIN["_finish() and _close_job()\nWrite qualifications / qualification_runs (VALIDATED or FALLBACK)\nerror_queue / reviews / activity_history; close PROCESS_INBOUND"]
        end

        Q_FIN -->|"work is None (IDLE)"| END_IDLE(["END (IDLE)"])
        Q_FIN -->|"work returned"| UPDATE_FACTS

        UPDATE_FACTS["Node: update_facts\nDecisionStore.load_facts() and _fold()\n- Merge baseline leads.facts + prior qualifications + work.evidence\n- If work.evidence is None -> offline_proposal(context), provisional=True\n- Flag unsupported_evidence from work.trace attempts\n-> Populates GraphState.inputs (DecisionInput)"]

        UPDATE_FACTS --> SCORE

        SCORE["Node: score\nassess() in app/decisions/scoring.py (Deterministic)\n- Compute budget_points(), timeline_points(), Component breakdown\n- Assign score_label(): HOT / WARM / COLD\n-> Populates GraphState.assessment (Assessment)"]

        SCORE --> ROUTE_READ

        subgraph ROUTE_BOX["Node: route (DecisionStore.read_routing and _route)"]
            ROUTE_READ["Read live DB flags:\nidentity_hold, owner_id, consent, reviews, identities, asked fields"] --> ROUTE_PICK["pick_route() Precedence:\n1. CLOSED -> NONE\n2. review_pending | identity_conflict | human_owned | HUMAN_REVIEW -> REVIEW\n3. suppressed -> SUPPRESS\n4. risk_flags | conflicts -> REVIEW\n5. provisional | confidence < 0.70 (review_below) -> REVIEW\n6. BOOKED -> NONE | 7. override -> PARK | 8. timed_out -> REVIEW / PARK\n9. promising and ((not HOT and missing) or confidence < 0.85) -> CLARIFY / REVIEW\n10. HOT -> NONE (if BOOKING) else OFFER\n11. WARM -> FOLLOW_UP | 12. else PARK"]
            ROUTE_PICK --> ROUTE_POL["evaluate_action() and appointment_route()\n- automation_paused -> PARK; blocked -> REVIEW\n-> Populates GraphState.route (Route)"]
        end

        ROUTE_POL --> P_LOCK

        subgraph PERSIST_BOX["Node: persist (DecisionStore.persist)"]
            P_LOCK["Acquire PostgreSQL row locks:\nleads FOR UPDATE + _lock_work()"] --> P_STALE{"Timer STALE or\nfacts_version changed?"}
            P_STALE -->|"Timer STALE"| P_CANCEL["Mark timer CANCELLED / stale_version -> NONE"]
            P_STALE -->|"facts_version changed"| P_REFOLD["Re-fold + active_policy() + re-score assess() + re-route"]
            P_STALE -->|"Fresh"| P_QUOTA["Check quota_exhausted and compute assessment_path"]
            P_CANCEL --> P_COMMIT
            P_REFOLD --> P_QUOTA
            P_QUOTA --> P_COMMIT["Write decisions + mark routed_at / expire timer\n_apply_route(): update lead state/facts and enqueue\noutbox_actions / meetings / clarification_timers / reviews"]
        end

        P_COMMIT --> END_DONE(["END (Decision Committed)"])
    end

    P_COMMIT -.->|"Async outbox handoff"| OUTBOX["DeliveryWorker (app/effects/worker.py)\nclaims outbox_actions -> simulated messenger / calendar"]
```

| `GraphState` field | Set by | Responsibility |
|---|---|---|
| `work` | `load` / `qualify` | Due `clarification_timers` timeout (`kind="timeout"`) or unrouted `qualification_runs` row (`kind="qualification"`). |
| `inputs` | `update_facts` | Folded `DecisionInput` combining `leads.facts`, prior `qualifications`, `work.evidence` (or `offline_proposal`), and `provisional` / `unsupported_evidence` flags. |
| `assessment` | `score` | Deterministic `Assessment` (`Component` breakdown, `budget_points`, `timeline_points`, and `HOT` / `WARM` / `COLD` label). |
| `route` | `route` | Policy-gated `Route` action (`OFFER`, `CLARIFY`, `FOLLOW_UP`, `PARK`, `REVIEW`, `SUPPRESS`, `NONE`), target `ConversationState`, and reason. |
| `result` | `persist` | Final committed decision summary returned by `ConversationWorkflow.run_next()` alongside `scoring` and `routing` telemetry events. |

## Data and ownership

| Record | Persisted fields and invariants |
|---|---|
| `InboundEvent` | Source, provider event ID, received-at UTC, channel identity, restricted contacts and text, optional reply reference, canonical payload digest. Unique `(source, provider_event_id)`. |
| `Lead` and `Identity` | Server lead ID, original source, unique scoped channel identities, verification provenance, restricted contact references, need, budget bounds and currency, timeline, authority, company, location, owner, status, consent, conversation version and timestamps. Linked identities share one lead-level suppression state. |
| `Qualification` | Immutable input event and scoped turn IDs, prompt and schema versions, language, validated nullable values with exact evidence, missing fields, conflicts and risk recommendations. |
| `Decision` and history | Conversation version, score breakdown, raw and final label, override, reason, evidence links, confidence, policy result, prompt and rubric version. Append state changes with actor and time. |
| `OutboxAction` | Unique action key derived from lead, triggering version and kind, destination reference, template, schedule, state, lease, attempt count and provider reference. Quota reservations span linked channels. |
| `Booking` | Lead, current offer and slot IDs, UTC instants plus display zone, provider idempotency key, confirmation status and verified provider reference. One booking per offer. |
| `Review` and feedback | Lead, urgency, reason, safe summary, owner, next step, prior decision, reviewer correction, actor and audit time. Use one open task for coincident urgent reasons and update its reasons. |

The API owns authentication, validation, source attribution, normalization, durable intake and immediate safety signals. Website claims and model fields remain untrusted inputs. Verify provider signatures and map each request to its configured source. Link channel identities through authoritative verified-contact evidence. The offline registry supplies that evidence server-side for synthetic records. A new channel identity with no reliable link stays unresolved relative to existing leads. Conflicts go to review, and names alone carry no linking authority.

The model receives the minimum scoped turns required for extraction and has no tools. Validate schema, evidence provenance and semantic support before scoring. Code owns consent, score, owner and permissions. Immediate opt-out and urgent escalation happen before model work. Generate a conservative provisional score from available trusted validation when extraction fails or risk limits what can be processed. Protect restricted CRM content, enforce reviewer scope, and export only allowlisted diagnostic metadata.

## Recovery and concurrency

Persist the event and an intake job together. Check expected conversation version before applying model results or corrections. Commit decision, history and outbox in one transaction. Start again from the lead ID and committed conversation version after restart. Graph checkpoints may accelerate execution. Use cached validation only for identical immutable input, scoped context and prompt version.

Claim outbox work with bounded leases and fence updates by lease token. Recheck suppression, owner, version, destination and quota immediately before provider dispatch. Reserve quota atomically per lead. Cancel pending work on opt-out, including booking and reminder work. Treat a lease lost during an external operation as an unknown outcome. Query provider state or use its idempotency contract before retrying. Resolve ambiguous outcomes through review when reconciliation fails. Enqueue confirmation only after verified booking success is durable. Keep provider calls outside database transactions.

A provider can accept an effect between the last permission check and the committed opt-out or take effect before the worker records the response. Persist the receipt or uncertain outcome, reconcile and suppress subsequent automated work. The system cannot recall an already accepted send.

## Trade-offs and planned proof

| Choice | Failure avoided | Cost | Planned check |
|---|---|---|---|
| Relational outbox over request-time sending | Lost work after commit and duplicate effects on replay | Worker, leases and reconciliation | Phase 06 crash before dispatch and after provider acceptance |
| Deterministic scoring over model-assigned scores | Score manipulation and repeated-run drift | Policy maintenance and explicit rules for exceptions | Phase 05 thresholds, evidence scoring and manipulation cases |
| One bounded graph over multiple autonomous agents | Unbounded calls and conflicting action ownership | Less flexibility on unusual cases | Phase 04 attempt-budget and malformed-response tests |
| Validated evidence over self-reported model certainty | Confident unsupported claims create outreach | Evidence validation and added reviewer work | Phase 04 unsupported-quote rejection and phase 07 confidence bands |
