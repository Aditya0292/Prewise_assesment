from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.action_policy import POLICY, Action, Permission, TrustedState, evaluate_action
from app.consent import record_review
from app.runtime import new_id
from app.settings import Settings


@dataclass(frozen=True)
class ActionIntent:
    key: str
    lead_id: UUID
    decision_id: UUID
    identity_id: UUID
    action: Action
    meeting_id: UUID | None = None
    service_required: bool = False
    retry_exhausted: bool = False


def quota_exhausted(
    connection: Connection,
    lead_id: UUID,
    action: Action,
    now: datetime,
    *,
    decision_id: UUID | None = None,
    qualification_id: UUID | None = None,
) -> bool:
    limits = POLICY["limits"]
    counts = connection.execute(
        text("""
            SELECT
                (SELECT count(*) FROM action_reservations
                 WHERE lead_id = :lead AND reserved_at > :since AND kind NOT IN ('BOOK','CANCEL_BOOKING')) AS messages,
                (SELECT count(*) FROM action_reservations
                 WHERE lead_id = :lead AND reserved_at > :since AND kind = 'REMINDER') AS reminders,
                (SELECT count(*) FROM action_reservations
                 WHERE decision_id = :decision AND kind NOT IN ('BOOK','CANCEL_BOOKING')) AS decision_messages,
                (SELECT count(*) FROM action_reservations
                 WHERE decision_id = :decision AND kind IN ('BOOK','CANCEL_BOOKING')) AS decision_bookings,
                (SELECT COALESCE(sum(questions), 0) FROM action_reservations
                 WHERE qualification_id = :qualification) AS qualification_questions
        """),
        {
            "lead": lead_id,
            "since": now - timedelta(hours=limits["rolling_window_hours"]),
            "decision": decision_id,
            "qualification": qualification_id,
        },
    ).one()
    if action.kind in {"BOOK", "CANCEL_BOOKING"}:
        return counts.decision_bookings > 0
    return (
        counts.messages >= limits["automated_messages_per_window"]
        or counts.decision_messages >= limits["outbound_per_decision"]
        or (
            action.kind == "REMINDER"
            and counts.reminders >= limits["unsolicited_reminders_per_window"]
        )
        or counts.qualification_questions + action.questions
        > limits["clarification_questions_per_qualification"]
    )


def authorize_and_reserve(
    engine: Engine | Connection, settings: Settings, intent: ActionIntent, now: datetime
) -> Permission:
    """Read current permission under the lead lock and reserve one bounded effect."""
    limits = POLICY["limits"]
    since = now - timedelta(hours=limits["rolling_window_hours"])
    params = {
        "lead": intent.lead_id,
        "decision": intent.decision_id,
        "identity": intent.identity_id,
        "key": intent.key,
        "kind": intent.action.kind,
        "questions": intent.action.questions,
        "meeting": intent.meeting_id,
        "now": now,
        "since": since,
    }
    with (
        engine.begin() if isinstance(engine, Engine) else nullcontext(engine)
    ) as connection:
        lead = connection.execute(
            text("""
                SELECT identity_hold, owner_id, conversation_version FROM leads
                WHERE id = :lead FOR UPDATE
            """),
            params,
        ).one_or_none()
        if lead is None:
            return Permission(False, "unknown_lead")
        current = connection.execute(
            text("""
                SELECT EXISTS (SELECT FROM consent WHERE lead_id = :lead AND state = 'SUPPRESSED')
                           AS suppressed,
                       EXISTS (SELECT FROM reviews WHERE lead_id = :lead AND state IN ('OPEN', 'CLAIMED'))
                           AS review_pending,
                       EXISTS (SELECT FROM identities WHERE id = :identity AND lead_id = :lead
                               AND verification_provenance IS NOT NULL) AS recipient_verified,
                       EXISTS (SELECT FROM meetings WHERE id = :meeting AND lead_id = :lead
                               AND state = 'CONFIRMED' AND provider_reference IS NOT NULL)
                           AS booking_confirmed,
                       d.confidence, d.qualification_id, d.conversation_version AS decision_version,
                       d.policy_result
                FROM (SELECT 1) AS subject
                LEFT JOIN decisions d ON d.id = :decision AND d.lead_id = :lead
            """),
            params,
        ).one()
        permission = evaluate_action(
            TrustedState(
                suppressed=current.suppressed,
                automation_paused=settings.automation_paused,
                identity_conflict=lead.identity_hold,
                human_owned=lead.owner_id is not None,
                review_pending=current.review_pending,
                recipient_verified=current.recipient_verified,
                retry_exhausted=intent.retry_exhausted,
                confidence=float(current.confidence)
                if current.confidence is not None
                else 0,
                booking_confirmed=current.booking_confirmed,
            ),
            intent.action,
        )
        if not permission.allowed or intent.action.kind == "REVIEW":
            return permission
        if current.decision_version != lead.conversation_version:
            return Permission(False, "stale_decision")
        if "action" in current.policy_result:
            expected = current.policy_result
            child = expected.get("child")
            if child and child.get("action_key") == intent.key:
                expected = child
            if (
                expected["action"] != intent.action.kind
                or expected.get("action_key") != intent.key
                or expected.get("identity_id") != str(intent.identity_id)
                or expected.get("question_count") != intent.action.questions
                or expected.get("meeting_id")
                != (str(intent.meeting_id) if intent.meeting_id else None)
            ):
                return Permission(False, "decision_action_mismatch")
        if intent.action.kind == "CLARIFY" and current.qualification_id is None:
            return Permission(False, "qualification_required")

        previous = connection.execute(
            text("""
                SELECT lead_id, decision_id, identity_id, meeting_id, kind, questions, reserved_at
                FROM action_reservations WHERE action_key = :key
            """),
            params,
        ).one_or_none()
        if previous is not None:
            same_action = (
                intent.lead_id,
                intent.decision_id,
                intent.identity_id,
                intent.meeting_id,
                intent.action.kind,
                intent.action.questions,
            ) == tuple(previous)[:-1]
            if not same_action:
                return Permission(False, "reservation_conflict")
            return (
                permission
                if previous.reserved_at > since
                else Permission(False, "reservation_expired")
            )

        if quota_exhausted(
            connection,
            intent.lead_id,
            intent.action,
            now,
            decision_id=intent.decision_id,
            qualification_id=current.qualification_id,
        ):
            if intent.service_required:
                record_review(
                    connection, intent.lead_id, ("quota_exhausted",), now, new_id
                )
            return Permission(False, "quota_exhausted")

        inserted = connection.execute(
            text("""
                INSERT INTO action_reservations
                    (action_key, lead_id, decision_id, qualification_id, identity_id,
                     meeting_id, kind, questions, reserved_at)
                VALUES (:key, :lead, :decision, :qualification, :identity, :meeting,
                        :kind, :questions, :now)
                ON CONFLICT (action_key) DO NOTHING RETURNING action_key
            """),
            {**params, "qualification": current.qualification_id},
        ).scalar_one_or_none()
        return permission if inserted else Permission(False, "reservation_conflict")
