"""0017: pricing-reference globals (Wave 1).

Three GLOBAL reference tables (no org_id, no RLS — market-wide reference
data curated centrally; Supabase RLS must allow authenticated reads):

- ``pricing_atlas`` — market price ranges per position.
- ``stlb_texts`` — canonical position texts + match keywords.
- ``kalkulation_rules`` — bottom-up cost build / surcharge rules.

And extends ``vault_records`` with the reference links + priced-range
snapshot (5 nullable columns): ``atlas_id`` (FK pricing_atlas.id),
``stlb_code``, ``price_range_low``/``price_range_high``,
``component_breakdown``.

Purely additive (P1 - core trunk unchanged).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0017_pricing_reference"
down_revision = "0016_market_switch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # -- pricing_atlas: market price ranges (global reference) ---------------
    op.create_table(
        "pricing_atlas",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("atlas_code", sa.String(30), nullable=False, index=True),
        sa.Column("position_text", sa.Text(), nullable=False),
        sa.Column("unit", sa.String(10), nullable=False, index=True),
        sa.Column("trade", sa.String(30), nullable=True, index=True),
        sa.Column("region", sa.String(10), nullable=False, server_default="DE", index=True),
        sa.Column("time_h", sa.Numeric(8, 3), nullable=True),
        sa.Column("price_low", sa.Numeric(14, 2), nullable=True),
        sa.Column("price_mid", sa.Numeric(14, 2), nullable=True),
        sa.Column("price_high", sa.Numeric(14, 2), nullable=True),
        sa.Column("labor_component", sa.Numeric(14, 2), nullable=True),
        sa.Column("material_component", sa.Numeric(14, 2), nullable=True),
        sa.Column("equipment_component", sa.Numeric(14, 2), nullable=True),
        sa.Column("source", sa.String(50), nullable=False),
        sa.Column("price_date", sa.Date(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("confidence", sa.String(10), nullable=False, server_default="MEDIUM"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    # -- stlb_texts: canonical position texts (global reference) -------------
    op.create_table(
        "stlb_texts",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("stlb_code", sa.String(20), nullable=False, index=True),
        sa.Column("trade_area", sa.String(20), nullable=True, index=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("unit", sa.String(10), nullable=True),
        sa.Column(
            "keywords", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True
        ),
        sa.Column(
            "attributes", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True
        ),
        sa.Column("source", sa.String(50), nullable=True, server_default="EXAMPLE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("stlb_code", "source", name="uq_stlb_texts_code_source"),
    )

    # -- kalkulation_rules: cost build rules (global reference) --------------
    op.create_table(
        "kalkulation_rules",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("rule_type", sa.String(30), nullable=False),
        sa.Column("component", sa.String(60), nullable=False),
        sa.Column("base", sa.String(30), nullable=True),
        sa.Column("rate", sa.Numeric(12, 4), nullable=True),
        sa.Column("percentage", sa.Numeric(6, 3), nullable=True),
        sa.Column("unit", sa.String(10), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("trade", sa.String(30), nullable=True),
        sa.Column("source", sa.String(50), nullable=True, server_default="EXAMPLE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    # -- vault_records: pricing-reference links ------------------------------
    # pricing_atlas must exist before the atlas_id FK column is added.
    op.add_column(
        "vault_records",
        sa.Column("atlas_id", sa.Uuid(), sa.ForeignKey("pricing_atlas.id"), nullable=True),
    )
    op.add_column("vault_records", sa.Column("stlb_code", sa.String(20), nullable=True))
    op.add_column("vault_records", sa.Column("price_range_low", sa.Numeric(14, 2), nullable=True))
    op.add_column("vault_records", sa.Column("price_range_high", sa.Numeric(14, 2), nullable=True))
    op.add_column(
        "vault_records",
        sa.Column(
            "component_breakdown",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    # FK-safe order: the vault_records.atlas_id FK goes first, then the tables
    # in reverse creation order.
    op.drop_column("vault_records", "component_breakdown")
    op.drop_column("vault_records", "price_range_high")
    op.drop_column("vault_records", "price_range_low")
    op.drop_column("vault_records", "stlb_code")
    op.drop_column("vault_records", "atlas_id")
    op.drop_table("kalkulation_rules")
    op.drop_table("stlb_texts")
    op.drop_table("pricing_atlas")
