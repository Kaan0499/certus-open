"""0015: outbound webhooks (M2) - push event delivery per tenant.

``webhooks`` - org-scoped callback endpoints for pipeline lifecycle events:

- Certus signs each delivery with HMAC-SHA256 over the exact body using the
  stored ``secret`` - plaintext BY DESIGN (we sign WITH it); it is returned
  exactly once at creation, never by list/update endpoints.
- ``events`` is a JSON list of subscribed event types (core/webhooks.py
  EVENT_TYPES); an EMPTY list subscribes to ALL events.
- ``last_delivered_at``/``last_status``/``last_error``/``delivery_count``
  keep best-effort delivery bookkeeping (delivery_count counts attempts).
- RLS mirrors the api_keys pattern from 0014: only the owning org sees its
  webhooks.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0015_webhooks"
down_revision = "0014_api_keys"
branch_labels = None
depends_on = None


def _uuid() -> sa.Uuid:
    return sa.Uuid()


def _guc_uuid() -> str:
    return (
        "(CASE WHEN current_setting('app.tenant_id', true) "
        "~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        "[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' "
        "THEN current_setting('app.tenant_id', true)::uuid "
        "ELSE NULL END)"
    )


def upgrade() -> None:
    bind = op.get_bind()
    on_postgres = bind.dialect.name == "postgresql"

    op.create_table(
        "webhooks",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("url", sa.String(512), nullable=False, index=True),
        # HMAC-SHA256 signing secret; plaintext by design (we sign WITH it).
        sa.Column("secret", sa.String(128), nullable=False),
        # subscribed event types; empty list = all events.
        sa.Column("events", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(20), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("delivery_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )

    if on_postgres:
        op.execute("ALTER TABLE webhooks ENABLE ROW LEVEL SECURITY;")
        op.execute(
            "CREATE POLICY webhooks_org_isolation ON webhooks "
            f"FOR SELECT USING (org_id = {_guc_uuid()});"
        )
        op.execute(
            "CREATE POLICY webhooks_org_write ON webhooks "
            f"USING (org_id = {_guc_uuid()}) "
            f"WITH CHECK (org_id = {_guc_uuid()});"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS webhooks_org_write ON webhooks;")
        op.execute("DROP POLICY IF EXISTS webhooks_org_isolation ON webhooks;")
        op.execute("ALTER TABLE webhooks DISABLE ROW LEVEL SECURITY;")
    op.drop_table("webhooks")
