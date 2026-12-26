"""outbox entries + supplier contract payload

Revision ID: 0004_outbox_entries
Revises: 0003_osint_intelligence
Create Date: 2026-08-22

- ``outbox_entries``: persisted T04 dispatch envelopes (org-scoped), one row
  per (pipeline, request) so reminders survive a restart.
- ``suppliers.data``: lossless frozen-contract payload for the API layer.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "0004_outbox_entries"
down_revision = "0003_osint_intelligence"
branch_labels = None
depends_on = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "outbox_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("pipeline_id", sa.String(64), nullable=False, index=True),
        sa.Column("request_id", sa.String(64), nullable=False, index=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("data", _json_type(), nullable=False),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_outbox_pipeline_request", "outbox_entries", ["pipeline_id", "request_id"])

    op.add_column("suppliers", sa.Column("data", _json_type(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("suppliers", "data")
    op.drop_index("ix_outbox_pipeline_request", table_name="outbox_entries")
    op.drop_table("outbox_entries")
