import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.action_policy import Action, TrustedState
from app.consent import cancel_pending_effects, record_review
from app.decisions.facts import merge_facts, unknown_facts
from app.decisions.routing import Route, pick_route
from app.decisions.scoring import Assessment, assess
from app.decisions.states import ConversationState as State
from app.decisions.states import assessment_path
from app.effects.appointments import appointment_route, save_selection
from app.feedback import active_policy, thresholds
from app.privacy import AuditEvent, record_activity
from app.qualification.evidence import offline_proposal
from app.qualification.schema import Qualification
from app.qualification.worker import QualificationWorker
from app.reservations import quota_exhausted
from app.runtime import new_id
from app.settings import Settings

OUTREACH = frozenset({"OFFER", "FOLLOW_UP", "CLARIFY", "BOOK", "CANCEL_BOOKING"})


@dataclass(frozen=True)
class DecisionWork:
    id: UUID
    kind: Literal["qualification", "timeout"]
    lead_id: UUID
    version: int
    qualification_id: UUID | None
    event_id: UUID | None
    identity_id: UUID | None
    received_at: datetime
    prompt_version: str | None
    evidence: dict | None
    trace: dict


@dataclass(frozen=True)
class DecisionInput:
    facts: Qualification
    canonical_facts: Qualification
    facts_version: int
    provisional: bool
    unsupported_claim: bool


@dataclass(frozen=True)
class RoutingInput:
    state: State
    trusted: TrustedState
    asked: frozenset[str]


