"""Feature flags: env kill-switch, org override precedence, API surface."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import db.models  # noqa: F401
from core.flags import DEFAULT_FLAGS, FlagService, _env_key
from db.models import FeatureFlag, Organization


def _client(db_session_factory):
    import sys
    from pathlib import Path

    sys.path.insert(0, ".")
    from app.api import create_app
    from tests.test_t10_orchestrator import (
        fake_rulebook_factory,
        prompt_driven_model_call,
    )

    return TestClient(
        create_app(
            model_call=prompt_driven_model_call,
            rulebook_call=fake_rulebook_factory(True),
            ledger_path=Path(".tmp_backup") / "flags.jsonl",
            session_factory=db_session_factory,
            auth_session_factory=sessionmaker(
                bind=db_session_factory.kw["bind"], expire_on_commit=False
            ),
        )
    )


class TestFlagService:
    def test_code_defaults(self):
        svc = FlagService()
        for name, (default, _desc) in DEFAULT_FLAGS.items():
            assert svc.is_enabled(name) is default

    def test_unknown_flag_is_off_and_env_override_wins(self, monkeypatch):
        svc = FlagService()
        assert svc.is_enabled("no_such_flag") is False
        monkeypatch.setenv(_env_key("supplier_self_service"), "1")
        assert svc.is_enabled("supplier_self_service") is True
        # kill-switch semantics even for a flag defaulted ON
        monkeypatch.setenv(_env_key("analytics_dashboards"), "0")
        assert svc.is_enabled("analytics_dashboards") is False

    def test_org_override_beats_default_but_env_beats_org(
        self, db_session_factory, db_session, monkeypatch
    ):
        oid = uuid.uuid4()
        db_session.add(Organization(id=oid, name="Pilot", slug=f"pilot-{oid.hex[:8]}"))
        db_session.flush()
        db_session.add(FeatureFlag(name="white_label", org_id=oid, enabled=True))
        db_session.commit()

        svc = FlagService(session_factory=db_session_factory)
        assert svc.is_enabled("white_label", org_id=str(oid)) is True
        assert svc.is_enabled("white_label", org_id=str(uuid.uuid4())) is False

        monkeypatch.setenv(_env_key("white_label"), "0")
        assert svc.is_enabled("white_label", org_id=str(oid)) is False

    def test_broken_db_degrades_to_defaults(self, tmp_path):
        from sqlalchemy import create_engine

        broken = create_engine("sqlite:///:memory:")
        # no tables created on purpose -> query raises -> service degrades
        svc = FlagService(session_factory=sessionmaker(bind=broken))
        assert svc.is_enabled("gaeb_export") == DEFAULT_FLAGS["gaeb_export"][0]


class TestFeaturesAPI:
    def test_features_endpoint_lists_all_flags(self, db_session_factory, db_isolation):
        client = _client(db_session_factory)
        r = client.get("/api/v1/features")
        assert r.status_code == 200
        flags = r.json()["flags"]
        assert set(flags) == set(DEFAULT_FLAGS)
        assert all("enabled" in v for v in flags.values())

    def test_migration_creates_table_on_fresh_db(self, db_engine):
        from sqlalchemy import inspect as sa_inspect

        tables = set(sa_inspect(db_engine).get_table_names())
        assert "feature_flags" in tables
