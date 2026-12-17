import json
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.action_policy import Action
from app.consent import record_review
from app.decisions.states import ConversationState as State
from app.decisions.states import transition
from app.effects.providers import ProviderError, Receipt
from app.reservations import ActionIntent, authorize_and_reserve
from app.runtime import new_id
from app.settings import Settings

KINDS = ("OFFER", "FOLLOW_UP", "CLARIFY", "CONFIRM", "BOOK", "CANCEL_BOOKING")
MAX_ATTEMPTS = 3


class LostLease(RuntimeError):
    pass


def claim(engine: Engine, now: datetime):
    with engine.begin() as connection:
        return connection.execute(
            text("""
            WITH picked AS (
                SELECT id FROM outbox_actions WHERE kind = ANY(:kinds)
                AND ((state = 'PENDING' AND scheduled_at <= :now)
                     OR (state = 'LEASED' AND lease_until <= :now))
                ORDER BY scheduled_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE outbox_actions job SET state = 'LEASED', lease_until = :until,
                lease_token = :token, attempts = attempts + 1, updated_at = :now
            FROM picked WHERE job.id = picked.id RETURNING job.*
        """),
            {
                "kinds": list(KINDS),
                "now": now,
                "until": now + timedelta(seconds=30),
                "token": new_id(),
            },
        ).one_or_none()


def lock_job(connection: Connection, job, now: datetime):
    lead = connection.execute(
        text("""
        SELECT id, conversation_version, owner_id, state, identity_hold,
               EXISTS (SELECT FROM consent WHERE lead_id = leads.id AND state = 'SUPPRESSED') AS suppressed
        FROM leads WHERE id = :id FOR UPDATE
    """),
        {"id": job.lead_id},
    ).one()
    valid = connection.scalar(
        text("""
        SELECT id FROM outbox_actions WHERE id = :id AND state = 'LEASED'
        AND lease_token = :token AND lease_until > :now FOR UPDATE
    """),
        {"id": job.id, "token": job.lease_token, "now": now},
    )
    if not valid:
        raise LostLease()
    return lead


def set_status(
    connection: Connection,
    job,
    state: str,
    now: datetime,
    *,
    due=None,
    receipt=None,
    clear=True,
):
    connection.execute(
        text("""
        UPDATE outbox_actions SET state = :state, updated_at = :now,
            scheduled_at = COALESCE(:due, scheduled_at), lease_until = NULL, lease_token = NULL,
            provider_reference = COALESCE(:receipt, provider_reference),
            started_at = CASE WHEN :clear THEN NULL ELSE started_at END WHERE id = :id
    """),
        {
            "id": job.id,
            "state": state,
            "now": now,
            "due": due,
            "receipt": receipt,
            "clear": clear,
        },
    )


def begin_effect(engine: Engine, settings: Settings, job, now: datetime, *, offer=None):
    with engine.begin() as connection:
        lead = lock_job(connection, job, now)
        if not current_effect(lead, job):
            set_status(connection, job, "CANCELLED", now)
            if job.kind == "BOOK":
                set_meeting(connection, job, "FAILED")
            return "lead_changed"
        meeting_id = job.parameters.get("meeting_id")
        decision = authorize_and_reserve(
            connection,
            settings,
            ActionIntent(
                job.action_key,
                job.lead_id,
                job.decision_id,
                UUID(job.destination_ref),
                Action(job.kind, job.parameters.get("question_count", 0)),
                meeting_id=UUID(meeting_id) if meeting_id else None,
                service_required=True,
            ),
            now,
        )
        if not decision.allowed:
            set_status(connection, job, "CANCELLED", now)
            if job.kind == "CLARIFY":
                connection.execute(
                    text("""
                    UPDATE clarification_timers SET state = 'CANCELLED', resolved_at = :now
                    WHERE decision_id = :decision AND state = 'WAITING'
                """),
                    {"now": now, "decision": job.decision_id},
                )
            if job.kind == "BOOK":
                set_meeting(connection, job, "FAILED")
            return decision.reason
        if decision.template != job.template_ref:
            raise ValueError("template_mismatch")
        if job.kind == "BOOK":
            selected = connection.scalar(
                text("""
                INSERT INTO calendar_slot_claims (starts_at, meeting_id)
                SELECT starts_at, id FROM meetings WHERE id = :meeting AND lead_id = :lead AND state = 'PENDING'
                ON CONFLICT (starts_at) DO UPDATE SET meeting_id = EXCLUDED.meeting_id
                WHERE calendar_slot_claims.meeting_id = EXCLUDED.meeting_id
                RETURNING meeting_id
            """),
                {"meeting": meeting_id, "lead": job.lead_id},
            )
            if selected is None:
                raise ProviderError("slot_unavailable", "permanent")
        if offer is not None:
            slots, zone = offer
            connection.execute(
                text("""
                INSERT INTO booking_offers (action_id, slots, zone)
                VALUES (:id, CAST(:slots AS jsonb), :zone)
                ON CONFLICT (action_id) DO UPDATE SET slots = EXCLUDED.slots, zone = EXCLUDED.zone
            """),
                {"id": job.id, "slots": json.dumps(slots), "zone": zone},
            )
        connection.execute(
            text("UPDATE outbox_actions SET started_at = :now WHERE id = :id"),
            {"id": job.id, "now": now},
        )
        connection.execute(
            text("""
            INSERT INTO effect_attempts (action_id, lease_token, started_at) VALUES (:id, :token, :now)
        """),
            {"id": job.id, "token": job.lease_token, "now": now},
        )
        return None


