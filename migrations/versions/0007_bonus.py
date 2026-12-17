"""Reviewed feedback and explicitly promoted scoring policies."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0007_bonus"
down_revision = "0006_effects"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("feedback", sa.Column("approved_by", UUID()))
    op.create_table(
        "feedback_regressions",
        sa.Column(
            "feedback_id", UUID(), sa.ForeignKey("feedback.id"), primary_key=True
        ),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("override", sa.String(64)),
        sa.Column("expected_label", sa.String(4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "scoring_policies",
        sa.Column("version", sa.String(64), primary_key=True),
        sa.Column("warm_min", sa.Integer(), nullable=False),
        sa.Column("hot_min", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("comparison", JSONB(), nullable=False, server_default="{}"),
        sa.Column("proposed_by", UUID()),
        sa.Column("promoted_by", UUID()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "0 < warm_min AND warm_min < hot_min AND hot_min <= 100",
            name="ck_policy_thresholds",
        ),
    )
    op.create_index(
        "uq_active_scoring_policy",
        "scoring_policies",
        ["active"],
        unique=True,
        postgresql_where=sa.text("active"),
    )
    op.execute(
        "INSERT INTO scoring_policies (version,warm_min,hot_min,active) VALUES ('v1',40,75,true)"
    )


def downgrade():
    op.drop_table("scoring_policies")
    op.drop_table("feedback_regressions")
    op.drop_column("feedback", "approved_by")
