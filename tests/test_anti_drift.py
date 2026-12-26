"""Anti-drift regression: ONE persistence layer, ONE alembic tree.

The original drift this suite guards against:

- TWO SQLAlchemy registries (``core.persistence.models`` WS-1 string-ID schema
  vs ``db.base.Base`` org/UUID schema) that both mapped colliding table names
  (users/suppliers/tenders/pipelines/priced_lvs/compliance_reports);
- TWO migration trees (``alembic/`` vs ``db/migrations/``) so the migrated
  database did not match the models the truncation fixture walked;
- a Supabase-only policy expression (``auth.jwt()``) that no local database
  could migrate.

Each rule below fails loudly if any of that comes back.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _fresh_import(name: str):
    """Import helper executed in a SUBPROCESS with the repo pinned on sys.path.

    A subprocess guarantees the editable-install finder cannot answer with a
    stale worktree copy (the ENV-1 hazard conftest guards against).
    """
    code = (
        "import sys;"
        f"sys.path.insert(0, r'{ROOT}');"
        "[sys.meta_path.remove(f) for f in list(sys.meta_path)"
        " if 'certus_0_0_1_finder' in type(f).__module__];"
        f"import {name};"
        "print('OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=120,
        check=False,  # returncode is inspected by the caller
    )
    return proc


class TestOneRegistry:
    def test_stale_ws1_models_are_gone(self):
        """``core.persistence.models`` / ``repositories`` must NOT import."""
        for module in ("core.persistence.models", "core.persistence.repositories"):
            proc = _fresh_import(module)
            assert proc.returncode != 0, (
                f"{module} imports again - the retired WS-1 registry came back"
            )
            assert "ModuleNotFoundError" in proc.stderr

    def test_single_base_object(self):
        """core.persistence.db.Base IS db.base.Base - one registry, no aliasing."""
        code = (
            "import sys;"
            f"sys.path.insert(0, r'{ROOT}');"
            "[sys.meta_path.remove(f) for f in list(sys.meta_path)"
            " if 'certus_0_0_1_finder' in type(f).__module__];"
            "import db.models as m;"
            "from db.base import Base as b1;"
            "from core.persistence.db import Base as b2;"
            "from core.persistence import Base as b3;"
            "assert b1 is b2 is b3, 'multiple Base objects';"
            "print(len(b1.metadata.tables))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            timeout=120,
            check=False,  # asserted directly below
        )
        assert proc.returncode == 0, proc.stderr
        assert int(proc.stdout.strip()) >= 20  # the full consolidated registry

    def test_no_colliding_table_names(self):
        """Every __tablename__ is unique across the registry."""
        import db.models  # noqa: F401
        from db.base import Base

        seen: dict[str, str] = {}
        for table in Base.metadata.tables.values():
            owner = f"{table.schema or 'public'}.{table.name}"
            assert table.name not in seen, (
                f"table {table.name!r} mapped twice ({seen.get(table.name)} and "
                f"{owner}) - two models on one table"
            )
            seen[table.name] = owner


class TestOneAlembicTree:
    def test_single_migration_head(self):
        import re

        from alembic.config import Config
        from alembic.script import ScriptDirectory

        cfg = Config(str(ROOT / "alembic.ini"))
        script = ScriptDirectory.from_config(cfg)
        heads = script.get_heads()
        assert len(heads) == 1, f"expected exactly one head, got {heads}"
        # pinned to the numbered-chain convention so an accidental second
        # tree/branch (or a stray head) fails loudly (4-5 digit numeric
        # prefix: 0001..99999 keeps the single chain intact)
        assert re.fullmatch(r"[0-9]{4,5}_.+", heads[0]), heads

    def test_old_parallel_tree_is_gone(self):
        assert not (ROOT / "alembic" / "versions").exists(), (
            "the retired parallel alembic/ tree came back"
        )


class TestSchemaDrift:
    def test_rls_has_no_supabase_dependency(self):
        """Policies read the portable app.tenant_id GUC, never auth.jwt()."""
        migrations = ROOT / "db" / "migrations"
        for path in [*sorted(migrations.rglob("*.py")), migrations / "rls_policies.sql"]:
            text = path.read_text(encoding="utf-8")
            assert "auth.jwt()" not in text, f"Supabase dependency in {path.name}"

    def test_migrated_schema_matches_registry(self, db_engine):
        """Every model table exists in the migrated DB - and vice versa."""
        from sqlalchemy import inspect as sa_inspect

        import db.models  # noqa: F401
        from db.base import Base

        inspector = sa_inspect(db_engine)
        db_tables = set(inspector.get_table_names()) - {"alembic_version"}
        model_tables = set(Base.metadata.tables.keys())
        assert model_tables <= db_tables, (
            f"model tables missing from DB: {sorted(model_tables - db_tables)}"
        )
        assert db_tables <= model_tables, (
            f"DB tables without models (drift): {sorted(db_tables - model_tables)}"
        )

    def test_id_columns_keep_the_external_format(self):
        """usr_/sup_ external ids survived the consolidation (no UUID flip)."""
        from db.models import Supplier, User

        assert isinstance(User.__table__.c.id.type.python_type(), str)
        assert isinstance(Supplier.__table__.c.id.type.python_type(), str)


@pytest.mark.parametrize("module", ["db.models", "core.persistence.pipeline_store"])
def test_surviving_modules_import_clean(module):
    proc = _fresh_import(module)
    assert proc.returncode == 0, proc.stderr
