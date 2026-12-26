"""Position override + comment tests (pilot review flow).

Two surfaces, mirroring the split of tests/test_pricing_bridge.py (pure
application step) and tests/test_vault_fills_api.py (HTTP surface):

- ``Pipeline.apply_position_overrides`` (core/orchestration): manual price
  replaces the quote price (origin=MANUAL, reviewed_by, note marker), sums
  recompute (they are computed properties), applying twice is idempotent, a
  deleted override reverts AT DELETE TIME (quote-derived selection first,
  else the override's frozen prior baseline), the step is RECONCILED-only,
  and non-positive/duplicate overrides are refused BEFORE any mutation.
- The router (app/api/routes_positions.py) IS mounted in main.py; these HTTP
  tests still build a minimal FastAPI app that includes ONLY the positions
  router (conftest's ``make_app`` builds the full ``create_app`` whose store
  the minimal app cannot share). The app wires the REAL request-session
  factory (Postgres test DB, RLS GUC set by the real ``get_tenant_id``) and
  overrides exactly one dependency - ``get_current_user`` - so the tests
  control the acting session user (role + email + org) while ``auth_guard``/
  ``require_role``/``get_tenant_id`` keep their production behaviour. The
  in-memory pipeline store and the durable-snapshot closure mirror main.py's
  wiring (``create_import_router`` pattern): a POST applies immediately,
  persists the PricedLV snapshot into ``pipelines.state_data``, and writes
  the audit row + D11 event on the request transaction.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.api.deps import get_current_user
from app.api.routes_positions import create_positions_router
from core.orchestration import Pipeline, PipelineStage, PositionOverride
from core.orchestration.errors import PipelineStateError
from core.persistence.outbox_store import persist_outbox
from core.persistence.pipeline_store import snapshot_state
from db.models import AuditLog, Organization, PipelineRun, Tender, User
from db.models.data_strategy_events import PricingEvent
from db.models.enums import AuditEvent, PricingEventType, UserRole
from db.models.enums import PipelineStage as DbPipelineStage
from db.models.position_feedback import PositionComment
from db.models.position_feedback import PositionOverride as PositionOverrideRow
from spec.contracts.priced import PricedPosition, PriceOrigin
from tests.test_t10_orchestrator import ONLV, make_pipeline, run_to_reconciled

AUSHUB = "01.01.03.01.01"  # quote-derived EP 8.50, Menge 250.000 m3
BETON = "01.01.07.03.01"  # quote-derived EP 185.00, Menge 45.500 m3
BETONPUMPE = "01.01.07.03.02"  # quote-derived EP 12.50, Menge 45.500 m3
GEHWEG_PA = "02.01.13.01.01"  # quote-derived EP 3500.00, Menge 1.000 PA
PFLASTER = "02.01.13.01.02"  # quote-derived EP 42.00, Menge 120.000 m2

REVIEWER = "hans@certus.example.com"


def _beton(pipeline: Pipeline):
    assert pipeline.priced_lv is not None
    return next(p for p in pipeline.priced_lv.positions if p.position_number == BETON)


# ---------------------------------------------------------------------------
# Pipeline.apply_position_overrides (pure application step)
# ---------------------------------------------------------------------------


class TestApplyPositionOverrides:
    def test_override_replaces_price_origin_reviewed_by_and_recomputes_sums(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        run_to_reconciled(pipeline)
        original = _beton(pipeline)
        assert original.origin is PriceOrigin.SUPPLIER_QUOTE
        net_before = pipeline.priced_lv.nettosumme

        applied = pipeline.apply_position_overrides(
            [
                PositionOverride(
                    position_number=BETON,
                    unit_price=Decimal("200.00"),
                    reviewed_by=REVIEWER,
                    note="Pilotkorrektur",
                )
            ]
        )

        assert applied == [BETON]
        overridden = _beton(pipeline)
        assert overridden.unit_price == Decimal("200.00")
        assert overridden.origin is PriceOrigin.MANUAL
        assert overridden.reviewed_by == REVIEWER
        expected_notes = "Manuell überschrieben: Pilotkorrektur"
        if original.notes:
            expected_notes = f"{expected_notes} | {original.notes}"
        assert overridden.notes == expected_notes
        # the sums are computed properties derived from positions: overriding
        # the EP recomputes them (200.00 - 185.00) * 45.500 = 682.50
        assert pipeline.priced_lv.nettosumme == net_before + Decimal("682.50")
        # the step never transitions the stage: the T07 gate re-runs
        assert pipeline.stage is PipelineStage.RECONCILED

    def test_applying_twice_yields_the_same_priced_lv(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        run_to_reconciled(pipeline)
        overrides = [
            PositionOverride(
                position_number=BETON,
                unit_price=Decimal("200.00"),
                reviewed_by=REVIEWER,
                note="Pilotkorrektur",
            )
        ]
        pipeline.apply_position_overrides(overrides)
        first = pipeline.priced_lv.model_dump(mode="json")
        assert pipeline.apply_position_overrides(overrides) == [BETON]
        assert pipeline.priced_lv.model_dump(mode="json") == first

    def test_deleted_override_reverts_to_the_quote_derived_price(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        run_to_reconciled(pipeline)
        original = _beton(pipeline)
        original_dump = original.model_dump(mode="json")

        pipeline.apply_position_overrides(
            [
                PositionOverride(
                    position_number=BETON,
                    unit_price=Decimal("200.00"),
                    reviewed_by=REVIEWER,
                )
            ]
        )
        assert _beton(pipeline).origin is PriceOrigin.MANUAL

        # the override row is gone -> the next apply reverts the position
        # (reverts are side effects: the return lists the newly-applied only)
        assert pipeline.apply_position_overrides([]) == []
        assert _beton(pipeline).model_dump(mode="json") == original_dump

    def test_deleted_override_reverts_to_the_prior_baseline_when_no_selection(self, tmp_path):
        """F4: a MANUAL position WITHOUT a Preisspiegel selection (a vault
        fill, HISTORICAL) reverts to the override's frozen prior baseline,
        never to a phantom quote price and never keeping the manual price."""
        pipeline = make_pipeline(tmp_path)
        # reconcile with a GAP: reply only to the request that leaves BETON
        # unpriced, so BETON has no Preisspiegel selection later
        from core.orchestration import ReplyInput
        from tests.test_t10_orchestrator import REPLY_TEXT, build_suppliers

        pipeline.ingest(ONLV, source_document_id="doc_onlv_001")
        pipeline.package()
        suppliers = build_suppliers(pipeline)
        pipeline.match(suppliers)
        pipeline.dispatch(suppliers)
        target = next(r for r in pipeline.requests if BETON not in r.disclosed_positions)
        pipeline.ingest_replies([ReplyInput(request_id=target.request_id, text_export=REPLY_TEXT)])
        pipeline.reconcile()
        assert BETON in pipeline.unpriced_ids
        # price one still-unpriced position the way the vault bridge does
        fill_number = pipeline.unpriced_ids[0]
        tender_pos = pipeline.tender.by_number(fill_number)
        assert tender_pos is not None
        fill = PricedPosition(
            position_number=tender_pos.position_number,
            kurztext=tender_pos.kurztext,
            quantity=tender_pos.quantity,
            unit=tender_pos.unit,
            item_type=tender_pos.item_type,
            unit_price=Decimal("90.00"),
            origin=PriceOrigin.HISTORICAL,
            reviewed_by=REVIEWER,
            notes="Aus Vault: lv-2024.xlsx",
        )
        pipeline.apply_vault_fills([fill])

        override = PositionOverride(
            position_number=fill_number,
            unit_price=Decimal("120.00"),
            reviewed_by=REVIEWER,
            note="Pilotkorrektur",
            prior_unit_price=Decimal("90.00"),
            prior_origin=PriceOrigin.HISTORICAL.value,
            prior_reviewed_by=REVIEWER,
            prior_note="Aus Vault: lv-2024.xlsx",
        )
        assert pipeline.apply_position_overrides([override]) == [fill_number]
        priced = next(p for p in pipeline.priced_lv.positions if p.position_number == fill_number)
        assert priced.origin is PriceOrigin.MANUAL
        assert priced.unit_price == Decimal("120.00")

        # DELETE: the row is gone; the revert instruction carries the frozen
        # prior baseline (there is no Preisspiegel cell to fall back to)
        assert pipeline.apply_position_overrides([], reverts=[override]) == []
        reverted = next(p for p in pipeline.priced_lv.positions if p.position_number == fill_number)
        assert reverted.origin is PriceOrigin.HISTORICAL
        assert reverted.unit_price == Decimal("90.00")
        assert reverted.reviewed_by == REVIEWER
        assert reverted.notes == "Aus Vault: lv-2024.xlsx"

    def test_reconciled_only(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.ingest(ONLV, source_document_id="doc_onlv_001")
        with pytest.raises(PipelineStateError):
            pipeline.apply_position_overrides(
                [
                    PositionOverride(
                        position_number=BETON,
                        unit_price=Decimal("200.00"),
                        reviewed_by=REVIEWER,
                    )
                ]
            )

    def test_non_positive_price_refused_before_any_mutation(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        run_to_reconciled(pipeline)
        before = pipeline.priced_lv.model_dump(mode="json")
        with pytest.raises(ValueError, match="must be positive"):
            pipeline.apply_position_overrides(
                [
                    PositionOverride(
                        position_number=BETON,
                        unit_price=Decimal("0.00"),
                        reviewed_by=REVIEWER,
                    )
                ]
            )
        with pytest.raises(ValueError, match="must be positive"):
            pipeline.apply_position_overrides(
                [
                    PositionOverride(
                        position_number=BETON,
                        unit_price=Decimal("-1.00"),
                        reviewed_by=REVIEWER,
                    )
                ]
            )
        assert pipeline.priced_lv.model_dump(mode="json") == before

    def test_duplicate_override_refused(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        run_to_reconciled(pipeline)
        with pytest.raises(ValueError, match="duplicate manual override"):
            pipeline.apply_position_overrides(
                [
                    PositionOverride(
                        position_number=BETON,
                        unit_price=Decimal("200.00"),
                        reviewed_by=REVIEWER,
                    ),
                    PositionOverride(
                        position_number=BETON,
                        unit_price=Decimal("210.00"),
                        reviewed_by=REVIEWER,
                    ),
                ]
            )

    def test_unknown_positions_are_skipped(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        run_to_reconciled(pipeline)
        applied = pipeline.apply_position_overrides(
            [
                PositionOverride(
                    position_number="99.99.99.99.99",
                    unit_price=Decimal("10.00"),
                    reviewed_by=REVIEWER,
                )
            ]
        )
        assert applied == []

    def test_ep_is_quantized_half_up_to_the_cent(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        run_to_reconciled(pipeline)
        pipeline.apply_position_overrides(
            [
                PositionOverride(
                    position_number=BETON,
                    unit_price=Decimal("200.005"),
                    reviewed_by=REVIEWER,
                )
            ]
        )
        assert _beton(pipeline).unit_price == Decimal("200.01")


# ---------------------------------------------------------------------------
# HTTP surface (minimal app: only the positions router)
# ---------------------------------------------------------------------------


def _seed_user(db_session, org_id, *, email, role=UserRole.REVIEWER):
    user = User(
        org_id=uuid.UUID(str(org_id)),
        email=email,
        role=role,
        full_name=email.split("@")[0],
    )
    db_session.add(user)
    db_session.commit()
    return user


def _persist_run_update(db_session_factory):
    """Mirror of main.py's durable-snapshot closure (vault-fills posture)."""

    def _persist(run_row_id, org_id, pipeline):
        with db_session_factory() as session:
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(org_id)}
            )
            row = session.get(PipelineRun, run_row_id)
            if row is not None:
                row.stage = DbPipelineStage(pipeline.stage.value)
                row.state_data = snapshot_state(pipeline)
            persist_outbox(session, org_id=str(org_id), pipeline=pipeline)
            session.commit()

    return _persist


