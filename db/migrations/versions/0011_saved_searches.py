"""0011: saved_searches table for tender discovery.

Adversarial-review fixes:

- ``saved_searches`` - org-scoped saved searches with RLS mirroring
  the tender_notices pattern from 0002. Only the owning org sees its
  own searches; public rows are not a concept here (every search belongs
  to an org). The ``created_by`` column is nullable (service accounts).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011_saved_searches"
down_revision = "0010_vault_feedback_unique"
branch_labels = None
depends_on = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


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
        "saved_searches",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("filters", _json_type(), nullable=False, server_default="{}"),
        sa.Column(
            "created_by",
            sa.String(64),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("org_id", "name", name="uq_saved_searches_org_name"),
    )

    if on_postgres:
        op.execute("ALTER TABLE saved_searches ENABLE ROW LEVEL SECURITY;")
        op.execute(
            "CREATE POLICY saved_searches_org_isolation ON saved_searches "
            f"FOR SELECT USING (org_id = {_guc_uuid()});"
        )
        op.execute(
            "CREATE POLICY saved_searches_org_write ON saved_searches "
            f"USING (org_id = {_guc_uuid()}) "
            f"WITH CHECK (org_id = {_guc_uuid()});"
        )


def downgrade() -> None:
    op.drop_table("saved_searches")
