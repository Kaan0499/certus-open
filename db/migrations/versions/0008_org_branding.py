"""org_branding table (WS-6 white-label per-tenant token overrides)."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_org_branding"
down_revision = "0007_oauth_connections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "org_branding",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("theme_name", sa.String(60), nullable=False, server_default="certus"),
        sa.Column(
            "tokens", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("org_id", name="uq_org_branding_org"),
    )


def downgrade() -> None:
    op.drop_table("org_branding")
