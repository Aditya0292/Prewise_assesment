from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.privacy import AuditEvent, record_activity
from app.runtime import new_id


def cancel_waiting_clarification(
    connection: Connection, lead_id: UUID, now: datetime
) -> None:
    cancelled = connection.execute(
        text("""
            UPDATE clarification_timers SET state = 'CANCELLED', resolved_at = :now
            WHERE lead_id = :lead AND state = 'WAITING'
            RETURNING decision_id
        """),
        {"lead": lead_id, "now": now},
    ).scalar_one_or_none()
    if cancelled is None:
        return
    connection.execute(
        text("""
            UPDATE outbox_actions SET state = 'CANCELLED', updated_at = :now
            WHERE decision_id = :decision AND kind = 'CLARIFY' AND state = 'PENDING' AND started_at IS NULL
        """),
        {"decision": cancelled, "now": now},
    )
    record_activity(
        connection, AuditEvent.CLARIFICATION_CANCELLED, lead_id, now, new_id()
    )
