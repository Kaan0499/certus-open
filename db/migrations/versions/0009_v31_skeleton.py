"""v3.1 skeleton tables (ARCHITECTURE_v3.1 binding addendum, WS-1/2/4)

Additive tables only (P1 — core trunk unchanged):

- ``regulations`` / ``regulation_classes`` — D2 domain-knowledge curated
  reference data (global; no org_id, no RLS — write path is curation).
- ``facilities`` — D2/D10 tenant facility register (org-scoped, RLS).
- ``vault_records`` / ``vault_feedback`` — D3/D4 priced-position vault +
  feedback write-back (org-scoped, RLS). The ``embedding`` column is created
  as pgvector ``vector(384)`` when the server has the ``vector`` extension,
  else as JSONB (portable fallback; same Python contract — see
  ``db.base.EmbeddingType``). This is the SINGLE persistence layer (P3) —
  no second registry, no Supabase.
- ``pricing_events`` — D11 data-strategy events (org-scoped, RLS).

Revision IDs use the descriptive convention of this tree.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009_v31_skeleton"
down_revision = "0008_org_branding"
branch_labels = None
depends_on = None


def _embedding_type() -> sa.types.TypeEngine:
    """JSONB on PostgreSQL, JSON elsewhere.

    The ORM binds embeddings as JSON (``db.base.EmbeddingType``) and similarity
    is computed in Python, so a native ``vector`` column would reject inserts.
    """
    if op.get_bind().dialect.name != "postgresql":
        return sa.JSON()
    return postgresql.JSONB()


def _org_guc(col: str = "org_id") -> str:
    """Tolerant GUC predicate (same pattern as migration 0001)."""
    return (
        f"{col} = (CASE WHEN current_setting('app.tenant_id', true) "
        "~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        "[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' "
        "THEN current_setting('app.tenant_id', true)::uuid "
        "ELSE NULL END)"
    )


def _rls(table: str, col: str = "org_id") -> list[str]:
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        (
            f"CREATE POLICY org_isolation ON {table} "
            f"USING ({_org_guc(col)}) "
            f"WITH CHECK ({_org_guc(col)})"
        ),
    ]


def upgrade() -> None:
    embedding_type = _embedding_type()

    # -- D2: curated domain knowledge (global reference) ---------------------
    op.create_table(
        "regulations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("system", sa.String(64), nullable=False, index=True),
        sa.Column("ref", sa.String(128), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "regulation_classes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("system", sa.String(64), nullable=False, index=True),
        sa.Column("code", sa.String(64), nullable=False, index=True),
        sa.Column("label", sa.String(255), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("obsolete_from", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    # -- D2/D10: tenant facilities -------------------------------------------
    op.create_table(
        "facilities",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("type", sa.String(64), nullable=False, index=True),
        sa.Column(
            "classes",
            sa.JSON().with_variant(postgresql.ARRAY(sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("lat", sa.Float(), nullable=True),
        sa.Column("lon", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    # -- D3/D4: vault + feedback ---------------------------------------------
    op.create_table(
        "vault_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("position_text", sa.Text(), nullable=False),
        sa.Column("gaeb_code", sa.String(64), nullable=True, index=True),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("price_raw", sa.Numeric(14, 4), nullable=False),
        sa.Column("price_valorized", sa.Numeric(14, 4), nullable=True),
        sa.Column("date", sa.Date(), nullable=False, index=True),
        sa.Column("supplier", sa.String(255), nullable=True),
        sa.Column("project", sa.String(255), nullable=True),
        sa.Column(
            "provenance", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False
        ),
        sa.Column(
            "quality",
            sa.JSON().with_variant(postgresql.ARRAY(sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("embedding", embedding_type, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "vault_feedback",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "vault_record_id",
            sa.Uuid(),
            sa.ForeignKey("vault_records.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("price_before", sa.Numeric(14, 4), nullable=False),
        sa.Column("price_after", sa.Numeric(14, 4), nullable=False),
        sa.Column("provenance", sa.String(64), nullable=False, server_default="user-confirmed"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    # -- D11: data-strategy events -------------------------------------------
    op.create_table(
        "pricing_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("event_type", sa.String(16), nullable=False, index=True),
        sa.Column("position_text", sa.Text(), nullable=True),
        sa.Column("gaeb_code", sa.String(64), nullable=True, index=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("original_confidence", sa.Float(), nullable=True),
        sa.Column(
            "original_event_id",
            sa.Uuid(),
            sa.ForeignKey("pricing_events.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "suggestion", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True
        ),
        sa.Column(
            "vetoes",
            sa.JSON().with_variant(postgresql.ARRAY(sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "payload", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    # -- RLS (PostgreSQL only; SQLite dev/tests rely on the repository layer) -
    if op.get_bind().dialect.name == "postgresql":
        for table in ("facilities", "vault_records", "vault_feedback", "pricing_events"):
            for stmt in _rls(table):
                op.execute(stmt)


def downgrade() -> None:
    op.drop_table("pricing_events")
    op.drop_table("vault_feedback")
    op.drop_table("vault_records")
    op.drop_table("facilities")
    op.drop_table("regulation_classes")
    op.drop_table("regulations")