def set_meeting(
    connection: Connection, job, state: str, receipt: Receipt | None = None
) -> None:
    connection.execute(
        text("""
        UPDATE meetings SET state = :state, provider_reference = COALESCE(:ref, provider_reference),
            join_url = COALESCE(:url, join_url) WHERE id = :id AND lead_id = :lead
    """),
        {
            "id": job.parameters["meeting_id"],
            "lead": job.lead_id,
            "state": state,
            "ref": receipt.reference if receipt else None,
            "url": receipt.join_url if receipt else None,
        },
    )
    if state in {"FAILED", "CANCELLED"}:
        connection.execute(
            text("DELETE FROM calendar_slot_claims WHERE meeting_id = :id"),
            {"id": job.parameters["meeting_id"]},
        )


def next_effect(
    connection: Connection, job, kind: str, template: str, now: datetime
) -> None:
    key = f"{job.action_key}:{kind.casefold()}"
    params = {"locale": job.parameters.get("locale", "en"), "question_count": 0}
    if kind == "CONFIRM":
        params["meeting_id"] = job.parameters["meeting_id"]
    elif "zone" in job.parameters:
        params["zone"] = job.parameters["zone"]
    binding = {
        "action": kind,
        "action_key": key,
        "identity_id": job.destination_ref,
        "question_count": 0,
        "meeting_id": params.get("meeting_id"),
    }
    connection.execute(
        text("""
        UPDATE decisions SET policy_result = jsonb_set(policy_result, '{child}', CAST(:binding AS jsonb))
        WHERE id = :decision
    """),
        {"decision": job.decision_id, "binding": json.dumps(binding)},
    )
    connection.execute(
        text("""
        INSERT INTO outbox_actions (id, lead_id, decision_id, inbound_event_id, conversation_version,
            action_key, kind, destination_ref, template_ref, parameters, scheduled_at, created_at, updated_at)
        VALUES (:id, :lead, :decision, :event, :version, :key, :kind, :destination, :template,
            CAST(:params AS jsonb), :now, :now, :now)
        ON CONFLICT (action_key) DO NOTHING
    """),
        {
            "id": new_id(),
            "lead": job.lead_id,
            "decision": job.decision_id,
            "event": job.inbound_event_id,
            "version": job.conversation_version,
            "key": key,
            "kind": kind,
            "destination": job.destination_ref,
            "template": template,
            "params": json.dumps(params),
            "now": now,
        },
    )


def succeed(engine: Engine, settings: Settings, job, receipt: Receipt, now: datetime):
    with engine.begin() as connection:
        lead = lock_job(connection, job, now)
        set_status(connection, job, "SUCCEEDED", now, receipt=receipt.reference)
        if job.kind == "BOOK":
            set_meeting(connection, job, "CONFIRMED", receipt)
        if job.kind == "CANCEL_BOOKING":
            set_meeting(connection, job, "CANCELLED")
        if not current_effect(lead, job):
            return
        if job.kind == "CLARIFY":
            connection.execute(
                text("""
                UPDATE clarification_timers SET due_at = :due
                WHERE decision_id = :id AND state = 'WAITING'
            """),
                {
                    "due": now + timedelta(hours=settings.clarification_no_reply_hours),
                    "id": job.decision_id,
                },
            )
        steps = {
            "BOOK": (State.BOOKING, State.BOOKED),
            "FOLLOW_UP": (State.SCORED, State.FOLLOW_UP_SENT),
            "CANCEL_BOOKING": (
                State.BOOKED,
                State.BOOKING if job.parameters.get("reschedule") else State.PARKED,
            ),
        }
        if job.kind in steps:
            start, target = steps[job.kind]
            if lead.state != start.value:
                return
            new_state = transition(start, target, source="confirmation")
            connection.execute(
                text(
                    "UPDATE leads SET state = :state, updated_at = :now WHERE id = :id"
                ),
                {"state": new_state.value, "now": now, "id": job.lead_id},
            )
        if job.kind == "BOOK":
            next_effect(connection, job, "CONFIRM", "confirmed", now)
        if job.kind == "CANCEL_BOOKING" and job.parameters.get("reschedule"):
            next_effect(connection, job, "OFFER", "offer", now)


