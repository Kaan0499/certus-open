"""German-market LV knowledge (DE pilot) — R21 ancillary-cost visibility tests.

DIN 18299 / VOB/B paraphrased knowledge encoded in
``domains/construction/compliance/knowledge_vob_de.py`` and registered in
the T07 rulebook as R21 (DE-only).

DB-free: pure contract models + deterministic rule functions only — no db
fixtures, no network, no LLM. Safety invariants under test: R21 emits INFO
only, never changes the export gate, and encodes NO pricing semantics — the
Neben-/Sonderkosten semantics (implied-by-reference per DIN 18299 vs
surcharge) stay open because contracts differ.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from domains.construction.compliance import (
    RULE_CODES,
    RULE_MARKETS,
    RULEBOOK,
    run_rulebook,
)
from domains.construction.compliance.knowledge_vob_de import (
    ANCILLARY_COST_INDICATORS,
    SOURCES,
    _r21,
)
from domains.construction.compliance.rulebook import R21
from spec.contracts.compliance import RuleDomain, Severity
from spec.contracts.priced import (
    Preisspiegel,
    PreisspiegelCell,
    PreisspiegelRow,
    PricedLV,
    PricedPosition,
    PriceOrigin,
)
from spec.contracts.supplier import SupplierQuote
from spec.contracts.tender import ItemType, Position, StructuredTender

NEUTRAL_KURZTEXT = "Neubau BetonwandMontage"

#: Musterbau anchor wording. The frozen Kurztext contract caps kurztext at
#: 60 chars, so the full 61-char phrase rides in the langtext — the real
#: DE-LV shape (short stichwort, detail in langtext).
ANCHOR_KURZTEXT = "Entsorgung bei Fenstereinbau"
ANCHOR_LANGTEXT = "Entsorgung anfallenden Altmaterials/Klebers bei Fenstereinbau"


# ---------------------------------------------------------------------------
# Helpers (self-contained; mirrors the test_compliance_waste_knowledge
# conventions)
# ---------------------------------------------------------------------------


def _pos(
    kurztext: str = NEUTRAL_KURZTEXT,
    langtext: str | None = None,
    quantity: str = "10.000",
    unit: str = "m2",
    ordinal: str = "01",
    item_type: ItemType = ItemType.GRUNDPOSITION,
) -> Position:
    kwargs: dict[str, object] = {
        "hauptgruppe": "01",
        "obergruppe": "01",
        "leistungsgruppe": "01",
        "unterleistungsgruppe": "01",
        "ordinal": ordinal,
        "kurztext": kurztext,
        "quantity": Decimal(quantity),
        "unit": unit,
        "item_type": item_type,
    }
    if langtext is not None:
        kwargs["langtext"] = langtext
    return Position(**kwargs)  # type: ignore[arg-type]


def _tender(positions: list[Position]) -> StructuredTender:
    return StructuredTender(
        title="DE-LV Wissen Testprojekt",
        source_document_id="src_vob_de_001",
        positions=positions,
    )


def _plv(tender: StructuredTender) -> PricedLV:
    pps = [
        PricedPosition(
            position_number=p.position_number,
            kurztext=p.kurztext,
            quantity=p.quantity,
            unit=p.unit,
            unit_price=Decimal("25.00"),
            origin=PriceOrigin.HISTORICAL,
            reviewed_by="estimator@certus.example.com",
        )
        for p in tender.positions
    ]
    return PricedLV(
        tender_id=tender.tender_id,
        source_document_id=tender.source_document_id,
        positions=pps,
    )


def _rule_violations(tender: StructuredTender) -> list[object]:
    """Run R21 directly with the exact rulebook signature (plv unused)."""
    return _r21(  # type: ignore[operator]
        None,  # type: ignore[arg-type]
        tender=tender,
        unpriced_ids=None,
        preisspiegel=None,
        quotes=None,
        now=None,
    )


# ---------------------------------------------------------------------------
# R21 — ancillary-cost visibility (the Musterbau anchor case)
# ---------------------------------------------------------------------------


class TestR21AncillaryCostVisibility:
    def test_musterbau_anchor_fires_exactly_one_info(self):
        tender = _tender([_pos(ANCHOR_KURZTEXT, langtext=ANCHOR_LANGTEXT)])
        violations = list(_rule_violations(tender))
        assert len(violations) == 1
        v = violations[0]
        assert v.code == R21
        assert v.severity is Severity.INFO
        assert v.domain is RuleDomain.COMPLETENESS
        assert v.position_number == "01.01.01.01.01"
        assert "nebenkostenrelevant" in v.message
        assert "Neben-/Sonderkosten" in v.message
        assert "DIN 18299" in v.rule_reference

    def test_message_marks_semantics_as_pending_client_confirmation(self):
        tender = _tender([_pos(ANCHOR_KURZTEXT, langtext=ANCHOR_LANGTEXT)])
        v = _rule_violations(tender)[0]
        # loose substrings: the pricing semantics must read as an OPEN
        # question, never as a decision.
        assert "offen" in v.message
        assert "Kunden" in v.message
        assert "offen" in v.remediation
        assert "Kunden" in v.remediation
        assert v.expected is not None and "Menschen" in v.expected

    def test_plain_construction_position_does_not_fire(self):
        tender = _tender([_pos("Sturz Beton")])
        assert _rule_violations(tender) == []

    @pytest.mark.parametrize(
        "kurztext",
        [
            "Stahlbeton C25/30 liefern und einbauen",
            "Innentuer BLatt n. Angaben liefern und einbauen",
            "Betonpumpenzuschlag",
            "Pauschal fuer Gehwegpflaster",
        ],
    )
    def test_ordinary_lv_wording_does_not_fire(self, kurztext: str):
        tender = _tender([_pos(kurztext)])
        assert _rule_violations(tender) == [], kurztext

    def test_langtext_indicator_fires_with_langtext_field_path(self):
        tender = _tender(
            [_pos("Fenstereinbau Zarge", langtext="inkl. Entsorgung des Altmaterials")]
        )
        violations = _rule_violations(tender)
        assert len(violations) == 1
        assert violations[0].field_path.endswith(".langtext")

    def test_multiple_indicators_on_one_position_dedup_to_one_violation(self):
        # The anchor langtext carries THREE indicators (Entsorgung,
        # anfallend, Altmaterial) — still exactly ONE violation per position.
        tender = _tender([_pos(ANCHOR_KURZTEXT, langtext=ANCHOR_LANGTEXT)])
        assert len(_rule_violations(tender)) == 1

    def test_several_positions_each_get_exactly_one(self):
        tender = _tender(
            [
                _pos("Restmüll Container stellen"),
                _pos("Sondermüll abfahren", ordinal="02"),
                _pos("Stahlbeton C25/30", ordinal="03"),
            ]
        )
        violations = list(_rule_violations(tender))
        assert len(violations) == 2
        assert {v.position_number for v in violations} == {
            "01.01.01.01.01",
            "01.01.01.01.02",
        }

    def test_umlaute_normalise_to_indicator_stems(self):
        tender = _tender([_pos("Kleingeräte Restmüll liefern und entsorgen")])
        v = _rule_violations(tender)[0]
        assert v.code == R21
        assert "Restmüll" in v.message

    def test_idempotent_on_rerun(self):
        tender = _tender(
            [
                _pos(ANCHOR_KURZTEXT, langtext=ANCHOR_LANGTEXT),
                _pos("Kleinmaterial pauschal", ordinal="02"),
            ]
        )
        first = _rule_violations(tender)
        second = _rule_violations(tender)
        assert [(v.code, v.position_number) for v in first] == [
            (v.code, v.position_number) for v in second
        ]

    def test_rule_does_not_mutate_tender(self):
        tender = _tender([_pos(ANCHOR_KURZTEXT, langtext=ANCHOR_LANGTEXT)])
        before = tender.model_copy(deep=True)
        _rule_violations(tender)
        assert tender == before


# ---------------------------------------------------------------------------
# High-precision word-boundary discipline
# ---------------------------------------------------------------------------


class TestIndicatorPrecision:
    def test_suffix_compound_fires(self):
        # "Entsorgungskosten" continues the stem: a leading word boundary
        # is anchored, German inflection is allowed to continue.
        tender = _tender([_pos("Entsorgungskosten pauschal abgerechnet")])
        assert len(_rule_violations(tender)) == 1

    def test_prefix_compound_does_not_fire(self):
        # Precision choice: "Abfallentsorgung" does NOT put the stem at a
        # word start — conservative on purpose, recall is not the goal.
        tender = _tender([_pos("Abfallentsorgung Bauschutt")])
        assert _rule_violations(tender) == []

    def test_bare_work_material_does_not_fire(self):
        # "Kleber" (adhesive) is normal work material; only Altkleber
        # (removal of old adhesive) is ancillary-cost-adjacent.
        tender = _tender([_pos("Fensterkleber auftragen")])
        assert _rule_violations(tender) == []

    def test_generic_surcharge_wording_does_not_fire(self):
        # Zuschlag/Pauschale are far too generic for ancillary-cost
        # visibility — they must not fire on their own.
        for kt in ("Betonpumpenzuschlag", "Pauschalposition Restbetrag"):
            tender = _tender([_pos(kt)])
            assert _rule_violations(tender) == [], kt


# ---------------------------------------------------------------------------
# Safety: registration + gate unchanged
# ---------------------------------------------------------------------------


class TestGateSafety:
    def test_multiple_r21_violations_never_block_export(self):
        tender = _tender(
            [
                _pos(ANCHOR_KURZTEXT, langtext=ANCHOR_LANGTEXT),
                _pos("Kleinmaterial pauschal", ordinal="02"),
                _pos("Altmaterialcontainer stellen", ordinal="03"),
            ]
        )
        report = run_rulebook(_plv(tender), tender=tender, market="de")
        r21 = [v for v in report.violations if v.code == R21]
        assert len(r21) == 3
        assert all(v.severity is Severity.INFO for v in r21)
        assert not any(v.severity is Severity.KO for v in report.violations)
        assert report.export_blocked is False
        report.assert_exportable()  # must not raise

    def test_rule_registered_and_market_tagged(self):
        assert R21 in RULE_CODES
        assert R21 in RULEBOOK
        assert RULEBOOK[R21][0] is RuleDomain.COMPLETENESS
        assert RULE_MARKETS[R21] == "de"

    def test_run_rulebook_integration_full_inputs(self):
        # Full optional inputs (preisspiegel + quotes + unpriced + now),
        # mirroring the T07 full-inputs convention — R21 must evaluate.
        p1 = _pos(ANCHOR_KURZTEXT, langtext=ANCHOR_LANGTEXT)
        p2 = _pos("Reservefenster", ordinal="02", unit="Stk", item_type=ItemType.EVENTUALPOSITION)
        tender = _tender([p1, p2])
        ps = Preisspiegel(
            tender_id=tender.tender_id,
            rows=[
                PreisspiegelRow(
                    position_number=p1.position_number,
                    quantity=p1.quantity,
                    unit=p1.unit,
                    cells=[
                        PreisspiegelCell(
                            supplier_id="s1",
                            quote_id="q1",
                            unit_price=Decimal("100.00"),
                        )
                    ],
                    selected_supplier_id="s1",
                )
            ],
        )
        now = datetime(2026, 1, 1, tzinfo=UTC)
        q = SupplierQuote(
            request_id="req1",
            token="x" * 32,
            tender_id=tender.tender_id,
            package_id="pkg1",
            supplier_id="sup1",
            received_at=now,
            valid_until=datetime(2027, 1, 1, tzinfo=UTC),
            source_document_id="src",
            source_format="onlv",
            lines=[],
        )
        pp1 = PricedPosition(
            position_number=p1.position_number,
            kurztext=p1.kurztext,
            quantity=p1.quantity,
            unit=p1.unit,
            unit_price=Decimal("100.00"),
            origin=PriceOrigin.HISTORICAL,
            reviewed_by="estimator@certus.example.com",
        )
        plv = PricedLV(
            tender_id=tender.tender_id,
            source_document_id=tender.source_document_id,
            positions=[pp1],
        )
        report = run_rulebook(
            plv,
            tender=tender,
            preisspiegel=ps,
            quotes=[q],
            unpriced_ids=[p2.position_number],
            market="de",
        )
        assert R21 in report.rules_run
        r21 = [v for v in report.violations if v.code == R21]
        assert len(r21) == 1
        assert r21[0].position_number == p1.position_number


class TestMarketScope:
    """R21 is DE-only — AT tenants (and the 'at' default) skip it."""

    def _anchor_tender(self) -> StructuredTender:
        return _tender([_pos(ANCHOR_KURZTEXT, langtext=ANCHOR_LANGTEXT)])

    def test_de_market_evaluates_r21(self):
        tender = self._anchor_tender()
        report = run_rulebook(_plv(tender), tender=tender, market="de")
        assert R21 in report.rules_run
        assert any(v.code == R21 for v in report.violations)

    def test_at_market_skips_r21(self):
        tender = self._anchor_tender()
        report = run_rulebook(_plv(tender), tender=tender, market="at")
        assert R21 not in report.rules_run
        assert not any(v.code == R21 for v in report.violations)
        # R21 stays registered in the catalog — scoped out, not removed.
        assert R21 in RULEBOOK
        assert RULE_MARKETS[R21] == "de"

    def test_default_market_is_at(self):
        tender = self._anchor_tender()
        report = run_rulebook(_plv(tender), tender=tender)
        assert R21 not in report.rules_run
        assert not any(v.code == R21 for v in report.violations)

    def test_market_gating_never_adds_a_ko(self):
        tender = self._anchor_tender()
        for market in ("at", "de"):
            report = run_rulebook(_plv(tender), tender=tender, market=market)
            assert report.export_blocked is False, market


# ---------------------------------------------------------------------------
# Data-table + sources consistency
# ---------------------------------------------------------------------------


class TestDataTables:
    def test_indicators_are_normalised_lowercase_stems(self):
        for key in ANCILLARY_COST_INDICATORS:
            assert key == key.lower()
            assert key.isascii(), key  # umlauts transliterated
            assert " " not in key

    def test_indicator_displays_non_empty(self):
        assert all(display.strip() for display in ANCILLARY_COST_INDICATORS.values())

    def test_core_indicators_present(self):
        for stem in (
            "entsorgung",
            "altmaterial",
            "anfallend",
            "kleinmaterial",
            "restmuell",
            "sondermuell",
            "altkleber",
            "nebenkosten",
            "sonderkosten",
        ):
            assert stem in ANCILLARY_COST_INDICATORS, stem

    def test_no_overbroad_stems(self):
        # Bare work material / generic surcharge words must stay OUT of the
        # table — they would fire on ordinary positions.
        for overbroad in ("kleber", "abfall", "container", "zuschlag", "muell"):
            assert overbroad not in ANCILLARY_COST_INDICATORS

    def test_sources_cite_standards_and_licensing_state(self):
        joined = " ".join(SOURCES)
        for term in ("DIN 18299", "VOB/B (DIN 1961)", "PARAPHRASE"):
            assert term in joined, term
        assert any("Normtext" in s for s in SOURCES)
