import json
from collections.abc import Callable
from datetime import datetime
from html import escape
from pathlib import Path
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.consent import KNOWN_REASONS, cancel_pending_effects, suppress_lead
from app.decisions.states import ConversationState, transition
from app.feedback import Candidate, Correction, active_policy, promote, propose
from app.privacy import AuditEvent, record_activity
from app.settings import LOCAL_HOSTS, Settings


class VersionCheck(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    expected_version: Annotated[int, Field(ge=0, le=2_147_483_647)]


def owned_lead(
    connection: Connection, lead_id: UUID, reviewer: UUID, *, lock: bool = False
):
    row = (
        connection.execute(
            text(
                """
            SELECT leads.id, leads.owner_id, leads.state, leads.identity_hold,
                   leads.conversation_version, leads.original_source,
                   COALESCE(consent.state, 'UNKNOWN') AS consent
            FROM leads LEFT JOIN consent ON consent.lead_id = leads.id
            WHERE leads.id = :lead AND leads.owner_id = :owner
        """
                + (" FOR UPDATE OF leads" if lock else " FOR SHARE OF leads")
            ),
            {"lead": lead_id, "owner": reviewer},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "not_found")
    return row


def reviewer_router(
    settings: Settings,
    engine: Engine,
    clock: Callable[[], datetime],
    id_factory: Callable[[], UUID],
) -> APIRouter:
    router = APIRouter(prefix="/reviewer")

    def authenticate(request: Request) -> UUID:
        if request.client is None or request.client.host not in LOCAL_HOSTS:
            raise HTTPException(403, "loopback_required")
        credentials = request.headers.getlist("Authorization")
        if len(credentials) == 1:
            scheme, _, value = credentials[0].partition(" ")
            if scheme.lower() == "bearer" and value:
                for reviewer_id, token in settings.reviewer_tokens.items():
                    if compare_digest(
                        value.encode(), token.get_secret_value().encode()
                    ):
                        return reviewer_id
        raise HTTPException(
            401, "reviewer_unauthorized", headers={"WWW-Authenticate": "Bearer"}
        )

    Reviewer = Annotated[UUID, Depends(authenticate)]

    @router.get("/leads")
    def list_leads(reviewer: Reviewer):
        with engine.connect() as connection:
            rows = connection.execute(
                text("""
                    SELECT id, state, original_source, conversation_version
                    FROM leads WHERE owner_id = :reviewer ORDER BY updated_at DESC, id LIMIT 100
                """),
                {"reviewer": reviewer},
            ).mappings()
            return [dict(row) for row in rows]

    @router.get("/reviews")
    def list_reviews(reviewer: Reviewer):
        with engine.connect() as connection:
            rows = connection.execute(
                text("""
                    SELECT r.id, r.lead_id, r.state, r.urgency, r.reasons, l.conversation_version
                    FROM reviews r JOIN leads l ON l.id = r.lead_id
                    WHERE r.state IN ('OPEN', 'CLAIMED')
                      AND (r.owner_id IS NULL OR r.owner_id = :reviewer)
                      AND (l.owner_id IS NULL OR l.owner_id = :reviewer)
                    ORDER BY r.urgency DESC, r.created_at, r.id LIMIT 100
                """),
                {"reviewer": reviewer},
            ).mappings()
            return [
                {**row, "reasons": sorted(KNOWN_REASONS.intersection(row["reasons"]))}
                for row in rows
            ]

    @router.get("/leads/{lead_id}")
    def lead_detail(lead_id: UUID, reviewer: Reviewer):
        with engine.begin() as connection:
            lead = owned_lead(connection, lead_id, reviewer)
            rows = connection.execute(
                text("""
                    SELECT source, role, body, created_at
                    FROM messages WHERE lead_id = :lead
                    ORDER BY conversation_version DESC, created_at DESC, id LIMIT 50
                """),
                {"lead": lead_id},
            )
            return {
                **lead,
                "decision": connection.execute(
                    text("""
                    SELECT id,label,score,confidence,reason,policy_version,prompt_version,
                        signals -> 'components' AS components, policy_result ->> 'action' AS action
                    FROM decisions WHERE lead_id = :lead ORDER BY conversation_version DESC LIMIT 1
                """),
                    {"lead": lead_id},
                )
                .mappings()
                .one_or_none(),
                "feedback": [
                    dict(row)
                    for row in connection.execute(
                        text("""
                    SELECT f.id,f.corrected_label,f.reason,f.created_at,f.approved_at
                    FROM feedback f JOIN decisions d ON d.id=f.decision_id
                    WHERE d.lead_id=:lead ORDER BY f.created_at DESC LIMIT 30
                """),
                        {"lead": lead_id},
                    ).mappings()
                ],
                "failed_jobs": [
                    dict(row)
                    for row in connection.execute(
                        text("""
                    SELECT id,kind,state,attempts,updated_at FROM outbox_actions
                    WHERE lead_id=:lead AND state IN ('FAILED','UNRESOLVED') ORDER BY updated_at DESC LIMIT 30
                """),
                        {"lead": lead_id},
                    ).mappings()
                ],
                "messages": [
                    {
                        "source": row.source,
                        "role": row.role,
                        "body_escaped": escape(row.body),
                        "created_at": row.created_at,
                    }
                    for row in rows
                ],
            }

    @router.get("/leads/{lead_id}/audit")
    def export_audit(lead_id: UUID, reviewer: Reviewer):
        with engine.begin() as connection:
            owned_lead(connection, lead_id, reviewer)
            rows = connection.execute(
                text("""
                    SELECT kind, created_at FROM activity_history
                    WHERE lead_id = :lead AND kind = ANY(:allowed)
                    ORDER BY created_at, id LIMIT 1000
                """),
                {"lead": lead_id, "allowed": [item.value for item in AuditEvent]},
            ).mappings()
            return [dict(row) for row in rows]

    @router.post("/reviews/{review_id}/claim")
    def claim(review_id: UUID, change: VersionCheck, reviewer: Reviewer):
        now = clock()
        with engine.begin() as connection:
            lead = connection.execute(
                text("""
                    SELECT l.id, l.conversation_version, l.state
                    FROM leads l JOIN reviews r ON r.lead_id = l.id
                    WHERE r.id = :review AND (l.owner_id IS NULL OR l.owner_id = :actor)
                    FOR UPDATE OF l
                """),
                {"review": review_id, "actor": reviewer},
            ).one_or_none()
            if lead is None:
                raise HTTPException(404, "not_found")
            review = connection.execute(
                text("SELECT owner_id, state FROM reviews WHERE id = :review"),
                {"review": review_id},
            ).one()
            if review.owner_id not in (None, reviewer):
                raise HTTPException(404, "not_found")
            if (
                lead.conversation_version != change.expected_version
                or review.state == "CLOSED"
            ):
                raise HTTPException(409, "stale_review")
            if review.state == "CLAIMED" and review.owner_id == reviewer:
                return {
                    "review_id": review_id,
                    "conversation_version": lead.conversation_version,
                }
            current = ConversationState(lead.state)
            takeover_state = (
                current
                if current == ConversationState.CLOSED
                else transition(
                    current, ConversationState.HUMAN_REVIEW, source="reviewer"
                )
            )
            params = {
                "review": review_id,
                "lead": lead.id,
                "actor": reviewer,
                "now": now,
                "state": takeover_state.value,
            }
            connection.execute(
                text("""
                    UPDATE reviews SET state = 'CLAIMED', owner_id = :actor, updated_at = :now
                    WHERE id = :review
                """),
                params,
            )
            version = connection.execute(
                text("""
                    UPDATE leads SET owner_id = :actor, updated_at = :now, state = :state,
                        conversation_version = conversation_version + 1
                    WHERE id = :lead RETURNING conversation_version
                """),
                params,
            ).scalar_one()
            cancel_pending_effects(connection, lead.id, now)
            record_activity(
                connection,
                AuditEvent.REVIEW_CLAIMED,
                lead.id,
                now,
                id_factory(),
                actor_id=reviewer,
            )
            return {"review_id": review_id, "conversation_version": version}

    @router.post("/leads/{lead_id}/opt-out")
    def opt_out(lead_id: UUID, change: VersionCheck, reviewer: Reviewer):
        with engine.begin() as connection:
            lead = owned_lead(connection, lead_id, reviewer, lock=True)
            if lead["conversation_version"] != change.expected_version:
                raise HTTPException(409, "stale_lead")
            changed = suppress_lead(
                connection, lead_id, clock(), id_factory, actor_id=reviewer
            )
            return {
                "consent": "SUPPRESSED",
                "conversation_version": change.expected_version + int(changed),
            }

    @router.get("/dashboard")
    def dashboard_data(reviewer: Reviewer):
        with engine.connect() as connection:
            rows = (
                connection.execute(
                    text("""
                SELECT a.id,a.lead_id,a.kind,a.state,a.updated_at FROM outbox_actions a
                JOIN leads l ON l.id=a.lead_id WHERE l.owner_id=:owner AND a.state IN ('FAILED','UNRESOLVED')
                ORDER BY a.updated_at DESC LIMIT 100
            """),
                    {"owner": reviewer},
                )
                .mappings()
                .all()
            )
            policy = active_policy(connection)
        # Only aggregate metrics from the known synthetic report are exposed.
        report_path = (
            Path(__file__).resolve().parents[1]
            / "docs/evidence/evaluation/corrected-heldout/report.json"
        )
        evaluation = []
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
            for run in report["runs"]:
                a = run["aggregate"]
                if run["mode"] == "offline" and run["variant"] in ("A", "B"):
                    evaluation.append(
                        {
                            "variant": run["variant"],
                            "mode": "offline",
                            "n": a["n"],
                            "accuracy": a["accuracy"],
                            "hot_recall": a["classes"]["HOT"]["recall"],
                            "routing": a["routing"]["accuracy"],
                        }
                    )
        except (OSError, ValueError, KeyError, TypeError):
            evaluation = []
        return {
            "mode": settings.mode,
            "as_of": clock(),
            "reviewer_id": reviewer,
            "policy_admin": reviewer in settings.policy_admin_ids,
            "policy": {
                "version": policy.version,
                "warm_min": policy.warm_min,
                "hot_min": policy.hot_min,
            },
            "failed_jobs": [dict(row) for row in rows],
            "evaluation": evaluation,
        }

    @router.post("/leads/{lead_id}/feedback")
    def correct(lead_id: UUID, change: Correction, reviewer: Reviewer):
        now = clock()
        with engine.begin() as connection:
            lead = owned_lead(connection, lead_id, reviewer, lock=True)
            if lead["conversation_version"] != change.expected_version:
                raise HTTPException(409, "stale_lead")
            decision = connection.execute(
                text("""
                SELECT id,label,policy_version FROM decisions WHERE lead_id=:lead
                ORDER BY conversation_version DESC LIMIT 1
            """),
                {"lead": lead_id},
            ).one_or_none()
            if decision is None or decision.id != change.decision_id:
                raise HTTPException(409, "stale_decision")
            if decision.label == change.corrected_label:
                raise HTTPException(422, "unchanged_label")
            active = connection.scalar(
                text("SELECT id FROM feedback WHERE decision_id=:decision LIMIT 1"),
                {"decision": decision.id},
            )
            if active:
                raise HTTPException(409, "feedback_exists")
            fid = id_factory()
            connection.execute(
                text("""
                INSERT INTO feedback (id,decision_id,reviewer_id,policy_version,corrected_label,reason,created_at)
                VALUES (:id,:decision,:actor,:policy,:label,:reason,:now)
            """),
                {
                    "id": fid,
                    "decision": decision.id,
                    "actor": reviewer,
                    "policy": decision.policy_version,
                    "label": change.corrected_label,
                    "reason": change.reason,
                    "now": now,
                },
            )
            connection.execute(
                text(
                    "UPDATE leads SET conversation_version=conversation_version+1,updated_at=:now WHERE id=:lead"
                ),
                {"lead": lead_id, "now": now},
            )
            cancel_pending_effects(connection, lead_id, now)
            record_activity(
                connection,
                AuditEvent.FEEDBACK_RECORDED,
                lead_id,
                now,
                id_factory(),
                actor_id=reviewer,
            )
            return {
                "feedback_id": fid,
                "status": "PENDING",
                "conversation_version": change.expected_version + 1,
            }

    @router.post("/feedback/{feedback_id}/approve")
    def approve(feedback_id: UUID, change: VersionCheck, reviewer: Reviewer):
        if reviewer not in settings.policy_admin_ids:
            raise HTTPException(403, "policy_admin_required")
        with engine.begin() as connection:
            feedback = connection.execute(
                text("""
                SELECT f.id,f.approved_at,f.corrected_label,d.lead_id,d.score,d.signals
                FROM feedback f JOIN decisions d ON d.id=f.decision_id WHERE f.id=:id
            """),
                {"id": feedback_id},
            ).one_or_none()
            if feedback is None:
                raise HTTPException(404, "not_found")
            lead = (
                connection.execute(
                    text("""
                    SELECT id, conversation_version FROM leads
                    WHERE id = :lead FOR UPDATE
                """),
                    {"lead": feedback.lead_id},
                )
                .mappings()
                .one_or_none()
            )
            if lead is None:
                raise HTTPException(404, "not_found")
            if lead["conversation_version"] != change.expected_version:
                raise HTTPException(409, "stale_lead")
            if not connection.scalar(
                text("""
                UPDATE feedback SET approved_at=:now,approved_by=:actor
                WHERE id=:id AND approved_at IS NULL RETURNING id
            """),
                {"id": feedback_id, "now": clock(), "actor": reviewer},
            ):
                raise HTTPException(409, "already_approved")
            connection.execute(
                text("""
                INSERT INTO feedback_regressions(feedback_id,score,override,expected_label,created_at)
                VALUES (:id,:score,:override,:label,:now)
            """),
                {
                    "id": feedback_id,
                    "score": feedback.score,
                    "override": feedback.signals.get("override"),
                    "label": feedback.corrected_label,
                    "now": clock(),
                },
            )
            record_activity(
                connection,
                AuditEvent.FEEDBACK_APPROVED,
                feedback.lead_id,
                clock(),
                id_factory(),
                actor_id=reviewer,
            )
            return {"status": "APPROVED"}

    @router.post("/policies")
    def propose_policy(candidate: Candidate, reviewer: Reviewer):
        if reviewer not in settings.policy_admin_ids:
            raise HTTPException(403, "policy_admin_required")
        with engine.begin() as connection:
            return propose(connection, candidate, reviewer, clock())

    @router.post("/policies/{version}/promote")
    def promote_policy(version: str, reviewer: Reviewer):
        if reviewer not in settings.policy_admin_ids:
            raise HTTPException(403, "policy_admin_required")
        with engine.begin() as connection:
            result = promote(connection, version, reviewer)
            if result is None:
                raise HTTPException(409, "comparison_stale_or_unimproved")
            return {"status": "PROMOTED", "version": version, **result}

    return router
