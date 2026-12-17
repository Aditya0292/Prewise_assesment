"""Persist workflow progress, decisions and clarification deadlines."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0005_decisions"
down_revision = "0004_qualification"
branch_labels = None
depends_on = None

LEGACY = (
    "'NEW', 'QUALIFYING', 'AWAITING_REPLY', 'OFFERED', 'PARKED', "
    "'SUPPRESSED', 'HUMAN_REVIEW', 'BOOKED', 'FAILED'"
)
STATES = (
    "'NEW', 'QUALIFYING', 'AWAITING_REPLY', 'SCORED', 'BOOKING', "
    "'BOOKED', 'FOLLOW_UP_SENT', 'PARKED', 'HUMAN_REVIEW', 'CLOSED'"
)


def upgrade():
    op.drop_constraint("ck_leads_state", "leads", type_="check")
    op.execute("""
        INSERT INTO consent (lead_id, state, updated_at)
        SELECT id, 'SUPPRESSED', updated_at FROM leads WHERE state = 'SUPPRESSED'
        ON CONFLICT (lead_id) DO UPDATE SET state = 'SUPPRESSED'
        WHERE consent.state <> 'SUPPRESSED'
    """)
    op.execute("""
        UPDATE leads SET state = CASE
            WHEN state = 'OFFERED' THEN 'BOOKING'
            WHEN state = 'FAILED' OR owner_id IS NOT NULL OR EXISTS (
                SELECT FROM reviews WHERE lead_id = leads.id AND state IN ('OPEN', 'CLAIMED')
            ) THEN 'HUMAN_REVIEW'
            ELSE 'PARKED'
        END
        WHERE state IN ('OFFERED', 'FAILED', 'SUPPRESSED')
    """)
    op.create_check_constraint("ck_leads_state", "leads", f"state IN ({STATES})")
    op.add_column(
        "leads",
        sa.Column("facts_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "ck_leads_facts_version",
        "leads",
        "facts_version BETWEEN 0 AND conversation_version",
    )
    op.add_column(
        "qualification_runs", sa.Column("routed_at", sa.DateTime(timezone=True))
    )
    op.add_column(
        "qualification_runs",
        sa.Column("decision_id", UUID(), sa.ForeignKey("decisions.id")),
    )
    op.create_index(
        "ix_qualification_runs_unrouted",
        "qualification_runs",
        ["completed_at", "id"],
        postgresql_where=sa.text("routed_at IS NULL AND state <> 'RUNNING'"),
    )
    op.create_table(
        "clarification_timers",
        sa.Column("id", UUID(), primary_key=True),
        sa.Column("lead_id", UUID(), sa.ForeignKey("leads.id"), nullable=False),
        sa.Column(
            "decision_id",
            UUID(),
            sa.ForeignKey("decisions.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("conversation_version", sa.Integer(), nullable=False),
        sa.Column("question_fields", JSONB(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="WAITING"),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "state IN ('WAITING', 'CANCELLED', 'EXPIRED')",
            name="ck_clarification_state",
        ),
        sa.CheckConstraint(
            "(state = 'WAITING') = (resolved_at IS NULL)",
            name="ck_clarification_resolution",
        ),
    )
    op.create_index(
        "uq_clarification_waiting_lead",
        "clarification_timers",
        ["lead_id"],
        unique=True,
        postgresql_where=sa.text("state = 'WAITING'"),
    )
    op.create_index(
        "ix_clarification_due",
        "clarification_timers",
        ["due_at", "id"],
        postgresql_where=sa.text("state = 'WAITING'"),
    )


def downgrade():
    op.drop_table("clarification_timers")
    op.drop_index("ix_qualification_runs_unrouted", table_name="qualification_runs")
    op.drop_column("qualification_runs", "decision_id")
    op.drop_column("qualification_runs", "routed_at")
    op.drop_constraint("ck_leads_facts_version", "leads", type_="check")
    op.drop_column("leads", "facts_version")
    op.drop_constraint("ck_leads_state", "leads", type_="check")
    op.execute("""
        UPDATE leads SET state = CASE
            WHEN EXISTS (SELECT FROM consent WHERE lead_id = leads.id AND state = 'SUPPRESSED')
                THEN 'SUPPRESSED'
            WHEN state = 'BOOKING' THEN 'OFFERED'
            ELSE 'PARKED'
        END
        WHERE state IN ('SCORED', 'BOOKING', 'FOLLOW_UP_SENT', 'CLOSED')
           OR EXISTS (SELECT FROM consent WHERE lead_id = leads.id AND state = 'SUPPRESSED')
    """)
    op.create_check_constraint("ck_leads_state", "leads", f"state IN ({LEGACY})")