def current_effect(lead, job) -> bool:
    return (
        lead.conversation_version == job.conversation_version
        and not lead.suppressed
        and not lead.identity_hold
        and lead.owner_id is None
        and lead.state not in {"HUMAN_REVIEW", "CLOSED"}
    )


def fail(engine: Engine, job, code: str, disposition: str, now: datetime) -> str:
    with engine.begin() as connection:
        lead = lock_job(connection, job, now)
        if disposition in {"transient", "reconcile"} and job.attempts < MAX_ATTEMPTS:
            due = now + timedelta(seconds=5 * 3 ** (job.attempts - 1))
            set_status(
                connection,
                job,
                "PENDING",
                now,
                due=due,
                clear=disposition == "transient",
            )
            return "RETRY"
        if (
            job.kind == "BOOK"
            and code == "slot_unavailable"
            and current_effect(lead, job)
        ):
            set_meeting(connection, job, "FAILED")
            set_status(connection, job, "CANCELLED", now)
            next_effect(connection, job, "OFFER", "offer", now)
            return "ALTERNATIVES"
        unknown = disposition in {"unknown", "reconcile"}
        state = "UNRESOLVED" if unknown else "FAILED"
        set_status(connection, job, state, now, clear=not unknown)
        if job.kind == "BOOK":
            set_meeting(connection, job, state)
        connection.execute(
            text("""
            INSERT INTO error_queue (id, action_id, event_id, error_code, created_at)
            VALUES (:id, :action, :event, :code, :now)
        """),
            {
                "id": new_id(),
                "action": job.id,
                "event": job.inbound_event_id,
                "code": code,
                "now": now,
            },
        )
        record_review(
            connection,
            job.lead_id,
            ("delivery_uncertain" if unknown else "delivery_failed",),
            now,
            new_id,
        )
        return state


def replay_failed(engine: Engine, action_id: UUID, now: datetime) -> bool:
    """Reopen a known-no-effect, retryable job using the same provider key."""
    with engine.begin() as connection:
        lead = connection.execute(
            text("""
            SELECT l.id, l.conversation_version, l.owner_id, l.identity_hold, l.state,
                   EXISTS (SELECT FROM consent WHERE lead_id = l.id AND state = 'SUPPRESSED') AS suppressed
            FROM leads l JOIN outbox_actions a ON a.lead_id = l.id WHERE a.id = :id FOR UPDATE OF l
        """),
            {"id": action_id},
        ).one_or_none()
        if lead is None:
            return False
        job = connection.execute(
            text("""
            SELECT * FROM outbox_actions WHERE id = :id AND state = 'FAILED' AND started_at IS NULL
            AND kind = ANY(:kinds) FOR UPDATE
        """),
            {"id": action_id, "kinds": list(KINDS)},
        ).one_or_none()
        if job is None or not current_effect(lead, job):
            return False
        error = connection.scalar(
            text("""
            SELECT id FROM error_queue WHERE action_id = :id AND state = 'OPEN'
            AND error_code IN ('rate_limited','provider_unavailable') ORDER BY created_at DESC LIMIT 1
        """),
            {"id": action_id},
        )
        if error is None:
            return False
        other = connection.scalar(
            text("""
            SELECT EXISTS (SELECT FROM error_queue e JOIN outbox_actions a ON a.id = e.action_id
                           WHERE a.lead_id = :lead AND e.state = 'OPEN' AND e.id <> :error)
                OR EXISTS (SELECT FROM reviews WHERE lead_id = :lead AND state IN ('OPEN','CLAIMED')
                           AND (owner_id IS NOT NULL OR reasons <> '["delivery_failed"]'::jsonb))
        """),
            {"lead": lead.id, "error": error},
        )
        if other:
            return False
        connection.execute(
            text(
                "UPDATE error_queue SET state = 'RESOLVED', resolved_at = :now WHERE id = :id"
            ),
            {"now": now, "id": error},
        )
        connection.execute(
            text("""
            UPDATE reviews SET state = 'CLOSED', updated_at = :now
            WHERE lead_id = :lead AND state = 'OPEN' AND reasons = '["delivery_failed"]'::jsonb
        """),
            {"now": now, "lead": lead.id},
        )
        connection.execute(
            text("UPDATE outbox_actions SET attempts = 0 WHERE id = :id"),
            {"id": job.id},
        )
        if job.kind == "BOOK":
            set_meeting(connection, job, "PENDING")
        set_status(connection, job, "PENDING", now, due=now)
        return True
