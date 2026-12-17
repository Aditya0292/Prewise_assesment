"""Add verified identity links and intake constraints."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0002_ingestion"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "leads",
        sa.Column(
            "identity_hold", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.create_table(
        "verified_identity_links",
        sa.Column("verification_key", sa.String(256), primary_key=True),
        sa.Column("lead_id", UUID(), sa.ForeignKey("leads.id"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_verified_identity_links_lead", "verified_identity_links", ["lead_id"]
    )
    op.create_index(
        "uq_outbox_ingest_event",
        "outbox_actions",
        ["inbound_event_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'PROCESS_INBOUND'"),
    )
    op.create_index(
        "uq_error_event_payload_conflict",
        "error_queue",
        ["event_id"],
        unique=True,
        postgresql_where=sa.text("error_code = 'EVENT_PAYLOAD_CONFLICT'"),
    )


def downgrade():
    op.drop_index("uq_error_event_payload_conflict", table_name="error_queue")
    op.drop_index("uq_outbox_ingest_event", table_name="outbox_actions")
    op.drop_table("verified_identity_links")
    op.drop_column("leads", "identity_hold")
