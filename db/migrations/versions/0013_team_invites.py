"""0013: team management (Phase B2) - team_invites + users.is_active.

Multi-seat teams with roles:

- ``team_invites`` - org-scoped invites (email + UserRole + one-time token
  HASH + pending/accepted/revoked lifecycle + expiry). RLS mirrors the
  saved_searches pattern from 0011: only the owning org sees its invites.
- ``users.is_active`` - team deactivation (NOT deletion): a deactivated
  member cannot sign in and their issued sessions are revoked
  (auth_version bump at the API layer).

The user row itself IS the membership (users.org_id + users.role, one org
per user) - no separate memberships table; invites materialize into users
on accept.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_team_invites"
down_revision = "0012_email_outbox"
branch_labels = None
depends_on = None


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, length=64)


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

    op.add_column(
        "users",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )

    op.create_table(
        "team_invites",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("email", sa.String(254), nullable=False, index=True),
        sa.Column("role", _enum("user_role", "admin", "reviewer", "estimator"), nullable=False),
        # sha256 hex of the one-time accept token; the raw token never rests.
        sa.Column("token_hash", sa.String(64), nullable=False, index=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column(
            "invited_by",
            sa.String(64),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )

    if on_postgres:
        op.execute("ALTER TABLE team_invites ENABLE ROW LEVEL SECURITY;")
        op.execute(
            "CREATE POLICY team_invites_org_isolation ON team_invites "
            f"FOR SELECT USING (org_id = {_guc_uuid()});"
        )
        op.execute(
            "CREATE POLICY team_invites_org_write ON team_invites "
            f"USING (org_id = {_guc_uuid()}) "
            f"WITH CHECK (org_id = {_guc_uuid()});"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS team_invites_org_write ON team_invites;")
        op.execute("DROP POLICY IF EXISTS team_invites_org_isolation ON team_invites;")
        op.execute("ALTER TABLE team_invites DISABLE ROW LEVEL SECURITY;")
    op.drop_table("team_invites")
    op.drop_column("users", "is_active")