class DecisionStore:
    def __init__(self, engine: Engine, settings: Settings):
        self.engine = engine
        self.settings = settings

    def next_work(self, now: datetime) -> DecisionWork | None:
        with self.engine.connect() as connection:
            timer = connection.execute(
                text("""
                    SELECT timer.id, timer.lead_id, timer.conversation_version, d.qualification_id,
                           e.id AS event_id, e.identity_id, COALESCE(e.received_at, d.created_at),
                           d.prompt_version, q.evidence
                    FROM clarification_timers timer
                    JOIN decisions d ON d.id = timer.decision_id
                    LEFT JOIN qualifications q ON q.id = d.qualification_id
                    LEFT JOIN inbound_events e ON e.id = q.event_id
                    WHERE timer.state = 'WAITING' AND timer.due_at <= :now
                    ORDER BY timer.due_at, timer.id LIMIT 1
                """),
                {"now": now},
            ).one_or_none()
            if timer is not None:
                return DecisionWork(timer[0], "timeout", *timer[1:], {})
            run = connection.execute(
                text("""
                    SELECT r.id, r.lead_id, job.conversation_version, r.qualification_id,
                           e.id AS event_id, e.identity_id, e.received_at,
                           r.prompt_version, q.evidence, r.trace
                    FROM qualification_runs r
                    JOIN inbound_events e ON e.id = r.event_id
                    JOIN outbox_actions job ON job.inbound_event_id = e.id AND job.kind = 'PROCESS_INBOUND'
                    LEFT JOIN qualifications q ON q.id = r.qualification_id
                    WHERE r.routed_at IS NULL AND r.state IN ('VALIDATED', 'FALLBACK')
                    ORDER BY r.completed_at, job.conversation_version, r.id LIMIT 1
                """)
            ).one_or_none()
            return (
                DecisionWork(run[0], "qualification", *run[1:])
                if run is not None
                else None
            )

    def load_facts(self, work: DecisionWork) -> DecisionInput:
        with self.engine.connect() as connection:
            lead = connection.execute(
                text("SELECT facts, facts_version FROM leads WHERE id = :lead"),
                {"lead": work.lead_id},
            ).one()
            return self._fold(connection, work, lead.facts, lead.facts_version)

    @staticmethod
    def _fold(
        connection: Connection, work: DecisionWork, saved: dict, saved_version: int
    ) -> DecisionInput:
        baseline = saved_version if 0 < saved_version < work.version else 0
        facts = (
            Qualification.model_validate_json(json.dumps(saved))
            if baseline
            else unknown_facts()
        )
        if work.kind == "timeout" and saved_version == work.version:
            facts = Qualification.model_validate_json(json.dumps(saved))
        else:
            prior = connection.execute(
                text("""
                    SELECT q.evidence, r.trace
                    FROM qualifications q
                    JOIN qualification_runs r ON r.qualification_id = q.id
                    WHERE q.lead_id = :lead AND q.conversation_version > :baseline
                      AND q.conversation_version < :version
                    ORDER BY q.conversation_version, q.created_at, q.id
                """),
                {"lead": work.lead_id, "baseline": baseline, "version": work.version},
            )
            for evidence, trace in prior:
                facts = merge_facts(
                    facts,
                    Qualification.model_validate_json(json.dumps(evidence)),
                    tuple(trace.get("retracted_fields", ())),
                )
            if work.evidence is not None:
                facts = merge_facts(
                    facts,
                    Qualification.model_validate_json(json.dumps(work.evidence)),
                    tuple(work.trace.get("retracted_fields", ())),
                )
        current = facts
        provisional = work.evidence is None
        if provisional and work.kind == "qualification":
            context = QualificationWorker.load_context(
                connection, work.lead_id, work.version, work.received_at
            )
            current = merge_facts(facts, offline_proposal(context))
        unsupported = any(
            attempt["status"] == "unsupported_evidence"
            for attempt in work.trace.get("attempts", ())
        )
        return DecisionInput(current, facts, saved_version, provisional, unsupported)

    def read_routing(
        self, work: DecisionWork, inputs: DecisionInput, assessment: Assessment
    ) -> Route:
        with self.engine.connect() as connection:
            current = connection.execute(
                text("SELECT state FROM leads WHERE id = :lead"), {"lead": work.lead_id}
            ).scalar_one()
            return self._route(
                connection, work, inputs.facts, assessment, State(current)
            )

    def _route(
        self,
        connection: Connection,
        work: DecisionWork,
        facts: Qualification,
        assessment: Assessment,
        state: State,
    ) -> Route:
        values = (
            connection.execute(
                text("""
                SELECT
                    leads.identity_hold AS identity_conflict,
                    leads.owner_id IS NOT NULL AS human_owned,
                    EXISTS (SELECT FROM consent WHERE lead_id = :lead AND state = 'SUPPRESSED') AS suppressed,
                    EXISTS (SELECT FROM reviews WHERE lead_id = :lead AND state IN ('OPEN','CLAIMED')) AS review_pending,
                    EXISTS (SELECT FROM identities WHERE id = :identity AND lead_id = :lead
                            AND verification_provenance IS NOT NULL) AS recipient_verified
                FROM leads WHERE leads.id = :lead
            """),
                {"lead": work.lead_id, "identity": work.identity_id},
            )
            .mappings()
            .one()
        )
        trusted = TrustedState(
            **values,
            confidence=assessment.confidence,
            automation_paused=self.settings.automation_paused,
        )
        history = connection.execute(
            text("""
                SELECT DISTINCT jsonb_array_elements_text(question_fields)
                FROM clarification_timers WHERE lead_id = :lead
            """),
            {"lead": work.lead_id},
        ).scalars()
        route = pick_route(
            facts,
            assessment,
            trusted,
            state,
            asked=frozenset(history),
            timed_out=work.kind == "timeout",
        )
        return appointment_route(
            connection, work.lead_id, work.event_id, route, trusted
        )

    def persist(
        self,
        work: DecisionWork,
        inputs: DecisionInput,
        assessment: Assessment,
        proposed: Route,
        now: datetime,
    ) -> dict:
        with self.engine.begin() as connection:
            lead = connection.execute(
                text("""
                    SELECT state, conversation_version, facts_version, facts
                    FROM leads WHERE id = :lead FOR UPDATE
                """),
                {"lead": work.lead_id},
            ).one()
            overdue = self._lock_work(connection, work, now)
            if overdue is False:
                return {"status": "ALREADY_HANDLED"}
            current = State(lead.state)
            stale = lead.conversation_version != work.version
            if stale and work.kind == "timeout":
                connection.execute(
                    text("""
                        UPDATE clarification_timers SET state = 'CANCELLED', resolved_at = :now WHERE id = :id
                    """),
                    {"id": work.id, "now": now},
                )
                return {"status": "STALE", "action": "NONE", "reason": "stale_timer"}

            if inputs.facts_version != lead.facts_version:
                inputs = self._fold(connection, work, lead.facts, lead.facts_version)
            policy = active_policy(connection)
            assessment = assess(
                inputs.facts,
                provisional=inputs.provisional,
                unsupported_claim=inputs.unsupported_claim,
                thresholds=thresholds(policy),
                rule_version=policy.version,
            )
            route = (
                Route("NONE", current, "stale_version")
                if stale
                else self._route(connection, work, inputs.facts, assessment, current)
            )
            # Routing was evaluated in the graph. Commit only after rechecking the locked lead's current policy.
            cap = False
            if route.action in OUTREACH or work.kind == "timeout":
                cap = quota_exhausted(
                    connection,
                    work.lead_id,
                    Action(route.action, len(route.questions))
                    if route.action in OUTREACH
                    else Action("FOLLOW_UP"),
                    now,
                    qualification_id=work.qualification_id,
                )
                if cap and route.action in OUTREACH:
                    route = Route(
                        "REVIEW",
                        State.HUMAN_REVIEW,
                        "quota_exhausted",
                        review_reason="quota_exhausted",
                    )

            is_timeout = work.kind == "timeout"
            version = work.version + int(is_timeout)
            path = (current,) if stale else assessment_path(current, route.target)
            decision_id, created = self._write_decision(
                connection, work, assessment, route, path, version, cap, now
            )
            if is_timeout:
                self._expire_timer(connection, work, overdue, now)
            else:
                connection.execute(
                    text(
                        "UPDATE qualification_runs SET routed_at = :now, decision_id = :decision WHERE id = :id"
                    ),
                    {"now": now, "decision": decision_id, "id": work.id},
                )
            if not created:
                return {"status": "ALREADY_HANDLED", "decision_id": str(decision_id)}
            record_activity(
                connection, AuditEvent.DECISION_RECORDED, work.lead_id, now, new_id()
            )
            if not stale:
                self._apply_route(
                    connection,
                    work,
                    inputs,
                    assessment,
                    route,
                    path,
                    decision_id,
                    version,
                    now,
                )
            return {
                "status": "STALE" if stale else "DECIDED",
                "decision_id": str(decision_id),
                "score": assessment.score,
                "policy_version": assessment.rule_version,
                "points": assessment.points(),
                "raw_label": assessment.raw_label,
                "label": assessment.label,
                "confidence": assessment.confidence,
                "provisional": assessment.provisional,
                "state": path[-1].value,
                "action": route.action,
                "reason": route.reason,
                "route_changed": proposed != route,
            }

    @staticmethod
    def _lock_work(connection: Connection, work: DecisionWork, now: datetime):
        if work.kind == "timeout":
            row = connection.execute(
                text("""
                    SELECT decision_id FROM clarification_timers
                    WHERE id = :id AND state = 'WAITING' AND due_at <= :now FOR UPDATE
                """),
                {"id": work.id, "now": now},
            ).scalar_one_or_none()
            return row if row is not None else False
        return (
            connection.execute(
                text(
                    "SELECT id FROM qualification_runs WHERE id = :id AND routed_at IS NULL FOR UPDATE"
                ),
                {"id": work.id},
            ).scalar_one_or_none()
            is not None
        )

    @staticmethod
    def _write_decision(
        connection: Connection,
        work: DecisionWork,
        assessment: Assessment,
        route: Route,
        path: tuple[State, ...],
        version: int,
        cap: bool,
        now: datetime,
    ) -> tuple[UUID, bool]:
        decision_id = new_id()
        key = (
            action_key(work.lead_id, version, route.action)
            if route.action in OUTREACH
            else None
        )
        policy_result = {
            "action": route.action,
            "reason": route.reason,
            "state_path": [step.value for step in path],
            "action_key": key,
            "identity_id": str(work.identity_id) if key else None,
            "question_count": len(route.questions),
            "quota_exhausted": cap,
            "trigger": work.kind,
        }
        if route.appointment is not None:
            policy_result["meeting_id"] = str(route.appointment.meeting_id)
        params = {
            "id": decision_id,
            "lead": work.lead_id,
            "version": version,
            "qualification": work.qualification_id,
            "policy": assessment.rule_version,
            "prompt": work.prompt_version,
            "raw_label": assessment.raw_label,
            "label": assessment.label,
            "score": assessment.score,
            "confidence": assessment.confidence,
            "reason": assessment.reason,
            "signals": json.dumps(assessment.signals()),
            "result": json.dumps(policy_result),
            "provisional": assessment.provisional,
            "now": now,
        }
        inserted = connection.execute(
            text("""
                INSERT INTO decisions (id, lead_id, qualification_id, conversation_version, policy_version,
                                       prompt_version, raw_label, label, score, confidence, reason,
                                       signals, policy_result, provisional, created_at)
                VALUES (:id, :lead, :qualification, :version, :policy, :prompt, :raw_label, :label, :score,
                        :confidence, :reason, CAST(:signals AS jsonb), CAST(:result AS jsonb), :provisional, :now)
                ON CONFLICT (lead_id, conversation_version) DO NOTHING RETURNING id
            """),
            params,
        ).scalar_one_or_none()
        if inserted is not None:
            return inserted, True
        existing = connection.execute(
            text(
                "SELECT id FROM decisions WHERE lead_id = :lead AND conversation_version = :version"
            ),
            params,
        ).scalar_one()
        return existing, False

    @staticmethod
    def _expire_timer(
        connection: Connection, work: DecisionWork, old_decision: UUID, now: datetime
    ) -> None:
        connection.execute(
            text(
                "UPDATE clarification_timers SET state = 'EXPIRED', resolved_at = :now WHERE id = :id"
            ),
            {"id": work.id, "now": now},
        )
        connection.execute(
            text("""
                UPDATE outbox_actions SET state = 'CANCELLED', updated_at = :now
                WHERE decision_id = :decision AND kind = 'CLARIFY' AND state = 'PENDING' AND started_at IS NULL
            """),
            {"decision": old_decision, "now": now},
        )
        record_activity(
            connection, AuditEvent.CLARIFICATION_EXPIRED, work.lead_id, now, new_id()
        )

    def _apply_route(
        self,
        connection: Connection,
        work: DecisionWork,
        inputs: DecisionInput,
        assessment: Assessment,
        route: Route,
        path: tuple[State, ...],
        decision_id: UUID,
        version: int,
        now: datetime,
    ) -> None:
        params = {
            "lead": work.lead_id,
            "state": path[-1].value,
            "version": version,
            "facts": inputs.canonical_facts.model_dump_json(),
            "save_facts": not inputs.provisional,
            "now": now,
            "decision": decision_id,
            "event": work.event_id,
            "key": action_key(work.lead_id, version, route.action),
            "kind": route.action,
        }
        connection.execute(
            text("""
                UPDATE leads SET state = :state, conversation_version = :version, updated_at = :now,
                    facts = CASE WHEN :save_facts THEN CAST(:facts AS jsonb) ELSE facts END,
                    facts_version = CASE WHEN :save_facts THEN :version ELSE facts_version END
                WHERE id = :lead
            """),
            params,
        )
        if len(path) > 1:
            record_activity(
                connection,
                AuditEvent.CONVERSATION_TRANSITION,
                work.lead_id,
                now,
                new_id(),
            )
        if route.review_reason:
            record_review(connection, work.lead_id, (route.review_reason,), now, new_id)
        if route.action in {"REVIEW", "SUPPRESS"}:
            cancel_pending_effects(connection, work.lead_id, now)
        if route.action not in OUTREACH:
            return
        parameters = route.parameters(inputs.facts, assessment)
        if route.appointment is not None:
            appointment = route.appointment
            if route.action == "BOOK":
                save_selection(connection, work.lead_id, appointment, now)
                parameters["slot"] = appointment.slot
            parameters.update(
                meeting_id=str(appointment.meeting_id),
                zone=appointment.zone,
                reschedule=appointment.reschedule,
            )
        connection.execute(
            text("""
                INSERT INTO outbox_actions (id, lead_id, decision_id, inbound_event_id, conversation_version,
                                            action_key, kind, destination_ref, template_ref, parameters,
                                            scheduled_at, created_at, updated_at)
                VALUES (:id, :lead, :decision, :event, :version, :key, :kind, :destination, :template,
                        CAST(:parameters AS jsonb), :now, :now, :now)
            """),
            {
                **params,
                "id": new_id(),
                "destination": str(work.identity_id),
                "template": route.template,
                "parameters": json.dumps(parameters, ensure_ascii=False),
            },
        )
        if route.action == "CLARIFY":
            connection.execute(
                text("""
                    INSERT INTO clarification_timers
                        (id, lead_id, decision_id, conversation_version, question_fields, due_at)
                    VALUES (:id, :lead, :decision, :version, CAST(:questions AS jsonb), :due)
                """),
                {
                    **params,
                    "id": new_id(),
                    "questions": json.dumps(route.questions),
                    "due": now
                    + timedelta(hours=self.settings.clarification_no_reply_hours),
                },
            )


def action_key(lead_id: UUID, version: int, action: str) -> str:
    return f"lead:{lead_id}:{version}:{action.lower()}"
