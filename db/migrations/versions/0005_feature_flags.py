"""feature_flags table (global + per-org rollout rows)."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_feature_flags"
down_revision = "0004_outbox_entries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feature_flags",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, index=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", "org_id", name="uq_feature_flags_name_org"),
    )


def downgrade() -> None:
    op.drop_table("feature_flags")