def _make_client(db_session_factory, sync_session_factory, store, persist, user):
    """Minimal app: the positions router + the real DB session, one override."""
    app = FastAPI()
    app.state.session_factory = db_session_factory
    app.state.auth_session_factory = sync_session_factory
    app.state.jwt_enabled = True
    app.state.jwt_secret = "positions-router-test-secret-0123456789"
    app.state.require_auth = True
    app.state.default_org_id = str(uuid.uuid4())
    app.include_router(create_positions_router(store=store, persist_run_update=persist))
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def _bootstrap_review_flow(
    db_session,
    db_session_factory,
    sync_session_factory,
    org_id,
    tmp_path,
    *,
    reconciled=True,
):
    """A reconciled pipeline + durable tender/pipelines rows + router wiring."""
    pipeline = make_pipeline(tmp_path)
    if reconciled:
        run_to_reconciled(pipeline)
    else:
        pipeline.ingest(ONLV, source_document_id="doc_onlv_001")
    org_uuid = uuid.UUID(str(org_id))
    tender = Tender(
        org_id=org_uuid,
        title="Pilot-LV",
        source_file_sha=uuid.uuid4().hex * 2,
        parsed_data={},
    )
    db_session.add(tender)
    db_session.flush()
    run_row = PipelineRun(
        org_id=org_uuid,
        tender_id=tender.id,
        stage=DbPipelineStage(pipeline.stage.value),
        state_data=snapshot_state(pipeline),
    )
    db_session.add(run_row)
    db_session.commit()
    store = {pipeline.pipeline_id: (pipeline, org_id, run_row.id)}
    persist = _persist_run_update(db_session_factory)

    def client_for(user):
        return _make_client(db_session_factory, sync_session_factory, store, persist, user)

    return pipeline, store, run_row.id, tender.id, client_for


