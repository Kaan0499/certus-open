"""0012: email transport columns on outbox_entries.

Adds nullable columns to ``outbox_entries`` so the email transport can
persist enqueued messages, delivery state, and retry info alongside the
existing T04 pipeline dispatch envelope:

- ``email_to``, ``email_subject``, ``email_body_text``, ``email_body_html``
  - the rendered message payload
- ``email_headers`` - JSONB dict of custom headers
- ``dedup_key`` - unique-ish guard against duplicate sends
- ``error_text`` - failure reason for debugging
- ``attempts`` - retry counter

All columns are nullable so existing rows and the non-email T04 path
are unaffected.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012_email_outbox"
down_revision = "0011_saved_searches"
branch_labels = None
depends_on = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column(
        "outbox_entries", sa.Column("email_to", sa.String(254), nullable=True, index=True)
    )
    op.add_column("outbox_entries", sa.Column("email_subject", sa.String(512), nullable=True))
    op.add_column("outbox_entries", sa.Column("email_body_text", sa.Text(), nullable=True))
    op.add_column("outbox_entries", sa.Column("email_body_html", sa.Text(), nullable=True))
    op.add_column("outbox_entries", sa.Column("email_headers", _json_type(), nullable=True))
    op.add_column(
        "outbox_entries", sa.Column("dedup_key", sa.String(255), nullable=True, index=True)
    )
    op.add_column("outbox_entries", sa.Column("error_text", sa.Text(), nullable=True))
    op.add_column(
        "outbox_entries", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0")
    )


def downgrade() -> None:
    for col in (
        "attempts",
        "error_text",
        "dedup_key",
        "email_headers",
        "email_body_html",
        "email_body_text",
        "email_subject",
        "email_to",
    ):
        op.drop_column("outbox_entries", col)
