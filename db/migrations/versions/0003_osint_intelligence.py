"""OSINT intelligence layer: entities, award_records, contractor_profiles,
market_intelligence, entity_aliases

Revision ID: 0003_osint_intelligence
Revises: 0002_tender_notices
Create Date: 2026-08-09

Adds the five OSINT tables that power competitive/market intelligence:

- ``entities``             resolved company identities (core of resolution)
- ``entity_aliases``       raw observed names -> entity linkage
- ``award_records``        who won what, at what value, when, where
- ``contractor_profiles``  computed per-contractor intelligence rolls-up
- ``market_intelligence``  aggregated market snapshots (region x period x cpv)

All five are GLOBAL tables like ``tender_notices`` (public procurement
intelligence is not tenant data). RLS policies on Postgres mirror the notice
policy: public read + org-isolation for any org-claimed rows.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "0003_osint_intelligence"
down_revision = "0002_tender_notices"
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


def _global_table_policies(table: str) -> None:
    """Enable RLS + public-read/org-isolation policies (mirrors 0002)."""
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
    op.execute(
        f"CREATE POLICY {table}_public_read ON {table} "
        f"FOR SELECT USING (org_id IS NULL OR {_guc_uuid()} IS NULL "
        f"OR org_id = {_guc_uuid()});"
    )
    op.execute(
        f"CREATE POLICY {table}_org_isolation ON {table} "
        f"USING (org_id IS NULL OR org_id = {_guc_uuid()}) "
        f"WITH CHECK (org_id IS NULL OR org_id = {_guc_uuid()});"
    )


def upgrade() -> None:
    bind = op.get_bind()
    on_postgres = bind.dialect.name == "postgresql"

    # --- entities ----------------------------------------------------------
    op.create_table(
        "entities",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("canonical_name", sa.String(500), nullable=False),
        sa.Column("name_variants", _str_array_type(), nullable=False),
        sa.Column(
            "entity_type",
            _enum("entity_type", "contractor", "supplier", "authority", "consortium", "unknown"),
            nullable=False,
            server_default="unknown",
        ),
        sa.Column("country", sa.String(2), nullable=False, server_default="AT"),
        sa.Column("registry_id", sa.String(100), nullable=True),
        sa.Column("website", sa.String(500), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metadata", _json_type(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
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
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_entities_canonical_name", "entities", ["canonical_name"])
    op.create_index("ix_entities_entity_type", "entities", ["entity_type"])
    op.create_index("ix_entities_registry_id", "entities", ["registry_id"])

    # --- entity_aliases ----------------------------------------------------
    op.create_table(
        "entity_aliases",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("raw_name", sa.String(500), nullable=False),
        sa.Column(
            "entity_id", _uuid(), sa.ForeignKey("entities.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("source_record_id", sa.String(200), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "resolution_method",
            _enum("resolution_method", "exact", "fuzzy", "manual", "unresolved"),
            nullable=False,
            server_default="unresolved",
        ),
        sa.Column("confidence", sa.Float(), nullable=True),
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
    )
    op.create_index("ix_entity_aliases_raw_name", "entity_aliases", ["raw_name"])
    op.create_index("ix_entity_aliases_entity_id", "entity_aliases", ["entity_id"])

    # --- award_records -----------------------------------------------------
    op.create_table(
        "award_records",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "notice_id",
            sa.String(200),
            sa.ForeignKey("tender_notices.notice_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("tender_title", sa.String(500), nullable=False),
        sa.Column("cpv_codes", _str_array_type(), nullable=False),
        sa.Column(
            "contracting_authority_entity_id",
            _uuid(),
            sa.ForeignKey("entities.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "winner_entity_id",
            _uuid(),
            sa.ForeignKey("entities.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("award_value", sa.Numeric(18, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=False, server_default="EUR"),
        sa.Column("award_date", sa.Date(), nullable=False),
        sa.Column("region", sa.String(16), nullable=True),
        sa.Column("procedure_type", sa.String(64), nullable=True),
        sa.Column("source", _enum("award_source", "TED", "USP", "eForms", "news"), nullable=False),
        sa.Column("source_url", sa.String(2000), nullable=False),
        sa.Column("raw_data", _json_type(), nullable=True),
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
        sa.UniqueConstraint(
            "notice_id", "winner_entity_id", "award_date", name="uq_award_records_dedup"
        ),
    )
    op.create_index("ix_award_records_winner_entity_id", "award_records", ["winner_entity_id"])
    op.create_index("ix_award_records_award_date", "award_records", ["award_date"])
    op.create_index("ix_award_records_region", "award_records", ["region"])
    op.create_index("ix_award_records_notice_id", "award_records", ["notice_id"])
    op.create_index(
        "ix_award_records_contracting_authority_entity_id",
        "award_records",
        ["contracting_authority_entity_id"],
    )
    if on_postgres:
        # GIN index for the cpv_codes text[] containment lookups.
        op.execute(
            "CREATE INDEX ix_award_records_cpv_codes ON award_records USING gin (cpv_codes);"
        )
    else:
        op.create_index("ix_award_records_cpv_codes", "award_records", ["cpv_codes"])

    # --- contractor_profiles ----------------------------------------------
    op.create_table(
        "contractor_profiles",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "entity_id",
            _uuid(),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("total_awards", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_award_value", sa.Numeric(18, 2), nullable=True),
        sa.Column("active_regions", _str_array_type(), nullable=False),
        sa.Column("active_cpv_codes", _str_array_type(), nullable=False),
        sa.Column("avg_contract_value", sa.Numeric(18, 2), nullable=True),
        sa.Column("median_contract_value", sa.Numeric(18, 2), nullable=True),
        sa.Column("win_rate_estimate", sa.Float(), nullable=True),
        sa.Column("first_award_date", sa.Date(), nullable=True),
        sa.Column("last_award_date", sa.Date(), nullable=True),
        sa.Column("awards_last_12m", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("value_last_12m", sa.Numeric(18, 2), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("profile_data", _json_type(), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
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
    )
    op.create_index(
        "ix_contractor_profiles_entity_id", "contractor_profiles", ["entity_id"], unique=True
    )
    op.create_index("ix_contractor_profiles_is_active", "contractor_profiles", ["is_active"])
    op.create_index(
        "ix_contractor_profiles_last_award_date", "contractor_profiles", ["last_award_date"]
    )

    # --- market_intelligence ----------------------------------------------
    op.create_table(
        "market_intelligence",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("region", sa.String(16), nullable=True),
        sa.Column("cpv_code_prefix", sa.String(16), nullable=True),
        sa.Column("total_notices", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_awards", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_award_value", sa.Numeric(18, 2), nullable=True),
        sa.Column("avg_award_value", sa.Numeric(18, 2), nullable=True),
        sa.Column("unique_contractors", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unique_authorities", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("top_contractors", _json_type(), nullable=True),
        sa.Column("top_authorities", _json_type(), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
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
    )
    op.create_index("ix_market_intelligence_period_start", "market_intelligence", ["period_start"])
    op.create_index("ix_market_intelligence_period_end", "market_intelligence", ["period_end"])
    op.create_index("ix_market_intelligence_region", "market_intelligence", ["region"])
    op.create_index(
        "ix_market_intelligence_cpv_code_prefix", "market_intelligence", ["cpv_code_prefix"]
    )

    if on_postgres:
        for table in (
            "entities",
            "entity_aliases",
            "award_records",
            "contractor_profiles",
            "market_intelligence",
        ):
            _global_table_policies(table)


def downgrade() -> None:
    op.drop_table("market_intelligence")
    op.drop_table("contractor_profiles")
    op.drop_table("award_records")
    op.drop_table("entity_aliases")
    op.drop_table("entities")