def _post_override(client, pipeline_id, position=BETON, **json):
    payload = {"unit_price": "200.00", "note": "Pilotkorrektur"}
    payload.update(json)
    return client.post(f"/api/v1/tenders/{pipeline_id}/positions/{position}/override", json=payload)


class TestPositionOverridesApi:
    def test_post_override_applies_and_persists(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        pipeline, _store, run_row_id, tender_id, client_for = _bootstrap_review_flow(
            db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
        )
        reviewer = _seed_user(db_session, bootstrap_org, email=REVIEWER)
        client = client_for(reviewer)

        resp = _post_override(client, pipeline.pipeline_id)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is True
        assert body["applied"] == [BETON]
        assert body["reviewed_by"] == REVIEWER
        assert body["unit_price"] == "200"

        # the in-memory LV carries the manual price + provenance
        pos = _beton(pipeline)
        assert pos.unit_price == Decimal("200.00")
        assert pos.origin is PriceOrigin.MANUAL
        assert pos.reviewed_by == REVIEWER

        # the durable snapshot reflects it at once
        row = db_session.get(PipelineRun, run_row_id)
        snap = next(
            p for p in row.state_data["priced_lv"]["positions"] if p["position_number"] == BETON
        )
        assert snap["origin"] == "manual"
        assert snap["unit_price"] == "200.00"
        assert snap["reviewed_by"] == REVIEWER

        # ONE active override row, keyed by the tender UUID
        rows = db_session.scalars(
            select(PositionOverrideRow).where(
                PositionOverrideRow.org_id == uuid.UUID(bootstrap_org)
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].tender_id == tender_id
        assert rows[0].created_by == REVIEWER

        # audit row (HUMAN_OVERRIDE) on the request transaction
        audit = db_session.scalars(
            select(AuditLog).where(
                AuditLog.org_id == uuid.UUID(bootstrap_org),
                AuditLog.event == AuditEvent.HUMAN_OVERRIDE,
            )
        ).all()
        assert len(audit) == 1
        assert BETON in audit[0].summary
        assert REVIEWER in audit[0].summary

        # D11 edit event (unpaired), payload linking the override row
        events = db_session.scalars(
            select(PricingEvent).where(
                PricingEvent.org_id == uuid.UUID(bootstrap_org),
                PricingEvent.event_type == PricingEventType.EDIT.value,
            )
        ).all()
        assert len(events) == 1
        assert events[0].payload["override_id"] == str(rows[0].id)
        assert events[0].suggestion == {"corrected_price": "200.00"}
        assert events[0].gaeb_code == BETON

    def test_repost_updates_the_single_active_override(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        pipeline, *_rest, client_for = _bootstrap_review_flow(
            db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
        )
        reviewer = _seed_user(db_session, bootstrap_org, email=REVIEWER)
        client = client_for(reviewer)

        first = _post_override(client, pipeline.pipeline_id)
        assert first.status_code == 200
        second = _post_override(client, pipeline.pipeline_id, unit_price="210.00")
        assert second.status_code == 200
        assert second.json()["unit_price"] == "210"

        rows = db_session.scalars(
            select(PositionOverrideRow).where(
                PositionOverrideRow.org_id == uuid.UUID(bootstrap_org)
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].unit_price == Decimal("210.00")
        assert _beton(pipeline).unit_price == Decimal("210.00")

    def test_override_survives_full_reconciliation(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        pipeline, store, run_row_id, _tender_id, client_for = _bootstrap_review_flow(
            db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
        )
        reviewer = _seed_user(db_session, bootstrap_org, email=REVIEWER)
        client = client_for(reviewer)
        assert _post_override(client, pipeline.pipeline_id).status_code == 200

        # full pipeline re-run: a FRESH pipeline reconciles the same tender,
        # rebuilding the PricedLV from quotes (manual price gone)
        rebuilt = make_pipeline(tmp_path)
        run_to_reconciled(rebuilt)
        assert _beton(rebuilt).origin is PriceOrigin.SUPPLIER_QUOTE
        assert _beton(rebuilt).unit_price == Decimal("185.00")
        store[rebuilt.pipeline_id] = (rebuilt, bootstrap_org, run_row_id)

        # the next apply (any override POST) re-applies EVERY active override
        resp = _post_override(client, rebuilt.pipeline_id, position=BETONPUMPE, unit_price="15.00")
        assert resp.status_code == 200, resp.text
        assert resp.json()["applied"] == [BETON, BETONPUMPE]

        beton = _beton(rebuilt)
        assert beton.origin is PriceOrigin.MANUAL
        assert beton.unit_price == Decimal("200.00")
        assert beton.reviewed_by == REVIEWER
        pump = next(p for p in rebuilt.priced_lv.positions if p.position_number == BETONPUMPE)
        assert pump.origin is PriceOrigin.MANUAL
        assert pump.unit_price == Decimal("15.00")

    def test_delete_override_reverts_at_delete_time(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        pipeline, *_rest, client_for = _bootstrap_review_flow(
            db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
        )
        reviewer = _seed_user(db_session, bootstrap_org, email=REVIEWER)
        client = client_for(reviewer)
        assert _post_override(client, pipeline.pipeline_id).status_code == 200
        assert _beton(pipeline).origin is PriceOrigin.MANUAL

        resp = client.delete(f"/api/v1/tenders/{pipeline.pipeline_id}/positions/{BETON}/override")
        assert resp.status_code == 200, resp.text
        assert resp.json()["ok"] is True

        # the override row is gone AND the LV reverted at delete time (no
        # stale manual price can ride into an export); the durable snapshot
        # persisted the revert in the same request
        rows = db_session.scalars(
            select(PositionOverrideRow).where(
                PositionOverrideRow.org_id == uuid.UUID(bootstrap_org)
            )
        ).all()
        assert rows == []
        beton = _beton(pipeline)
        assert beton.origin is PriceOrigin.SUPPLIER_QUOTE
        assert beton.unit_price == Decimal("185.00")
        decisions = db_session.scalars(
            select(AuditLog).where(
                AuditLog.org_id == uuid.UUID(bootstrap_org),
                AuditLog.event == AuditEvent.DECISION,
            )
        ).all()
        assert any("removed the manual override" in a.summary for a in decisions)

        # the next apply (any override POST) keeps the revert standing
        resp = _post_override(client, pipeline.pipeline_id, position=BETONPUMPE, unit_price="15.00")
        assert resp.status_code == 200
        assert resp.json()["applied"] == [BETONPUMPE]
        beton = _beton(pipeline)
        assert beton.origin is PriceOrigin.SUPPLIER_QUOTE
        assert beton.unit_price == Decimal("185.00")

        # deleting again is a 404 (nothing active)
        again = client.delete(f"/api/v1/tenders/{pipeline.pipeline_id}/positions/{BETON}/override")
        assert again.status_code == 404

    def test_comments_thread_is_oldest_first_with_session_authors(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        pipeline, *_rest, client_for = _bootstrap_review_flow(
            db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
        )
        reviewer = _seed_user(db_session, bootstrap_org, email=REVIEWER)
        client = client_for(reviewer)

        url = f"/api/v1/tenders/{pipeline.pipeline_id}/positions/{BETON}/comments"
        first = client.post(url, json={"body": "Erster Hinweis"})
        assert first.status_code == 200, first.text
        assert first.json()["author"] == REVIEWER

        second_reviewer = _seed_user(db_session, bootstrap_org, email="anna@certus.example.com")
        second = client_for(second_reviewer).post(url, json={"body": "Zweiter Hinweis"})
        assert second.status_code == 200
        assert second.json()["author"] == "anna@certus.example.com"

        listed = client.get(url).json()["comments"]
        assert [c["body"] for c in listed] == ["Erster Hinweis", "Zweiter Hinweis"]
        assert [c["author"] for c in listed] == [REVIEWER, "anna@certus.example.com"]

        # comments live in the org-scoped append-only thread
        rows = db_session.scalars(
            select(PositionComment).where(PositionComment.org_id == uuid.UUID(bootstrap_org))
        ).all()
        assert len(rows) == 2

    def test_role_gating_estimator_403_anonymous_401(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        pipeline, *_rest, client_for = _bootstrap_review_flow(
            db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
        )
        estimator = _seed_user(
            db_session, bootstrap_org, email="est@certus.example.com", role=UserRole.ESTIMATOR
        )
        base = f"/api/v1/tenders/{pipeline.pipeline_id}/positions/{BETON}"

        assert (
            client_for(estimator).post(f"{base}/override", json={"unit_price": "1.00"}).status_code
            == 403
        )
        assert client_for(estimator).delete(f"{base}/override").status_code == 403
        assert client_for(estimator).post(f"{base}/comments", json={"body": "x"}).status_code == 403
        assert (
            client_for(None).post(f"{base}/override", json={"unit_price": "1.00"}).status_code
            == 401
        )
        assert client_for(None).get(f"{base}/comments").status_code == 401

        # the reviewer role passes and the admin role passes (role hierarchy)
        reviewer = _seed_user(db_session, bootstrap_org, email=REVIEWER)
        admin = _seed_user(
            db_session, bootstrap_org, email="admin@certus.example.com", role=UserRole.ADMIN
        )
        assert (
            client_for(reviewer).post(f"{base}/override", json={"unit_price": "1.00"}).status_code
            == 200
        )
        assert (
            client_for(admin).post(f"{base}/override", json={"unit_price": "2.00"}).status_code
            == 200
        )

    def test_cross_org_isolation_is_a_hard_404(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        pipeline, *_rest, client_for = _bootstrap_review_flow(
            db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
        )
        org_b = Organization(name="Org B", slug=f"org-b-{uuid.uuid4().hex[:8]}")
        db_session.add(org_b)
        db_session.commit()
        intruder = _seed_user(db_session, str(org_b.id), email="b@other-firma.example.com")
        client = client_for(intruder)
        base = f"/api/v1/tenders/{pipeline.pipeline_id}/positions/{BETON}"

        assert client.post(f"{base}/override", json={"unit_price": "1.00"}).status_code == 404
        assert client.delete(f"{base}/override").status_code == 404
        assert client.get(f"{base}/comments").status_code == 404
        assert client.post(f"{base}/comments", json={"body": "x"}).status_code == 404

        # and org A's override rows never leaked into org B's scope
        rows = db_session.scalars(
            select(PositionOverrideRow).where(PositionOverrideRow.org_id == org_b.id)
        ).all()
        assert rows == []

    def test_validation(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        pipeline, *_rest, client_for = _bootstrap_review_flow(
            db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
        )
        reviewer = _seed_user(db_session, bootstrap_org, email=REVIEWER)
        client = client_for(reviewer)
        base = f"/api/v1/tenders/{pipeline.pipeline_id}/positions/{BETON}"

        assert client.post(f"{base}/override", json={"unit_price": "0"}).status_code == 400
        assert client.post(f"{base}/override", json={"unit_price": "-5.00"}).status_code == 400
        assert client.post(f"{base}/override", json={"note": "kein Preis"}).status_code == 422
        # half-up quantization to the contract's 2 decimal places
        rounded = client.post(f"{base}/override", json={"unit_price": "100.005"})
        assert rounded.status_code == 200
        assert rounded.json()["unit_price"] == "100.01"
        assert _beton(pipeline).unit_price == Decimal("100.01")
        # unknown position on this tender
        assert (
            _post_override(client, pipeline.pipeline_id, position="99.99.99.99.99").status_code
            == 404
        )
        # oversized position number
        assert (
            client.post(
                f"/api/v1/tenders/{pipeline.pipeline_id}/positions/{'9' * 65}/override",
                json={"unit_price": "1.00"},
            ).status_code
            == 422
        )
        # empty comment body
        assert client.post(f"{base}/comments", json={"body": ""}).status_code == 422

    def test_wrong_stage_is_409_and_nothing_persists(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        pipeline, *_rest, client_for = _bootstrap_review_flow(
            db_session,
            db_session_factory,
            sync_session_factory,
            bootstrap_org,
            tmp_path,
            reconciled=False,
        )
        reviewer = _seed_user(db_session, bootstrap_org, email=REVIEWER)
        client = client_for(reviewer)

        resp = _post_override(client, pipeline.pipeline_id)
        assert resp.status_code == 409
        assert "reconciled" in resp.json()["detail"]

        # the rolled-back request leaves no override row behind
        rows = db_session.scalars(
            select(PositionOverrideRow).where(
                PositionOverrideRow.org_id == uuid.UUID(bootstrap_org)
            )
        ).all()
        assert rows == []

    def test_identical_repost_writes_no_duplicate_event_or_audit(
        self, db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
    ):
        """F6: a byte-identical override re-POST (same price, note, reviewer)
        writes NO new D11 event and NO new audit row - the same unchanged
        gate as the confirm endpoint, so double-clicks cannot inflate the
        calibration trail. A CHANGED re-POST is a new decision."""
        pipeline, *_rest, client_for = _bootstrap_review_flow(
            db_session, db_session_factory, sync_session_factory, bootstrap_org, tmp_path
        )
        reviewer = _seed_user(db_session, bootstrap_org, email=REVIEWER)
        client = client_for(reviewer)

        assert _post_override(client, pipeline.pipeline_id).status_code == 200
        events = db_session.scalars(
            select(PricingEvent).where(
                PricingEvent.org_id == uuid.UUID(bootstrap_org),
                PricingEvent.event_type == PricingEventType.EDIT.value,
            )
        ).all()
        audits = db_session.scalars(
            select(AuditLog).where(
                AuditLog.org_id == uuid.UUID(bootstrap_org),
                AuditLog.event == AuditEvent.HUMAN_OVERRIDE,
            )
        ).all()
        assert len(events) == 1
        assert len(audits) == 1

        # byte-identical re-POST: apply still runs (idempotent), but no new
        # event/audit rows
        assert _post_override(client, pipeline.pipeline_id).status_code == 200
        assert (
            len(
                db_session.scalars(
                    select(PricingEvent).where(
                        PricingEvent.org_id == uuid.UUID(bootstrap_org),
                        PricingEvent.event_type == PricingEventType.EDIT.value,
                    )
                ).all()
            )
            == 1
        )
        assert (
            len(
                db_session.scalars(
                    select(AuditLog).where(
                        AuditLog.org_id == uuid.UUID(bootstrap_org),
                        AuditLog.event == AuditEvent.HUMAN_OVERRIDE,
                    )
                ).all()
            )
            == 1
        )

        # a changed price is a new decision: new event + audit row
        changed = _post_override(client, pipeline.pipeline_id, unit_price="210.00")
        assert changed.status_code == 200
        assert (
            len(
                db_session.scalars(
                    select(PricingEvent).where(
                        PricingEvent.org_id == uuid.UUID(bootstrap_org),
                        PricingEvent.event_type == PricingEventType.EDIT.value,
                    )
                ).all()
            )
            == 2
        )
        assert (
            len(
                db_session.scalars(
                    select(AuditLog).where(
                        AuditLog.org_id == uuid.UUID(bootstrap_org),
                        AuditLog.event == AuditEvent.HUMAN_OVERRIDE,
                    )
                ).all()
            )
            == 2
        )
        assert _beton(pipeline).unit_price == Decimal("210.00")

    def test_override_survives_gate_rerun_through_the_real_app(self, make_app, db_session):
        """F8: end-to-end through the REAL app factory - upload, reconcile,
        override via the mounted router, then the T07 gate re-run from
        RECONCILED. The main.py hook re-applies the overrides BEFORE the gate,
        so the judged LV (and the review bundle afterwards) carries the manual
        price, and the flow never breaks (no 409/500 from the hook)."""
        from tests.test_t10_orchestrator import REPLY_TEXT
        from tests.test_vault_fills_api import _suppliers_json

        client = make_app(jwt_secret="override-e2e-secret-0123456789abcdef", require_auth=True)
        # self-service registration: fresh org + admin owner (role admin passes
        # the reviewer gate on the mounted positions router)
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "name": "Kim",
                "email": "kim@musterbau.example.com",
                "password": "Passwort-2026!",
            },
        )
        assert reg.status_code == 201, reg.text

        upload = client.post(
            "/api/v1/tenders/upload",
            json={"xml": ONLV.read_text(encoding="utf-8"), "source_document_id": "doc_onlv_001"},
        )
        assert upload.status_code == 200, upload.text
        pipe_id = upload.json()["pipeline_id"]

        dispatch = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={"suppliers": _suppliers_json(), "replies": []},
        )
        assert dispatch.status_code == 200, dispatch.text
        request_ids = dispatch.json()["request_ids"]

        reconciled = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={
                "suppliers": _suppliers_json(),
                "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in request_ids],
                "gate": False,
            },
        )
        assert reconciled.status_code == 200, reconciled.text
        assert reconciled.json()["stage"] == "reconciled"

        override = client.post(
            f"/api/v1/tenders/{pipe_id}/positions/{BETON}/override",
            json={"unit_price": "200.00", "note": "Pilotkorrektur"},
        )
        assert override.status_code == 200, override.text
        assert override.json()["applied"] == [BETON]

        # the T07 gate re-run from RECONCILED goes through the main.py hook:
        # overrides re-apply before the gate judges the LV
        gate = client.post(f"/api/v1/pipelines/{pipe_id}/run", json={"gate": True})
        assert gate.status_code == 200, gate.text
        assert gate.json()["stage"] == "compliance_checked"

        review = client.get(f"/api/v1/tenders/{pipe_id}/review")
        assert review.status_code == 200, review.text
        positions = {p["position_number"]: p for p in review.json()["priced_lv"]["positions"]}
        assert positions[BETON]["origin"] == "manual"
        assert Decimal(str(positions[BETON]["unit_price"])) == Decimal("200.00")
        assert positions[BETON]["reviewed_by"] == "kim@musterbau.example.com"
