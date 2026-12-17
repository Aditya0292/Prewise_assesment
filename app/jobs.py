from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.runtime import new_id


@dataclass(frozen=True)
class IntakeLease:
    id: UUID
    event_id: UUID
    token: UUID
    attempts: int


def claim_intake_job(
    engine: Engine,
    now: datetime,
    *,
    serial_per_lead: bool = False,
    include_holds: bool = False,
) -> IntakeLease | None:
    """Lease one due intake job or reclaim an expired intake lease."""
    token = new_id()
    with engine.begin() as connection:
        row = connection.execute(
            text("""
                WITH next_job AS (
                    SELECT job.id FROM outbox_actions job
                    JOIN leads ON leads.id = job.lead_id
                    WHERE job.kind = 'PROCESS_INBOUND' AND (:include_holds OR NOT leads.identity_hold)
                      AND ((job.state = 'PENDING' AND job.scheduled_at <= :now)
                           OR (job.state = 'LEASED' AND job.lease_until <= :now))
                      AND (NOT :serial OR NOT EXISTS (
                          SELECT FROM outbox_actions earlier
                          WHERE earlier.lead_id = job.lead_id AND earlier.kind = 'PROCESS_INBOUND'
                            AND earlier.conversation_version < job.conversation_version
                            AND earlier.state IN ('PENDING', 'LEASED')
                      ))
                    ORDER BY job.scheduled_at, job.id
                    LIMIT 1 FOR UPDATE OF job SKIP LOCKED
                )
                UPDATE outbox_actions job
                SET state = 'LEASED', lease_until = :until, lease_token = :token,
                    attempts = job.attempts + 1, updated_at = :now
                FROM next_job WHERE job.id = next_job.id
                RETURNING job.id, job.inbound_event_id, job.lease_token, job.attempts
            """),
            {
                "now": now,
                "until": now + timedelta(seconds=30),
                "token": token,
                "serial": serial_per_lead,
                "include_holds": include_holds,
            },
        ).one_or_none()
        if row is None:
            return None
        return IntakeLease(row.id, row.inbound_event_id, row.lease_token, row.attempts)
