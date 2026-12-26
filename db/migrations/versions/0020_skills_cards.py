"""0020: Skills-Karten — org-level consent + anonymized per-trade price cards.

Two additive tables (P1 — core trunk unchanged):

- ``org_consents`` — the org-level (client) data-sharing consent with a
  per-trade scope. Org-scoped, RLS-guarded (mirrors the 0019 ``_rls``
  pattern): one row per (org, kind); lifecycle granted→revoked on that row.
  This is the missing per-client setup primitive the Skills-Karten consent
  template needs — the per-artifact consent on
  ``dataset_artifacts`` gates a file, this gates the organisation's data.
- ``skills_cards`` — the anonymized per-trade aggregates themselves.
  GLOBAL reference data (no org_id, no RLS — like ``pricing_atlas``):
  written only by the privileged operator rebuild job, readable by every
  authenticated org. By construction a card carries no identifying data
  (no text, no codes, no supplier/project/org references — only trade,
  canonical unit, robust price statistics and counts) and exists only
  above the k-anonymity guards (≥2 orgs, ≥8 samples; see the model).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0020_skills_cards"
down_revision = "0019_position_feedback"
branch_labels = None
depends_on = None


def _guc_uuid() -> str:
    """Tolerant GUC predicate (same pattern as migration 0009)."""
    return (
        "(CASE WHEN current_setting('app.tenant_id', true) "
        "~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        "[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' "
        "THEN current_setting('app.tenant_id', true)::uuid "
        "ELSE NULL END)"
    )


def _rls(table: str) -> list[str]:
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        (
            f"CREATE POLICY org_isolation ON {table} "
            f"USING (org_id = {_guc_uuid()}) "
            f"WITH CHECK (org_id = {_guc_uuid()})"
        ),
    ]


def upgrade() -> None:
    # -- org-level consent (Skills-Karten / data sharing) --------------------
    op.create_table(
        "org_consents",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("kind", sa.String(32), nullable=False, index=True),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        # text[] on PostgreSQL, JSON array on SQLite (same shape as
        # db.base.StringArrayType, spelled out here so the migration does
        # not import app code).
        sa.Column(
            "scope_trades",
            sa.JSON().with_variant(sa.ARRAY(sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("obtained_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consent_doc_ref", sa.String(255), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("org_id", "kind", name="uq_org_consents_org_kind"),
    )

    # -- anonymized per-trade price cards (global reference data) ----------
    op.create_table(
        "skills_cards",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("trade", sa.String(64), nullable=False, index=True),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("org_count", sa.Integer(), nullable=False),
        sa.Column("price_low", sa.Numeric(14, 2), nullable=False),
        sa.Column("price_mid", sa.Numeric(14, 2), nullable=False),
        sa.Column("price_high", sa.Numeric(14, 2), nullable=False),
        sa.Column("date_from", sa.Date(), nullable=False),
        sa.Column("date_to", sa.Date(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("trade", "unit", name="uq_skills_cards_trade_unit"),
    )

    # -- RLS (PostgreSQL only; SQLite dev/tests rely on the repository layer) -
    # skills_cards is GLOBAL reference data (no org_id) like pricing_atlas —
    # no RLS, no policy; only org_consents carries the tenant boundary.
    if op.get_bind().dialect.name == "postgresql":
        for stmt in _rls("org_consents"):
            op.execute(stmt)


def downgrade() -> None:
    op.drop_table("skills_cards")
    op.drop_table("org_consents")
