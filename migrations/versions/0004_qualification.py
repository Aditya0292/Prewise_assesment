"""Persist versioned qualification attempts and their safe outcomes."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0004_qualification"
down_revision = "0003_security"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "qualification_runs",
        sa.Column("id", UUID(), primary_key=True),
        sa.Column(
            "event_id", UUID(), sa.ForeignKey("inbound_events.id"), nullable=False
        ),
        sa.Column("lead_id", UUID(), sa.ForeignKey("leads.id"), nullable=False),
        sa.Column("qualification_id", UUID(), sa.ForeignKey("qualifications.id")),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("schema_version", sa.String(64), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("context_digest", sa.String(64), nullable=False),
        sa.Column(
            "attempt_count", sa.SmallInteger(), nullable=False, server_default="0"
        ),
        sa.Column("trace", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "event_id", "prompt_version", "mode", name="uq_qualification_run"
        ),
        sa.CheckConstraint(
            "attempt_count BETWEEN 0 AND 3", name="ck_qualification_attempt_budget"
        ),
        sa.CheckConstraint(
            "state IN ('RUNNING', 'VALIDATED', 'FALLBACK')",
            name="ck_qualification_run_state",
        ),
        sa.CheckConstraint(
            "(state = 'VALIDATED') = (qualification_id IS NOT NULL)",
            name="ck_qualification_run_result",
        ),
    )
    op.create_index(
        "ix_qualification_runs_lead", "qualification_runs", ["lead_id", "created_at"]
    )


def downgrade():
    op.drop_table("qualification_runs")
