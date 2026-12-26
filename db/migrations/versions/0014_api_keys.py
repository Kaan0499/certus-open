"""0014: per-tenant API keys (M1) - server-to-server integration.

``api_keys`` - org-scoped machine credentials for the REST surface:

- The visible key (``certus_<orgshort>_<32hex>``) is returned exactly once;
  only the sha256 hex of the full key rests (``key_hash``), same discipline
  as team_invites' one-time token hash (0013).
- ``key_prefix`` keeps the first 12 chars for display; ``scope`` gates the
  machine principal's role (read -> estimator, read_write -> reviewer).
- ``revoked_at`` / ``expires_at`` / ``last_used_at`` drive the lifecycle.
- RLS mirrors the team_invites pattern from 0013: only the owning org sees
  its keys.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014_api_keys"
down_revision = "0013_team_invites"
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
        "api_keys",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("key_prefix", sa.String(20), nullable=False),
        # sha256 hex of the full visible key; the raw key never rests.
        sa.Column("key_hash", sa.String(64), nullable=False, index=True),
        sa.Column("scope", sa.String(20), nullable=False, server_default="read"),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )

    if on_postgres:
        op.execute("ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;")
        op.execute(
            "CREATE POLICY api_keys_org_isolation ON api_keys "
            f"FOR SELECT USING (org_id = {_guc_uuid()});"
        )
        op.execute(
            "CREATE POLICY api_keys_org_write ON api_keys "
            f"USING (org_id = {_guc_uuid()}) "
            f"WITH CHECK (org_id = {_guc_uuid()});"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS api_keys_org_write ON api_keys;")
        op.execute("DROP POLICY IF EXISTS api_keys_org_isolation ON api_keys;")
        op.execute("ALTER TABLE api_keys DISABLE ROW LEVEL SECURITY;")
    op.drop_table("api_keys")
