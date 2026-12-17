"""Create the LeadPilot CRM and durable job tables."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0001_foundation"
down_revision = None
branch_labels = None
depends_on = None


def identity():
    return sa.Column("id", UUID(), primary_key=True)


def reference(name, table, *, nullable=False):
    return sa.Column(name, UUID(), sa.ForeignKey(f"{table}.id"), nullable=nullable)


def timestamp(name, *, nullable=False, default=None):
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=nullable, server_default=default
    )


def created_at():
    return timestamp("created_at", default=sa.func.now())


def enum_check(column, name, values):
    literals = ", ".join(f"'{value}'" for value in values)
    return sa.CheckConstraint(f"{column} IN ({literals})", name=name)


def upgrade():
    channels = ("website", "instagram")
    labels = ("HOT", "WARM", "COLD")
    op.create_table(
        "leads",
        identity(),
        sa.Column("original_source", sa.String(20), nullable=False),
        sa.Column("owner_id", UUID()),
        sa.Column("state", sa.String(24), nullable=False, server_default="NEW"),
        sa.Column(
            "conversation_version", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("facts", JSONB(), nullable=False, server_default="{}"),
        sa.Column("contact_refs", JSONB(), nullable=False, server_default="{}"),
        created_at(),
        timestamp("updated_at", default=sa.func.now()),
        enum_check("original_source", "ck_leads_source", channels),
        enum_check(
            "state",
            "ck_leads_state",
            (
                "NEW",
                "QUALIFYING",
                "AWAITING_REPLY",
                "OFFERED",
                "PARKED",
                "SUPPRESSED",
                "HUMAN_REVIEW",
                "BOOKED",
                "FAILED",
            ),
        ),
        sa.CheckConstraint("conversation_version >= 0", name="ck_leads_version"),
    )
    op.create_index("ix_leads_owner_state", "leads", ["owner_id", "state"])
    op.create_table(
        "identities",
        identity(),
        reference("lead_id", "leads", nullable=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("channel_scope", sa.String(128), nullable=False),
        sa.Column("channel_identity", sa.String(256), nullable=False),
        sa.Column("verified_identity_key", sa.String(256)),
        sa.Column("verification_provenance", sa.String(128)),
        created_at(),
        enum_check("source", "ck_identities_source", channels),
        sa.UniqueConstraint(
            "source", "channel_scope", "channel_identity", name="uq_identities_channel"
        ),
    )
    op.create_index(
        "ix_identities_verified_key", "identities", ["verified_identity_key"]
    )
    op.create_index("ix_identities_lead", "identities", ["lead_id"])
    op.create_table(
        "inbound_events",
        identity(),
        reference("identity_id", "identities", nullable=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("provider_event_id", sa.String(256), nullable=False),
        sa.Column("payload_digest", sa.String(64), nullable=False),
        sa.Column("channel_identity", sa.String(256), nullable=False),
        sa.Column("restricted_payload", JSONB(), nullable=False),
        sa.Column("reply_reference", sa.String(256)),
        timestamp("received_at", default=sa.func.now()),
        enum_check("source", "ck_events_source", channels),
        sa.UniqueConstraint(
            "source", "provider_event_id", name="uq_inbound_events_source_event"
        ),
    )
    op.create_table(
        "messages",
        identity(),
        reference("lead_id", "leads"),
        reference("inbound_event_id", "inbound_events", nullable=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("conversation_version", sa.Integer(), nullable=False),
        created_at(),
        enum_check("source", "ck_messages_source", channels),
        enum_check("role", "ck_messages_role", ("customer", "assistant", "reviewer")),
        sa.UniqueConstraint("inbound_event_id", name="uq_messages_event"),
    )
    op.create_index(
        "ix_messages_conversation", "messages", ["lead_id", "conversation_version"]
    )
    op.create_table(
        "qualifications",
        identity(),
        reference("lead_id", "leads"),
        reference("event_id", "inbound_events"),
        sa.Column("conversation_version", sa.Integer(), nullable=False),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("schema_version", sa.String(64), nullable=False),
        sa.Column("context_digest", sa.String(64), nullable=False),
        sa.Column("evidence", JSONB(), nullable=False),
        created_at(),
        sa.UniqueConstraint(
            "event_id",
            "prompt_version",
            "schema_version",
            "context_digest",
            name="uq_qualifications_input",
        ),
    )
    op.create_table(
        "decisions",
        identity(),
        reference("lead_id", "leads"),
        reference("qualification_id", "qualifications", nullable=True),
        sa.Column("conversation_version", sa.Integer(), nullable=False),
        sa.Column("policy_version", sa.String(64), nullable=False),
        sa.Column("prompt_version", sa.String(64)),
        sa.Column("raw_label", sa.String(4), nullable=False),
        sa.Column("label", sa.String(4), nullable=False),
        sa.Column("score", sa.SmallInteger(), nullable=False),
        sa.Column("confidence", sa.Numeric(4, 3), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("signals", JSONB(), nullable=False),
        sa.Column("policy_result", JSONB(), nullable=False),
        sa.Column(
            "provisional", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        created_at(),
        enum_check("raw_label", "ck_decisions_raw_label", labels),
        enum_check("label", "ck_decisions_label", labels),
        sa.CheckConstraint("score BETWEEN 0 AND 100", name="ck_decisions_score"),
        sa.CheckConstraint(
            "confidence BETWEEN 0 AND 1", name="ck_decisions_confidence"
        ),
        sa.UniqueConstraint(
            "lead_id", "conversation_version", name="uq_decisions_lead_version"
        ),
    )
    op.create_table(
        "activity_history",
        identity(),
        reference("lead_id", "leads"),
        sa.Column("actor_id", UUID()),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("details", JSONB(), nullable=False, server_default="{}"),
        created_at(),
    )
    op.create_index(
        "ix_activity_lead_time", "activity_history", ["lead_id", "created_at"]
    )
    op.create_table(
        "consent",
        sa.Column("lead_id", UUID(), sa.ForeignKey("leads.id"), primary_key=True),
        reference("source_event_id", "inbound_events", nullable=True),
        sa.Column("state", sa.String(16), nullable=False, server_default="UNKNOWN"),
        timestamp("updated_at", default=sa.func.now()),
        enum_check("state", "ck_consent_state", ("UNKNOWN", "ALLOWED", "SUPPRESSED")),
    )
    op.create_table(
        "reviews",
        identity(),
        reference("lead_id", "leads"),
        reference("prior_decision_id", "decisions", nullable=True),
        sa.Column("owner_id", UUID()),
        sa.Column("state", sa.String(16), nullable=False, server_default="OPEN"),
        sa.Column("urgency", sa.String(16), nullable=False),
        sa.Column("reasons", JSONB(), nullable=False),
        sa.Column("safe_summary", sa.Text(), nullable=False),
        sa.Column("next_step", sa.Text(), nullable=False),
        created_at(),
        timestamp("updated_at", default=sa.func.now()),
        enum_check("state", "ck_reviews_state", ("OPEN", "CLAIMED", "CLOSED")),
        enum_check("urgency", "ck_reviews_urgency", ("NORMAL", "URGENT")),
    )
    op.create_index(
        "uq_reviews_active_lead",
        "reviews",
        ["lead_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('OPEN', 'CLAIMED')"),
    )
    op.create_table(
        "outbox_actions",
        identity(),
        reference("lead_id", "leads", nullable=True),
        reference("decision_id", "decisions", nullable=True),
        reference("inbound_event_id", "inbound_events", nullable=True),
        sa.Column("conversation_version", sa.Integer()),
        sa.Column("action_key", sa.String(256), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("destination_ref", sa.String(256)),
        sa.Column("template_ref", sa.String(128)),
        sa.Column("parameters", JSONB(), nullable=False, server_default="{}"),
        sa.Column("state", sa.String(16), nullable=False, server_default="PENDING"),
        timestamp("scheduled_at"),
        timestamp("lease_until", nullable=True),
        sa.Column("lease_token", UUID()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("provider_reference", sa.String(256)),
        created_at(),
        timestamp("updated_at", default=sa.func.now()),
        enum_check(
            "state",
            "ck_outbox_state",
            ("PENDING", "LEASED", "SUCCEEDED", "CANCELLED", "FAILED", "UNRESOLVED"),
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_outbox_attempts"),
        sa.CheckConstraint(
            "lead_id IS NOT NULL OR inbound_event_id IS NOT NULL",
            name="ck_outbox_subject",
        ),
        sa.UniqueConstraint("action_key", name="uq_outbox_action_key"),
    )
    op.create_index(
        "ix_outbox_due",
        "outbox_actions",
        ["scheduled_at", "id"],
        postgresql_where=sa.text("state = 'PENDING'"),
    )
    op.create_index(
        "ix_outbox_leases",
        "outbox_actions",
        ["lease_until"],
        postgresql_where=sa.text("state = 'LEASED'"),
    )
    op.create_index("ix_outbox_lead_state", "outbox_actions", ["lead_id", "state"])
    op.create_table(
        "meetings",
        identity(),
        reference("lead_id", "leads"),
        reference("offer_action_id", "outbox_actions"),
        sa.Column("slot_ref", sa.String(128), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        timestamp("starts_at"),
        sa.Column("state", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("provider_reference", sa.String(256)),
        created_at(),
        enum_check(
            "state",
            "ck_meetings_state",
            ("PENDING", "CONFIRMED", "FAILED", "UNRESOLVED"),
        ),
        sa.CheckConstraint(
            "state <> 'CONFIRMED' OR provider_reference IS NOT NULL",
            name="ck_meetings_confirmed_reference",
        ),
        sa.UniqueConstraint("offer_action_id", name="uq_meetings_offer"),
    )
    op.create_table(
        "error_queue",
        identity(),
        reference("action_id", "outbox_actions", nullable=True),
        reference("event_id", "inbound_events", nullable=True),
        sa.Column("error_code", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="OPEN"),
        created_at(),
        timestamp("resolved_at", nullable=True),
        enum_check("state", "ck_error_queue_state", ("OPEN", "RESOLVED")),
        sa.CheckConstraint(
            "action_id IS NOT NULL OR event_id IS NOT NULL", name="ck_error_subject"
        ),
    )
    op.create_index("ix_error_queue_state", "error_queue", ["state", "created_at"])
    op.create_table(
        "feedback",
        identity(),
        reference("decision_id", "decisions"),
        reference("review_id", "reviews", nullable=True),
        sa.Column("reviewer_id", UUID(), nullable=False),
        sa.Column("policy_version", sa.String(64), nullable=False),
        sa.Column("corrected_label", sa.String(4), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        created_at(),
        enum_check("corrected_label", "ck_feedback_label", labels),
    )


def downgrade():
    for table in (
        "feedback",
        "error_queue",
        "meetings",
        "outbox_actions",
        "reviews",
        "consent",
        "activity_history",
        "decisions",
        "qualifications",
        "messages",
        "inbound_events",
        "identities",
        "leads",
    ):
        op.drop_table(table)
