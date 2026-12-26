"""Phase 1 schema tests.

Verify:
1. every model is registered on ``Base.metadata`` (13 tables);
2. every tenant table carries ``org_id`` FK to ``organizations``;
3. enums mirror the frozen contracts (values, not names);
4. relationships resolve (ORM mappers load);
5. RLS policies exist in the migration SQL for every tenant table;
6. the handwritten migration's enum lists don't drift from the models.
"""

from __future__ import annotations

import ast
from pathlib import Path

from sqlalchemy import inspect

import db.models  # noqa: F401  (registers all tables)
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import (
    AuditLog,
    ComplianceReport,
    DatasetArtifact,
    ExportRecord,
    Organization,
    PipelineRun,
    PricedLV,
    PriceRequest,
    Supplier,
    SupplierQuote,
    Tender,
    TradePackage,
    User,
    enums,
)

TENANT_TABLES = [
    "users",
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

EXPECTED_TABLES = ["organizations", *TENANT_TABLES]

ALL_MODELS = [
    Organization,
    User,
    Supplier,
    Tender,
    PipelineRun,
    TradePackage,
    PriceRequest,
    SupplierQuote,
    PricedLV,
    ComplianceReport,
    ExportRecord,
    AuditLog,
    DatasetArtifact,
]


def test_all_models_registered() -> None:
    registered = set(Base.metadata.tables.keys())
    for table in EXPECTED_TABLES:
        assert table in registered, f"missing table {table}"
    assert set(registered) >= set(EXPECTED_TABLES)


def test_every_tenant_table_has_org_id_fk() -> None:
    for table_name in TENANT_TABLES:
        table = Base.metadata.tables[table_name]
        assert "org_id" in table.c, f"{table_name} lacks org_id"
        fk = next(iter(table.c.org_id.foreign_keys))
        assert fk.column.table.name == "organizations"


def test_models_map_and_relationships_resolve() -> None:
    mapper = inspect(Organization)
    assert {r.key for r in mapper.relationships} >= {
        "users",
        "suppliers",
        "tenders",
        "pipelines",
        "audit_logs",
        "dataset_artifacts",
    }
    assert {r.key for r in inspect(User).relationships} >= {
        "organization",
        "uploaded_tenders",
        "approved_exports",
    }
    assert {r.key for r in inspect(Tender).relationships} >= {
        "organization",
        "pipeline_runs",
    }
    assert {r.key for r in inspect(Supplier).relationships} >= {
        "organization",
        "price_requests",
        "quotes",
    }


def test_enums_mirror_contracts() -> None:
    """DB enum values must match the orchestrator/contract string values."""
    pipeline_stage = Base.metadata.tables["pipelines"].c.stage
    assert pipeline_stage.type.enums == [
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
    ]
    role = Base.metadata.tables["users"].c.role
    assert role.type.enums == ["admin", "reviewer", "estimator"]
    quote_status = Base.metadata.tables["supplier_quotes"].c.status
    assert quote_status.type.enums == [
        "received",
        "parsed",
        "accepted",
        "rejected",
        "declined",
    ]


async def test_create_all_tables_on_sqlite() -> None:
    engine = create_memory_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = session_factory(engine)
    async with factory() as session:
        org = Organization(name="Test Bau GmbH", slug="test-bau")
        session.add(org)
        await session.flush()
        assert org.id is not None
        user = User(
            org_id=org.id,
            email="est@example.com",
            full_name="Est",
            role=enums.UserRole.ESTIMATOR,
        )
        session.add(user)
        await session.flush()
        assert user.org_id == org.id
    await engine.dispose()


def test_rls_policies_exist_in_migration_sql() -> None:
    """RLS is enforced at the DB layer: every tenant table has a policy."""
    migrations_dir = Path(__file__).resolve().parents[1] / "db" / "migrations"
    rls_sql = (migrations_dir / "rls_policies.sql").read_text(encoding="utf-8")
    initial = (migrations_dir / "versions" / "0001_initial_schema.py").read_text(encoding="utf-8")

    assert "ENABLE ROW LEVEL SECURITY" in rls_sql
    for table in EXPECTED_TABLES:
        if table == "users":
            # no RLS on users by design: login lookups must cross tenants
            assert "ALTER TABLE users ENABLE" not in rls_sql
            continue
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in rls_sql
    # The acting org is the request-scoped app.tenant_id GUC (Supabase-free).
    assert "current_setting('app.tenant_id', true)" in rls_sql
    # Migration applies RLS when on postgresql.
    assert "ENABLE ROW LEVEL SECURITY" in initial
    assert "current_setting('app.tenant_id', true)" in initial
    assert "auth.jwt()" not in initial  # no Supabase dependency survives


def test_repository_exists() -> None:
    from db.repository import Repository

    assert Repository is not None


def test_migration_enum_lists_match_model_enums() -> None:
    """The handwritten migration's enum value lists must not drift from the
    model enum classes (they must produce identical schemas).
    """
    migrations_dir = Path(__file__).resolve().parents[1] / "db" / "migrations"
    migration_src = (migrations_dir / "versions" / "0001_initial_schema.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(migration_src)

    # Extract every _enum(...) call's (name, values) from the migration AST.
    migration_enums: dict[str, list[str]] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_enum"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            name = node.args[0].value
            values = [a.value for a in node.args[1:] if isinstance(a, ast.Constant)]
            migration_enums[name] = values

    # Map migration enum names to the model enum classes they must match.
    class_by_name = {
        "user_role": enums.UserRole,
        "master_library": enums.MasterLibrary,
        "tender_status": enums.TenderStatus,
        "pipeline_stage": enums.PipelineStage,
        "price_request_status": enums.PriceRequestStatus,
        "quote_status": enums.QuoteStatus,
        "audit_role": enums.AuditRole,
        "audit_event": enums.AuditEvent,
        "artifact_type": enums.ArtifactType,
        "consent_status": enums.ConsentStatus,
        "split": enums.Split,
    }
    assert set(class_by_name) <= set(migration_enums), (
        f"missing migration enums: {set(class_by_name) - set(migration_enums)}"
    )
    for name, enum_cls in class_by_name.items():
        assert migration_enums[name] == [m.value for m in enum_cls], (
            f"migration enum {name!r} drifted from {enum_cls.__name__}: "
            f"{migration_enums[name]} != {[m.value for m in enum_cls]}"
        )


def test_org_scoped_mixin_on_tenant_models() -> None:
    for model in [User, Supplier, Tender, PipelineRun, AuditLog, DatasetArtifact]:
        assert "org_id" in model.__table__.c, model.__name__
    assert "org_id" not in Organization.__table__.c
