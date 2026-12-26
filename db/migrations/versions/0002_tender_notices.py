"""tender_notices: global public tender notice metadata + RLS

Revision ID: 0002_tender_notices
Revises: 0001_initial_schema
Create Date: 2026-08-08

Adds the Phase-4 global table. Unlike tenant tables it is PUBLIC-GLOBAL:
``org_id`` is NULLABLE (set only when an org claims/saves a notice). RLS
therefore allows any authenticated user to read NULL-org rows and restricts
org-claimed rows to their org.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "0002_tender_notices"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _str_array_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.ARRAY(sa.Text()), "postgresql")


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, length=64)


def _uuid() -> sa.Uuid:
    return sa.Uuid()


def _guc_uuid() -> str:
    """Tolerant app.tenant_id read (unset/junk => NULL), matching 0001."""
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
        "tender_notices",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("notice_id", sa.String(200), nullable=False),
        sa.Column("source", _enum("notice_source", "TED", "USP", "eForms"), nullable=False),
        sa.Column("source_url", sa.String(2000), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("cpv_codes", _str_array_type(), nullable=True),
        sa.Column("country", sa.String(2), nullable=False, server_default="AT"),
        sa.Column("contracting_authority", _json_type(), nullable=True),
        sa.Column("estimated_value", sa.Numeric(18, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("publication_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "threshold_type",
            _enum("threshold_type", "EU", "national", "below_threshold"),
            nullable=True,
        ),
        sa.Column(
            "procedure_type",
            _enum("procedure_type", "open", "restricted", "negotiated", "competitive_dialogue"),
            nullable=True,
        ),
        sa.Column("award_result", _json_type(), nullable=True),
        sa.Column("raw_xml", _json_type(), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("notice_id", name="uq_tender_notices_notice_id"),
    )

    if on_postgres:
        # Global table: NULL-org rows are public reads; org-claimed rows are
        # tenant data. Writes follow the same rule (public rows writable by
        # the ingestion service role, claimed rows only by their org).
        op.execute("ALTER TABLE tender_notices ENABLE ROW LEVEL SECURITY;")
        op.execute(
            "CREATE POLICY notice_public_read ON tender_notices "
            f"FOR SELECT USING (org_id IS NULL OR {_guc_uuid()} IS NULL "
            f"OR org_id = {_guc_uuid()});"
        )
        op.execute(
            "CREATE POLICY org_isolation ON tender_notices "
            f"USING (org_id IS NULL OR org_id = {_guc_uuid()}) "
            f"WITH CHECK (org_id IS NULL OR org_id = {_guc_uuid()});"
        )


def downgrade() -> None:
    op.drop_table("tender_notices")
