"""Add ingress rate counters and durable quota reservations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0003_security"
down_revision = "0002_ingestion"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "intake_rate_limits",
        sa.Column("source", sa.String(20), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.CheckConstraint("requests > 0", name="ck_intake_rate_requests"),
    )
    op.create_table(
        "action_reservations",
        sa.Column("action_key", sa.String(256), primary_key=True),
        sa.Column("lead_id", UUID(), sa.ForeignKey("leads.id"), nullable=False),
        sa.Column("decision_id", UUID(), sa.ForeignKey("decisions.id"), nullable=False),
        sa.Column("qualification_id", UUID(), sa.ForeignKey("qualifications.id")),
        sa.Column(
            "identity_id", UUID(), sa.ForeignKey("identities.id"), nullable=False
        ),
        sa.Column("meeting_id", UUID(), sa.ForeignKey("meetings.id")),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("questions", sa.SmallInteger(), nullable=False),
        sa.Column("reserved_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("questions >= 0", name="ck_action_reservation_questions"),
    )
    op.create_index(
        "ix_reservations_lead_window", "action_reservations", ["lead_id", "reserved_at"]
    )
    op.create_index("ix_reservations_decision", "action_reservations", ["decision_id"])
    op.create_index(
        "ix_reservations_qualification", "action_reservations", ["qualification_id"]
    )


def downgrade():
    op.drop_table("action_reservations")
    op.drop_table("intake_rate_limits")
