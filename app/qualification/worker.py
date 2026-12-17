import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.consent import model_review_reasons, record_review
from app.jobs import IntakeLease, claim_intake_job
from app.privacy import AuditEvent, record_activity
from app.qualification.context import MAX_TURNS, QualificationContext, scoped_context
from app.qualification.evidence import clauses, recognize_clause
from app.qualification.prompt_pack import checksum
from app.qualification.schema import SCHEMA_VERSION
from app.qualification.service import Attempt, Outcome, Qualifier
from app.runtime import Turn, new_id, utc_now
from app.telemetry import emit


class LostLease(RuntimeError):
    pass


class ProviderBlocked(RuntimeError):
    pass


@dataclass(frozen=True)
class Work:
    run_id: UUID
    lease: IntakeLease
    lead_id: UUID
    conversation_version: int
    context: QualificationContext
    context_digest: str
    policy_hold: bool
    previous_trace: dict | None


class QualificationWorker:
    def __init__(
        self,
        engine: Engine,
        qualifier: Qualifier,
        *,
        clock: Callable[[], datetime] = utc_now,
        variant: str = "B",
        evaluation: bool = False,
    ):
        if variant not in ("A", "B"):
            raise ValueError("Unknown prompt variant")
        if qualifier.mode != "offline" and not (
            evaluation
            and qualifier.mode == "benchmark"
            and engine.url.database == engine.url.username == "leadpilot_test"
        ):
            raise ValueError("The database worker accepts only offline providers")
        self.engine = engine
        self.qualifier = qualifier
        self.clock = clock
        self.variant = variant
        self.prompt_version = f"{variant}-v1"

    def run_next(self, *, for_routing: bool = False) -> dict | None:
        lease = claim_intake_job(
            self.engine,
            self.clock(),
            serial_per_lead=for_routing,
            include_holds=for_routing,
        )
        if lease is None:
            return None
        try:
            work = self._begin(lease)
            if isinstance(work, dict):
                return work
            if work.previous_trace is not None:
                result = {
                    **work.previous_trace,
                    "status": "FALLBACK",
                    "error": "worker_interrupted",
                    "review_required": True,
                }
                return self._finish(work, None, result)
            try:
                if work.policy_hold:
                    raise ProviderBlocked()
                outcome = self.qualifier.qualify(
                    work.context,
                    self.variant,
                    before_attempt=lambda number, repair, digest: self._start_attempt(
                        work, number, repair, digest
                    ),
                    after_attempt=lambda attempt: self._log_attempt(work, attempt),
                )
            except ProviderBlocked:
                return self._finish(
                    work,
                    None,
                    {
                        "status": "FALLBACK",
                        "error": "policy_hold",
                        "review_required": False,
                    },
                )
            return self._finish(work, outcome, outcome.safe_trace())
        except LostLease:
            return {"status": "DEFERRED", "error": "lease_lost"}

    def _lease_row(self, connection: Connection, lease: IntakeLease):
        row = connection.execute(
            text("""
                SELECT job.lead_id, job.conversation_version, events.received_at
                FROM outbox_actions job JOIN inbound_events events ON events.id = job.inbound_event_id
                WHERE job.id = :id AND job.state = 'LEASED' AND job.lease_token = :token
                  AND job.kind = 'PROCESS_INBOUND' AND job.lease_until > :now
                FOR UPDATE OF job
            """),
            {"id": lease.id, "token": lease.token, "now": self.clock()},
        ).one_or_none()
        if row is None:
            raise LostLease()
        return row

    def _begin(self, lease: IntakeLease) -> Work | dict:
        with self.engine.begin() as connection:
            job = self._lease_row(connection, lease)
            context = self.load_context(
                connection, job.lead_id, job.conversation_version, job.received_at
            )
            context_digest = checksum(
                json.dumps(context.data(), ensure_ascii=False, sort_keys=True)
            )
            params = {
                "event": lease.event_id,
                "lead": job.lead_id,
                "prompt": self.prompt_version,
                "mode": self.qualifier.mode,
                "schema": SCHEMA_VERSION,
                "digest": context_digest,
                "now": self.clock(),
            }
            previous = connection.execute(
                text("""
                    SELECT id, state, context_digest, trace FROM qualification_runs
                    WHERE event_id = :event AND prompt_version = :prompt AND mode = :mode
                """),
                params,
            ).one_or_none()
            if previous:
                if previous.state != "RUNNING":
                    if previous.context_digest != context_digest:
                        self._close_job(
                            connection, lease.id, "context_changed", params["now"]
                        )
                        return {
                            "status": "FALLBACK",
                            "error": "context_changed",
                            "provisional": True,
                            "confidence": 0,
                            "review_required": True,
                        }
                    self._close_job(
                        connection, lease.id, previous.trace.get("error"), params["now"]
                    )
                    return previous.trace
                # A reclaimed run may have issued a call. Treat it as a fallback rather than reset its budget.
                return Work(
                    previous.id,
                    lease,
                    job.lead_id,
                    job.conversation_version,
                    context,
                    context_digest,
                    False,
                    previous.trace,
                )
            run_id = new_id()
            connection.execute(
                text("""
                    INSERT INTO qualification_runs (id, event_id, lead_id, prompt_version,
                                                    schema_version, mode, state, context_digest, trace, created_at)
                    VALUES (:id, :event, :lead, :prompt, :schema, :mode, 'RUNNING', :digest,
                            CAST(:trace AS jsonb), :now)
                """),
                {
                    **params,
                    "id": run_id,
                    "trace": json.dumps(
                        {
                            "mode": self.qualifier.mode,
                            "prompt_version": self.prompt_version,
                            "schema_version": SCHEMA_VERSION,
                            "attempts": [],
                        }
                    ),
                },
            )
            hold = self._policy_hold(connection, job.lead_id)
            return Work(
                run_id,
                lease,
                job.lead_id,
                job.conversation_version,
                context,
                context_digest,
                hold,
                None,
            )

    @staticmethod
    def _policy_hold(connection: Connection, lead_id: UUID) -> bool:
        return connection.execute(
            text("""
                SELECT leads.identity_hold
                    OR EXISTS (SELECT FROM consent WHERE lead_id = :lead AND state = 'SUPPRESSED')
                    OR EXISTS (SELECT FROM reviews WHERE lead_id = :lead AND state IN ('OPEN', 'CLAIMED')
                        AND reasons ?| ARRAY['abuse', 'legal'])
                FROM leads WHERE id = :lead
            """),
            {"lead": lead_id},
        ).scalar_one()

    @staticmethod
    def load_context(
        connection: Connection,
        lead_id: UUID,
        version: int,
        received_at: datetime,
    ) -> QualificationContext:
        newest_first = connection.execute(
            text("""
                SELECT message.id, message.body, event.restricted_payload -> 'claimed_contacts' AS contacts
                FROM messages message LEFT JOIN inbound_events event ON event.id = message.inbound_event_id
                WHERE message.lead_id = :lead AND message.role = 'customer'
                  AND message.conversation_version <= :version
                ORDER BY message.conversation_version DESC, message.id DESC
                LIMIT :limit
            """),
            {"lead": lead_id, "version": version, "limit": MAX_TURNS},
        ).all()
        contacts = tuple(
            sorted(
                {
                    value
                    for row in newest_first
                    for value in (row.contacts or {}).values()
                    if isinstance(value, str)
                }
            )
        )
        turns = tuple(Turn(str(row.id), row.body) for row in reversed(newest_first))
        return scoped_context(turns, received_at.date(), contacts)

    def _start_attempt(
        self, work: Work, number: int, repair: bool, digest: str
    ) -> None:
        with self.engine.begin() as connection:
            self._lease_row(connection, work.lease)
            if self._policy_hold(connection, work.lead_id):
                raise ProviderBlocked()
            affected = connection.execute(
                text("""
                    UPDATE qualification_runs SET attempt_count = :count,
                        trace = jsonb_set(trace, '{attempts}', (trace -> 'attempts') || CAST(:entry AS jsonb))
                    WHERE id = :id AND state = 'RUNNING' AND attempt_count = :prior
                    RETURNING id
                """),
                {
                    "id": work.run_id,
                    "count": number,
                    "prior": number - 1,
                    "entry": json.dumps(
                        [
                            {
                                "number": number,
                                "repair": repair,
                                "status": "started",
                                "system_checksum": digest,
                            }
                        ]
                    ),
                },
            ).scalar_one_or_none()
            if affected is None:
                raise LostLease()

    def _log_attempt(self, work: Work, attempt: Attempt) -> None:
        usage = asdict(attempt.usage) if attempt.usage else {}
        emit(
            "extraction",
            work.lease.event_id,
            status="success" if attempt.status == "validated" else "failed",
            duration_ms=attempt.elapsed_ms,
            attempt=attempt.number,
            prompt_version=self.prompt_version,
            schema_version=SCHEMA_VERSION,
            mode=self.qualifier.mode,
            error=None if attempt.status == "validated" else attempt.status,
            **usage,
        )
        emit(
            "validation",
            work.lease.event_id,
            status="validated" if attempt.status == "validated" else "failed",
            duration_ms=attempt.elapsed_ms,
            prompt_version=self.prompt_version,
            schema_version=SCHEMA_VERSION,
            error=None if attempt.status == "validated" else attempt.status,
            mode=self.qualifier.mode,
        )
        with self.engine.begin() as connection:
            self._lease_row(connection, work.lease)
            connection.execute(
                text("""
                    UPDATE qualification_runs
                    SET trace = jsonb_set(trace, ARRAY['attempts', CAST(:index AS text)], CAST(:entry AS jsonb))
                    WHERE id = :id AND state = 'RUNNING'
                """),
                {
                    "id": work.run_id,
                    "index": attempt.number - 1,
                    "entry": json.dumps(asdict(attempt)),
                },
            )

    def _finish(self, work: Work, outcome: Outcome | None, trace: dict) -> dict:
        now = self.clock()
        with self.engine.begin() as connection:
            connection.execute(
                text("SELECT id FROM leads WHERE id = :lead FOR UPDATE"),
                {"lead": work.lead_id},
            )
            self._lease_row(connection, work.lease)
            journal = connection.execute(
                text("SELECT trace FROM qualification_runs WHERE id = :id"),
                {"id": work.run_id},
            ).scalar_one()
            facts = outcome.facts if outcome is not None else None
            params = {
                "run": work.run_id,
                "job": work.lease.id,
                "lead": work.lead_id,
                "event": work.lease.event_id,
                "version": work.conversation_version,
                "prompt": self.prompt_version,
                "schema": SCHEMA_VERSION,
                "digest": work.context_digest,
                "now": now,
            }
            qualification_id, reasons = None, set()
            if facts is not None:
                qualification_id = new_id()
                connection.execute(
                    text("""
                        INSERT INTO qualifications (id, lead_id, event_id, conversation_version,
                                                    prompt_version, schema_version, context_digest, evidence, created_at)
                        VALUES (:id, :lead, :event, :version, :prompt, :schema, :digest, CAST(:evidence AS jsonb), :now)
                    """),
                    {
                        **params,
                        "id": qualification_id,
                        "evidence": facts.model_dump_json(),
                    },
                )
                reasons = model_review_reasons(facts.risk_flags)
                if facts.conflicts:
                    reasons.add("qualification_conflict")
            elif trace["error"] != "policy_hold":
                reasons.add("qualification_failed")
                connection.execute(
                    text("""
                        INSERT INTO error_queue (id, action_id, event_id, error_code, created_at)
                        VALUES (:id, :job, :event, :error, :now)
                    """),
                    {
                        **params,
                        "id": new_id(),
                        "error": f"QUALIFICATION_{trace['error'].upper()}",
                    },
                )
            if reasons:
                record_review(connection, work.lead_id, reasons, now, new_id)
            audit = (
                AuditEvent.QUALIFICATION_VALIDATED
                if facts
                else AuditEvent.QUALIFICATION_FALLBACK
            )
            record_activity(connection, audit, work.lead_id, now, new_id())
            trace = {
                **journal,
                **trace,
                "provisional": facts is None,
                "confidence": 0 if facts is None else None,
            }
            if facts is not None and work.context.turns:
                budget_updates = [
                    known["budget"]
                    for clause in clauses(work.context.turns[-1].text)
                    if "budget"
                    in (
                        known := recognize_clause(
                            clause.strip(), work.context.reference_date
                        )
                    )
                ]
                trace["retracted_fields"] = (
                    ["budget"] if budget_updates and budget_updates[-1] is None else []
                )
            connection.execute(
                text("""
                    UPDATE qualification_runs
                    SET state = :status, qualification_id = :qualification, trace = CAST(:trace AS jsonb),
                        completed_at = :now
                    WHERE id = :run AND state = 'RUNNING'
                """),
                {
                    **params,
                    "status": trace["status"],
                    "qualification": qualification_id,
                    "trace": json.dumps(trace),
                },
            )
            self._close_job(connection, work.lease.id, trace["error"], now)
            return trace

    @staticmethod
    def _close_job(
        connection: Connection, job_id: UUID, error: str | None, now: datetime
    ) -> None:
        connection.execute(
            text("""
                UPDATE outbox_actions SET state = :state, lease_token = NULL, lease_until = NULL,
                    updated_at = :now WHERE id = :job
            """),
            {
                "job": job_id,
                "now": now,
                "state": "SUCCEEDED" if error in (None, "policy_hold") else "FAILED",
            },
        )
