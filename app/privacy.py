import logging
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.runtime import new_id

logger = logging.getLogger("leadpilot.security")


class AuditEvent(StrEnum):
    INBOUND_ACCEPTED = "INBOUND_ACCEPTED"
    CONSENT_SUPPRESSED = "CONSENT_SUPPRESSED"
    REVIEW_RECORDED = "REVIEW_RECORDED"
    REVIEW_CLAIMED = "REVIEW_CLAIMED"
    QUALIFICATION_VALIDATED = "QUALIFICATION_VALIDATED"
    QUALIFICATION_FALLBACK = "QUALIFICATION_FALLBACK"
    DECISION_RECORDED = "DECISION_RECORDED"
    CONVERSATION_TRANSITION = "CONVERSATION_TRANSITION"
    CLARIFICATION_CANCELLED = "CLARIFICATION_CANCELLED"
    CLARIFICATION_EXPIRED = "CLARIFICATION_EXPIRED"
    FEEDBACK_RECORDED = "FEEDBACK_RECORDED"
    FEEDBACK_APPROVED = "FEEDBACK_APPROVED"


def record_activity(
    connection: Connection,
    event: AuditEvent,
    lead_id: UUID,
    now: datetime,
    activity_id: UUID,
    *,
    actor_id: UUID | None = None,
) -> None:
    connection.execute(
        text("""
            INSERT INTO activity_history (id, lead_id, actor_id, kind, created_at)
            VALUES (:id, :lead, :actor, :kind, :now)
        """),
        {
            "id": activity_id,
            "lead": lead_id,
            "actor": actor_id,
            "kind": event.value,
            "now": now,
        },
    )


def storage_unavailable() -> JSONResponse:
    correlation_id = str(new_id())
    logger.warning("storage_unavailable correlation_id=%s", correlation_id)
    return JSONResponse(
        status_code=503,
        content={"error": "storage_unavailable", "correlation_id": correlation_id},
        headers={"Retry-After": "1"},
    )
