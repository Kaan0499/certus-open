"""0019: position-level review feedback (pilot) - manual price overrides + comments.

Pilot feedback: reviewers must be able to override the price of ANY LV
position in the review flow and leave per-position comments. Two additive,
org-scoped, RLS-guarded tables (RLS mirrors the ``_rls`` pattern from 0009):

- ``position_overrides`` - ONE active manual price override per
  (org, tender, position): the UNIQUE constraint is the upsert anchor, so a
  re-POST updates the single active override instead of piling up rows. The
  override outlives every reconciliation: re-reconcile rebuilds the PricedLV
  from quotes and the overrides re-apply on top (Pipeline.apply_position_overrides).
  ``tender_id`` references ``tenders.id`` exactly how ``pipelines`` does.
  ``prior_*`` columns freeze the position's pre-override priced state at
  override creation, so removing the override reverts positions with no
  Preisspiegel selection (vault fills, estimates) to their real prior price
  instead of keeping the manual price forever.
- ``position_comments`` - append-only per-position pilot comment thread
  (author = the session user's email, never a client-supplied identity).

Purely additive (P1 - core trunk unchanged).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0019_position_feedback"
down_revision = "0018_pricing_preferences"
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
    # -- pilot: manual price overrides (review flow) -------------------------
    op.create_table(
        "position_overrides",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        # Same reference shape as pipelines.tender_id (the review flow keys on
        # tender_id == pipeline_id; the UUID is the durable tender identity).
        sa.Column(
            "tender_id",
            sa.Uuid(),
            sa.ForeignKey("tenders.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("position_number", sa.String(64), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(255), nullable=False),
        # The pre-override priced state, captured at override creation so a
        # DELETE can revert positions with no Preisspiegel selection (vault
        # fills, estimates): prior_* is NULL only while the position was
        # unpriced at override time.
        sa.Column("prior_unit_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("prior_origin", sa.String(32), nullable=True),
        sa.Column("prior_reviewed_by", sa.String(255), nullable=True),
        sa.Column("prior_note", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        # CHECK: a prior baseline is complete or absent (never half-known).
        sa.CheckConstraint(
            "(prior_unit_price IS NULL AND prior_origin IS NULL) "
            "OR (prior_unit_price IS NOT NULL AND prior_origin IS NOT NULL)",
            name="ck_position_overrides_prior_complete",
        ),
        sa.UniqueConstraint(
            "org_id",
            "tender_id",
            "position_number",
            name="uq_position_overrides_org_tender_position",
        ),
        sa.CheckConstraint("unit_price > 0", name="ck_position_overrides_unit_price_positive"),
    )

    # -- pilot: per-position comment thread (append-only) ----------------------
    op.create_table(
        "position_comments",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "tender_id",
            sa.Uuid(),
            sa.ForeignKey("tenders.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("position_number", sa.String(64), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("author", sa.String(255), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )

    # -- RLS (PostgreSQL only; SQLite dev/tests rely on the repository layer) -
    if op.get_bind().dialect.name == "postgresql":
        for table in ("position_overrides", "position_comments"):
            for stmt in _rls(table):
                op.execute(stmt)


def downgrade() -> None:
    op.drop_table("position_comments")
    op.drop_table("position_overrides")
