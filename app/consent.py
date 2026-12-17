import json
from collections.abc import Callable, Iterable
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.decisions.timers import cancel_waiting_clarification
from app.privacy import AuditEvent, record_activity
from app.runtime import new_id
from app.safety import SafetySignals

URGENT_REASONS = frozenset(
    {
        "human_request",
        "complaint",
        "legal",
        "abuse",
        "identity_conflict",
        "priority_qualification",
    }
)
KNOWN_REASONS = URGENT_REASONS | {
    "ambiguous_stop",
    "manipulation",
    "quota_exhausted",
    "qualification_failed",
    "qualification_conflict",
    "routing_uncertainty",
    "clarification_expired",
    "delivery_failed",
    "delivery_uncertain",
}


def cancel_pending_effects(
    connection: Connection, lead_id: UUID, now: datetime
) -> None:
    cancel_waiting_clarification(connection, lead_id, now)
    connection.execute(
        text("""
            UPDATE outbox_actions SET state = 'CANCELLED', updated_at = :now
            WHERE lead_id = :lead AND state = 'PENDING' AND started_at IS NULL AND kind <> 'PROCESS_INBOUND'
        """),
        {"lead": lead_id, "now": now},
    )
    connection.execute(
        text("""
            WITH stopped AS (
                UPDATE meetings SET state = 'FAILED' WHERE lead_id = :lead AND state = 'PENDING'
                AND EXISTS (SELECT FROM outbox_actions WHERE lead_id = :lead AND kind = 'BOOK'
                            AND state = 'CANCELLED' AND parameters ->> 'meeting_id' = meetings.id::text)
                RETURNING id
            )
            DELETE FROM calendar_slot_claims WHERE meeting_id IN (SELECT id FROM stopped)
        """),
        {"lead": lead_id},
    )


def suppress_lead(
    connection: Connection,
    lead_id: UUID,
    now: datetime,
    id_factory: Callable[[], UUID],
    *,
    event_id: UUID | None = None,
    actor_id: UUID | None = None,
) -> bool:
    """Persist suppression while the caller holds the lead row lock."""
    params = {"lead": lead_id, "event": event_id, "now": now}
    changed = connection.execute(
        text("""
            INSERT INTO consent (lead_id, source_event_id, state, updated_at)
            VALUES (:lead, :event, 'SUPPRESSED', :now)
            ON CONFLICT (lead_id) DO UPDATE
            SET state = EXCLUDED.state, source_event_id = EXCLUDED.source_event_id,
                updated_at = EXCLUDED.updated_at
            WHERE consent.state <> 'SUPPRESSED'
            RETURNING lead_id
        """),
        params,
    ).scalar_one_or_none()
    cancel_pending_effects(connection, lead_id, now)
    if changed is None:
        return False
    connection.execute(
        text("""
            UPDATE leads SET updated_at = :now,
                conversation_version = conversation_version + :increment
            WHERE id = :lead
        """),
        {**params, "increment": 1 if event_id is None else 0},
    )
    record_activity(
        connection,
        AuditEvent.CONSENT_SUPPRESSED,
        lead_id,
        now,
        id_factory(),
        actor_id=actor_id,
    )
    return True


def record_review(
    connection: Connection,
    lead_id: UUID,
    reasons: Iterable[str],
    now: datetime,
    id_factory: Callable[[], UUID],
) -> None:
    reasons = KNOWN_REASONS.intersection(reasons)
    if not reasons:
        return
    updated = connection.execute(
        text("""
            INSERT INTO reviews (id, lead_id, owner_id, urgency, reasons, safe_summary, next_step,
                                 created_at, updated_at)
            SELECT :id, leads.id, leads.owner_id, :urgency, CAST(:reasons AS jsonb),
                   'Review required by lead safety policy.',
                   'Assess the listed reasons before resuming automation.', :now, :now
            FROM leads WHERE leads.id = :lead
            ON CONFLICT (lead_id) WHERE state IN ('OPEN', 'CLAIMED')
            DO UPDATE SET urgency = CASE WHEN EXCLUDED.urgency = 'URGENT' THEN 'URGENT'
                                          ELSE reviews.urgency END,
                reasons = (SELECT jsonb_agg(DISTINCT reason ORDER BY reason)
                           FROM jsonb_array_elements_text(reviews.reasons || EXCLUDED.reasons) AS r(reason)),
                updated_at = EXCLUDED.updated_at
            WHERE NOT reviews.reasons @> EXCLUDED.reasons
            RETURNING reviews.id
        """),
        {
            "id": id_factory(),
            "lead": lead_id,
            "urgency": "URGENT" if reasons & URGENT_REASONS else "NORMAL",
            "reasons": json.dumps(sorted(reasons)),
            "now": now,
        },
    ).scalar_one_or_none()
    if updated is not None:
        record_activity(
            connection, AuditEvent.REVIEW_RECORDED, lead_id, now, id_factory()
        )


def apply_intake_safety(
    connection: Connection,
    lead_id: UUID,
    event_id: UUID,
    signals: SafetySignals,
    now: datetime,
    id_factory: Callable[[], UUID],
) -> None:
    if signals.suppress:
        suppress_lead(connection, lead_id, now, id_factory, event_id=event_id)
    if signals.review_reasons:
        record_review(connection, lead_id, signals.review_reasons, now, id_factory)


def model_review_reasons(flags: Iterable[str]) -> set[str]:
    supported = {"human_request", "complaint", "legal", "abuse", "manipulation"}
    flags = {flag for flag in flags if isinstance(flag, str)}
    reasons = flags & supported
    if flags & {"opt_out", "uncertain"}:
        reasons.add("ambiguous_stop")
    return reasons


def apply_model_risks(
    engine: Engine, lead_id: UUID, flags: Iterable[str], now: datetime
) -> None:
    """Treat model flags as review suggestions with no consent or permission authority."""
    reasons = model_review_reasons(flags)
    if not reasons:
        return
    with engine.begin() as connection:
        locked = connection.execute(
            text("SELECT id FROM leads WHERE id = :id FOR UPDATE"), {"id": lead_id}
        ).scalar_one_or_none()
        if locked is not None:
            record_review(connection, lead_id, reasons, now, new_id)
