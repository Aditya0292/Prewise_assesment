"""Delivery journals, offer snapshots and durable offline provider receipts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0006_effects"
down_revision = "0005_decisions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("outbox_actions", sa.Column("started_at", sa.DateTime(timezone=True)))
    op.create_table(
        "booking_offers",
        sa.Column(
            "action_id", UUID(), sa.ForeignKey("outbox_actions.id"), primary_key=True
        ),
        sa.Column("slots", JSONB(), nullable=False),
        sa.Column("zone", sa.String(64), nullable=False),
    )
    op.create_table(
        "effect_attempts",
        sa.Column(
            "action_id", UUID(), sa.ForeignKey("outbox_actions.id"), primary_key=True
        ),
        sa.Column("lease_token", UUID(), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "simulated_effects",
        sa.Column("action_key", sa.String(256), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("reference", sa.String(256), unique=True, nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True)),
        sa.Column("cancelled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("message", sa.Text()),
    )
    op.create_index(
        "uq_simulated_slot",
        "simulated_effects",
        ["starts_at"],
        unique=True,
        postgresql_where=sa.text("kind = 'BOOK' AND NOT cancelled"),
    )
    op.add_column("meetings", sa.Column("join_url", sa.String(512)))
    op.create_table(
        "calendar_slot_claims",
        sa.Column("starts_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column(
            "meeting_id",
            UUID(),
            sa.ForeignKey("meetings.id"),
            nullable=False,
            unique=True,
        ),
    )
    op.drop_constraint("ck_meetings_state", "meetings", type_="check")
    op.create_check_constraint(
        "ck_meetings_state",
        "meetings",
        "state IN ('PENDING','CONFIRMED','FAILED','UNRESOLVED','CANCELLED')",
    )


def downgrade():
    op.drop_table("calendar_slot_claims")
    op.drop_constraint("ck_meetings_state", "meetings", type_="check")
    op.execute("UPDATE meetings SET state = 'FAILED' WHERE state = 'CANCELLED'")
    op.create_check_constraint(
        "ck_meetings_state",
        "meetings",
        "state IN ('PENDING','CONFIRMED','FAILED','UNRESOLVED')",
    )
    op.drop_column("meetings", "join_url")
    op.drop_table("simulated_effects")
    op.drop_table("effect_attempts")
    op.drop_table("booking_offers")
    op.drop_column("outbox_actions", "started_at")
