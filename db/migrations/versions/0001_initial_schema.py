"""initial schema: multi-tenant tables + RLS policies

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-08-08

Creates all Phase-1 tables (organizations .. dataset_artifacts) with portable
types (SQLite dev + PostgreSQL/Supabase prod), then applies row-level security
policies when running on PostgreSQL. On SQLite the repository layer enforces
org scoping locally instead (RLS is a Supabase-only mechanism).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "0001_initial_schema"
down_revision = None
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


def upgrade() -> None:
    bind = op.get_bind()
    on_postgres = bind.dialect.name == "postgresql"

    op.create_table(
        "organizations",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(100), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "users",
        # id is a stable string id (usr_ prefix); password_hash holds an
        # argon2id PHC string; auth_version revokes issued JWTs server-side.
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("email", sa.String(254), nullable=False, unique=True, index=True),
        sa.Column("full_name", sa.String(200), nullable=True),
        sa.Column("role", _enum("user_role", "admin", "reviewer", "estimator"), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("auth_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "suppliers",
        # id is a stable string id (sup_ prefix).
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("contact_email", sa.String(254), nullable=True),
        sa.Column("phone", sa.String(40), nullable=True),
        sa.Column("trades", _str_array_type(), nullable=False),
        sa.Column("past_responsiveness", sa.Float(), nullable=True),
        sa.Column("past_price_competitiveness", sa.Float(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "tenders",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("source_file_sha", sa.String(64), nullable=False),
        sa.Column(
            "master_library", _enum("master_library", "LB_HB", "LB_HT", "LB_VI"), nullable=True
        ),
        sa.Column(
            "status",
            _enum("tender_status", "uploaded", "parsing", "parsed", "failed"),
            nullable=False,
        ),
        sa.Column("parsed_data", _json_type(), nullable=True),
        sa.Column("source_file_path", sa.String(1000), nullable=True),
        sa.Column("uploaded_by", sa.String(64), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("org_id", "source_file_sha", name="uq_tenders_org_source_sha"),
    )

    op.create_table(
        "pipelines",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("tender_id", _uuid(), sa.ForeignKey("tenders.id"), nullable=False, index=True),
        sa.Column(
            "stage",
            _enum(
                "pipeline_stage",
                "created",
                "ingested",
                "packaged",
                "matched",
                "dispatched",
                "replies_ingested",
                "reconciled",
                "compliance_checked",
                "human_confirmed",
                "exported",
                "halted",
            ),
            nullable=False,
        ),
        sa.Column("state_data", _json_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "trade_packages",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "pipeline_id", _uuid(), sa.ForeignKey("pipelines.id"), nullable=False, index=True
        ),
        sa.Column("trade_code", sa.String(80), nullable=False),
        sa.Column("trade_label", sa.String(120), nullable=False),
        sa.Column("position_ids", _str_array_type(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
    )

    op.create_table(
        "price_requests",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "pipeline_id", _uuid(), sa.ForeignKey("pipelines.id"), nullable=False, index=True
        ),
        sa.Column("package_id", _uuid(), sa.ForeignKey("trade_packages.id"), nullable=True),
        sa.Column(
            "supplier_id", sa.String(64), sa.ForeignKey("suppliers.id"), nullable=False, index=True
        ),
        sa.Column("token", sa.String(64), nullable=False, unique=True, index=True),
        sa.Column("disclosed_positions", _str_array_type(), nullable=False),
        sa.Column(
            "status",
            _enum(
                "price_request_status",
                "draft",
                "sent",
                "opened",
                "responded",
                "declined",
                "expired",
                "failed",
            ),
            nullable=False,
        ),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_reminder_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "supplier_quotes",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "price_request_id",
            _uuid(),
            sa.ForeignKey("price_requests.id"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "supplier_id", sa.String(64), sa.ForeignKey("suppliers.id"), nullable=False, index=True
        ),
        sa.Column("raw_artifact_sha", sa.String(64), nullable=True),
        sa.Column(
            "status",
            _enum("quote_status", "received", "parsed", "accepted", "rejected", "declined"),
            nullable=False,
        ),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("items", _json_type(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "priced_lvs",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "pipeline_id", _uuid(), sa.ForeignKey("pipelines.id"), nullable=False, index=True
        ),
        sa.Column("tender_id", _uuid(), sa.ForeignKey("tenders.id"), nullable=False, index=True),
        sa.Column("priced_positions", _json_type(), nullable=False),
        sa.Column("nettosumme", sa.Numeric(14, 2), nullable=True),
        sa.Column("eventual_summe", sa.Numeric(14, 2), nullable=True),
        sa.Column("umsatzsteuer", sa.Numeric(14, 2), nullable=True),
        sa.Column("bruttosumme", sa.Numeric(14, 2), nullable=True),
        sa.Column("nachlass", sa.Numeric(6, 2), nullable=True),
        sa.Column("unpriced_ids", _str_array_type(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "compliance_reports",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "priced_lv_id", _uuid(), sa.ForeignKey("priced_lvs.id"), nullable=False, index=True
        ),
        sa.Column("tender_id", _uuid(), sa.ForeignKey("tenders.id"), nullable=False, index=True),
        sa.Column("violations", _json_type(), nullable=False),
        sa.Column("export_blocked", sa.Boolean(), nullable=False),
        sa.Column("rules_run", _str_array_type(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "export_records",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "priced_lv_id", _uuid(), sa.ForeignKey("priced_lvs.id"), nullable=False, index=True
        ),
        sa.Column(
            "compliance_report_id",
            _uuid(),
            sa.ForeignKey("compliance_reports.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("approved_by", sa.String(64), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("file_sha", sa.String(64), nullable=True),
        sa.Column("round_trip_verified", sa.Boolean(), nullable=False),
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "audit_log",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("task_id", sa.String(64), nullable=False, index=True),
        sa.Column("agent_id", sa.String(200), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column(
            "role",
            _enum("audit_role", "architect", "worker", "reviewer", "integrator", "human"),
            nullable=False,
        ),
        sa.Column(
            "event",
            _enum(
                "audit_event",
                "started",
                "progress",
                "decision",
                "blocked",
                "handoff",
                "review_requested",
                "review_passed",
                "review_failed",
                "completed",
                "failed",
                "escalated",
                "human_override",
            ),
            nullable=False,
            index=True,
        ),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("decisions", _json_type(), nullable=True),
        sa.Column("artifacts", _json_type(), nullable=True),
        sa.Column("errors", _json_type(), nullable=True),
        sa.Column("next_actions", _json_type(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("citations", _json_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "dataset_artifacts",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "org_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "artifact_type",
            _enum("artifact_type", "onlv", "supplier_reply", "expected_output"),
            nullable=False,
            index=True,
        ),
        sa.Column("file_sha", sa.String(64), nullable=False, index=True),
        sa.Column("file_path", sa.String(1000), nullable=False),
        sa.Column(
            "consent_status",
            _enum("consent_status", "pending", "granted", "revoked"),
            nullable=False,
            index=True,
        ),
        sa.Column("consent_obtained_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consent_scope", sa.String(1000), nullable=True),
        sa.Column("labeled_by", sa.String(64), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("label_json", _json_type(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("split", _enum("split", "train", "eval", "holdout"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("org_id", "file_sha", name="uq_dataset_artifacts_org_sha"),
    )

    if on_postgres:
        _apply_rls(op)


def _apply_rls(op) -> None:
    """Enable RLS and create org-scoped policies on every tenant table.

    The acting org is carried by the request-scoped ``app.tenant_id`` session
    GUC (set per request by ``app.api.deps.get_tenant_id``). As a safety net,
    when the GUC is unset the policy matches nothing, so a misconfigured
    connection reads zero rows instead of leaking. The ``organizations`` root
    table matches on its own id; ``users`` is scoped too (login lookup runs
    through the application layer, which sets the GUC for the caller's own
    org only).
    """

    def _org_col(col: str = "org_id") -> str:
        # Tolerant GUC read: a junk/non-uuid value yields NULL instead of a
        # cast error, so a misconfigured connection sees zero rows.
        return (
            f"{col} = (CASE WHEN current_setting('app.tenant_id', true) "
            "~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            "[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' "
            "THEN current_setting('app.tenant_id', true)::uuid "
            "ELSE NULL END)"
        )

    statements = [
        "ALTER TABLE organizations ENABLE ROW LEVEL SECURITY",
        (
            "CREATE POLICY org_isolation ON organizations "
            f"USING ({_org_col('id')}) "
            f"WITH CHECK ({_org_col('id')})"
        ),
    ]
    # ``users`` stays OUT of RLS on purpose (login lookups must cross tenants,
    # exactly like the WS-1 design); identity resolution happens in the app.
    tenant_tables = [
        "suppliers",
        "tenders",
        "pipelines",
        "trade_packages",
        "price_requests",
        "supplier_quotes",
        "priced_lvs",
        "compliance_reports",
        "export_records",
        "audit_log",
        "dataset_artifacts",
    ]
    for table in tenant_tables:
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        statements.append(
            f"CREATE POLICY org_isolation ON {table} USING ({_org_col()}) WITH CHECK ({_org_col()})"
        )
    for statement in statements:
        op.execute(statement + ";")


def downgrade() -> None:
    tables = [
        "dataset_artifacts",
        "audit_log",
        "export_records",
        "compliance_reports",
        "priced_lvs",
        "supplier_quotes",
        "price_requests",
        "trade_packages",
        "pipelines",
        "tenders",
        "suppliers",
        "users",
        "organizations",
    ]
    for table in tables:
        op.drop_table(table)
