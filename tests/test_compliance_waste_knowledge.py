"""Wave 3a — Waste-Knowledge compliance rules (R15–R18) tests.

EBV / AltholzV / DepV / LAGA-AVV disposal-regulation knowledge encoded in
``domains/construction/compliance/knowledge_de_at.py`` and registered in the
T07 rulebook.

DB-free: pure contract models + deterministic rule functions only — no db
fixtures, no network, no LLM. Safety invariant under test: these rules emit
WARNING/INFO only and NEVER change the export gate.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from domains.construction.compliance import RULE_CODES, RULEBOOK, run_rulebook
from domains.construction.compliance.knowledge_de_at import (
    ALTHOLZ_CATEGORIES,
    ALTHOLZ_CATEGORY_ALIASES,
    ALTHOLZ_SONDERABFALL,
    AVV_CHAPTER_17,
    AVV_WASTE_CODES,
    DEPONIEKLASSEN,
    LAGA_M20_CLASSES,
    SOURCES,
    WASTE_KNOWLEDGE_RULES,
)
from domains.construction.compliance.rulebook import (
    R7,
    R8,
    R9,
    R13,
    R15,
    R16,
    R17,
    R18,
    R21,
)
from spec.contracts.compliance import Severity
from spec.contracts.priced import PricedLV, PricedPosition, PriceOrigin
from spec.contracts.tender import ItemType, Position, StructuredTender

NEUTRAL_KURZTEXT = "Neubau BetonwandMontage"

# ---------------------------------------------------------------------------
# Helpers (self-contained; mirrors the test_t07_compliance conventions)
# ---------------------------------------------------------------------------


def _pos(
    kurztext: str = NEUTRAL_KURZTEXT,
    langtext: str | None = None,
    quantity: str = "10.000",
    unit: str = "m3",
    ordinal: str = "01",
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
        "item_type": ItemType.GRUNDPOSITION,
    }
    if langtext is not None:
        kwargs["langtext"] = langtext
    return Position(**kwargs)  # type: ignore[arg-type]


def _tender(positions: list[Position]) -> StructuredTender:
    return StructuredTender(
        title="Waste-Knowledge Testprojekt",
        source_document_id="src_waste_001",
        positions=positions,
    )


def _rule_violations(rule: object, tender: StructuredTender) -> list[object]:
    """Run one rule function with the exact rulebook signature (plv unused)."""
    return rule(  # type: ignore[operator]
        None,  # type: ignore[arg-type]
        tender=tender,
        unpriced_ids=None,
        preisspiegel=None,
        quotes=None,
        now=None,
    )


# ---------------------------------------------------------------------------
# R15 — LAGA M20 / AVV waste code
# ---------------------------------------------------------------------------


class TestR15LagaAvv:
    def test_disposal_position_without_avv_code_fires_info(self):
        tender = _tender([_pos("Abbruch Betonwand inkl. Entsorgung")])
        violations = list(_rule_violations(WASTE_KNOWLEDGE_RULES[0], tender))
        assert len(violations) == 1
        v = violations[0]
        assert v.code == R15
        assert v.severity is Severity.INFO
        assert "AVV" in v.message
        assert v.position_number == "01.01.01.01.01"

    def test_neubau_position_does_not_fire(self):
        tender = _tender(
            [_pos(NEUTRAL_KURZTEXT), _pos("Neubau Gipskartonwand beplanken", ordinal="02")]
        )
        assert _rule_violations(WASTE_KNOWLEDGE_RULES[0], tender) == []

    def test_full_avv_code_suppresses(self):
        tender = _tender([_pos("Rückbau Betonabbruch (AVV 17 01 01)")])
        assert _rule_violations(WASTE_KNOWLEDGE_RULES[0], tender) == []

    def test_compact_and_dashed_avv_notations_suppress(self):
        for kt in ("Entsorgung Bauschutt 170109", "Demontage Bitumen 17-03-02"):
            tender = _tender([_pos(kt)])
            assert _rule_violations(WASTE_KNOWLEDGE_RULES[0], tender) == [], kt

    def test_langtext_is_scanned_too(self):
        tender = _tender([_pos("Erdarbeiten Baugrube", langtext="inkl. Entsorgung des Aushubs")])
        violations = _rule_violations(WASTE_KNOWLEDGE_RULES[0], tender)
        assert len(violations) == 1
        assert violations[0].field_path.endswith(".langtext")

    def test_message_hints_plausible_chapter(self):
        tender = _tender([_pos("Bodenaushub abfahren")])
        v = _rule_violations(WASTE_KNOWLEDGE_RULES[0], tender)[0]
        assert "17 05" in v.message  # Boden (einschließlich Aushub ...)


# ---------------------------------------------------------------------------
# R16 — AltholzV categories
# ---------------------------------------------------------------------------


class TestR16Altholz:
    def test_altholz_without_category_warns(self):
        tender = _tender([_pos("Ausbau Altholzfenster")])
        violations = _rule_violations(WASTE_KNOWLEDGE_RULES[1], tender)
        assert len(violations) == 1
        v = violations[0]
        assert v.code == R16
        assert v.severity is Severity.WARNING
        assert "Altholzkategorie" in v.message

    def test_neutral_wood_position_does_not_fire(self):
        tender = _tender([_pos("Neubau Holzfenster Montage")])
        assert _rule_violations(WASTE_KNOWLEDGE_RULES[1], tender) == []

    def test_category_assigned_suppresses(self):
        tender = _tender([_pos("Altholz Abbruchholz Kategorie A II abführen")])
        assert _rule_violations(WASTE_KNOWLEDGE_RULES[1], tender) == []

    def test_shorthand_a_v_counts_as_assigned(self):
        # "A V" is the common industry shorthand for PCB-Altholz.
        tender = _tender([_pos("PCB-Altholz Abfuhr Kategorie A V")])
        assert _rule_violations(WASTE_KNOWLEDGE_RULES[1], tender) == []

    def test_hazardous_wood_gets_a_iv_pcbsonderabfall_wording(self):
        tender = _tender([_pos("Altholz mit Holzschutzmittel belastet abführen")])
        violations = _rule_violations(WASTE_KNOWLEDGE_RULES[1], tender)
        assert len(violations) == 1
        v = violations[0]
        assert v.severity is Severity.WARNING  # higher visibility wording, never KO
        assert "A IV" in v.message
        assert "Sonderabfall" in v.message
        assert "17 02 04*" in v.message


# ---------------------------------------------------------------------------
# R17 — DepV Deponieklassen
# ---------------------------------------------------------------------------


class TestR17DepV:
    def test_disposal_without_dk_fires_info(self):
        tender = _tender([_pos("Entsorgung Bauschutt")])
        violations = _rule_violations(WASTE_KNOWLEDGE_RULES[2], tender)
        assert len(violations) == 1
        v = violations[0]
        assert v.code == R17
        assert v.severity is Severity.INFO
        assert "Deponieklasse" in v.message

    def test_neutral_position_does_not_fire(self):
        tender = _tender([_pos(NEUTRAL_KURZTEXT)])
        assert _rule_violations(WASTE_KNOWLEDGE_RULES[2], tender) == []

    def test_over_100t_without_dk_warns(self):
        tender = _tender([_pos("Abbruchmaterial abfahren", quantity="250.000", unit="t")])
        violations = _rule_violations(WASTE_KNOWLEDGE_RULES[2], tender)
        assert len(violations) == 1
        v = violations[0]
        assert v.severity is Severity.WARNING
        assert "250.000" in v.message

    def test_at_threshold_stays_info(self):
        # > 100 t warns; exactly 100.000 t stays INFO.
        tender = _tender([_pos("Abbruchmaterial abfahren", quantity="100.000", unit="t")])
        v = _rule_violations(WASTE_KNOWLEDGE_RULES[2], tender)[0]
        assert v.severity is Severity.INFO

    def test_non_tonne_unit_stays_info(self):
        tender = _tender([_pos("Abbruchmaterial abfahren", quantity="250.000", unit="m3")])
        v = _rule_violations(WASTE_KNOWLEDGE_RULES[2], tender)[0]
        assert v.severity is Severity.INFO

    def test_dk_token_suppresses(self):
        for kt in (
            "Entsorgung Bodenaushub DK 3",
            "Abbruchmassen Deponieklasse II",
            "Entsorgung Bitumen DK III",
        ):
            tender = _tender([_pos(kt)])
            assert _rule_violations(WASTE_KNOWLEDGE_RULES[2], tender) == [], kt


# ---------------------------------------------------------------------------
# R18 — EBV disposal proof
# ---------------------------------------------------------------------------


class TestR18Ebv:
    @pytest.mark.parametrize(
        "kurztext",
        [
            "Demontage asbesthaltiger Platten",
            "Abfuhr Sonderabfall Baustelle",
            "Entsorgung PCB-belasteter Dämmung",
            "Boden schwermetallbelastet abfahren",
            "Aushub kohlenwasserstoffbelastet entsorgen",
            "Entsorgung gefährlicher Abfälle",
        ],
    )
    def test_hazardous_keywords_warn(self, kurztext: str):
        tender = _tender([_pos(kurztext)])
        violations = _rule_violations(WASTE_KNOWLEDGE_RULES[3], tender)
        assert len(violations) == 1
        v = violations[0]
        assert v.code == R18
        assert v.severity is Severity.WARNING
        assert "Entsorgungsnachweis" in v.message
        assert "EBV" in v.message

    def test_neutral_position_does_not_fire(self):
        tender = _tender([_pos(NEUTRAL_KURZTEXT), _pos("Neubau Pflaster verlegen", ordinal="02")])
        assert _rule_violations(WASTE_KNOWLEDGE_RULES[3], tender) == []


# ---------------------------------------------------------------------------
# Safety: registration + gate unchanged
# ---------------------------------------------------------------------------


class TestGateSafety:
    def _plv(self, tender: StructuredTender) -> PricedLV:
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

    def test_no_ko_ever_on_hazardous_disposal_tender(self):
        tender = _tender(
            [
                _pos("Demontage asbesthaltiger Platten"),
                _pos(
                    "Abbruchmaterial 250.000 t abfahren", quantity="250.000", unit="t", ordinal="02"
                ),
                _pos("Ausbau Altholz mit Holzschutzmittel", ordinal="03"),
            ]
        )
        report = run_rulebook(self._plv(tender), tender=tender, market="de")
        waste = [v for v in report.violations if v.code.startswith("WASTE_")]
        assert waste, "waste rules must fire on this tender"
        assert all(v.severity in (Severity.WARNING, Severity.INFO) for v in waste)
        assert not any(v.severity is Severity.KO for v in report.violations)
        assert report.export_blocked is False
        report.assert_exportable()  # must not raise

    def test_rules_registered_and_always_evaluated(self):
        tender = _tender([_pos(NEUTRAL_KURZTEXT)])
        report = run_rulebook(self._plv(tender), tender=tender, market="de")
        for code in (R15, R16, R17, R18):
            assert code in report.rules_run
        # R8 runs via compare_round_trip; R7/R9/R13 need preisspiegel/quotes.
        expected = set(RULE_CODES) - {R8, R7, R9, R13}
        assert set(report.rules_run) == expected
        assert not any(v.code.startswith("WASTE_") for v in report.violations)

    def test_full_run_emits_expected_waste_codes(self):
        tender = _tender([_pos("Demontage asbesthaltiger Platten inkl. Entsorgung")])
        report = run_rulebook(self._plv(tender), tender=tender, market="de")
        codes = {v.code for v in report.violations if v.code.startswith("WASTE_")}
        assert codes == {R15, R17, R18}  # no wood => no R16


class TestMarketScope:
    """P1c: R15-R18 are DE-only — AT tenants (and the "at" default) skip them."""

    def _plv(self, tender: StructuredTender) -> PricedLV:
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

    def _disposal_tender(self) -> StructuredTender:
        return _tender([_pos("Demontage asbesthaltiger Platten inkl. Entsorgung")])

    def test_de_market_evaluates_waste_rules(self):
        tender = self._disposal_tender()
        report = run_rulebook(self._plv(tender), tender=tender, market="de")
        for code in (R15, R16, R17, R18):
            assert code in report.rules_run
        waste_codes = {v.code for v in report.violations if v.code.startswith("WASTE_")}
        assert waste_codes, "DE run must emit waste violations on a disposal tender"

    def test_at_market_skips_waste_rules(self):
        tender = self._disposal_tender()
        report = run_rulebook(self._plv(tender), tender=tender, market="at")
        for code in (R15, R16, R17, R18):
            assert code not in report.rules_run
        assert not any(v.code.startswith("WASTE_") for v in report.violations)
        # R15-R18 still registered in the catalog — scoped out, not removed.
        for code in (R15, R16, R17, R18):
            assert code in RULEBOOK

    def test_default_market_is_at(self):
        tender = self._disposal_tender()
        report = run_rulebook(self._plv(tender), tender=tender)
        for code in (R15, R16, R17, R18):
            assert code not in report.rules_run
        assert not any(v.code.startswith("WASTE_") for v in report.violations)

    def test_unmarked_rules_run_for_every_market(self):
        tender = self._disposal_tender()
        at = run_rulebook(self._plv(tender), tender=tender, market="at")
        de = run_rulebook(self._plv(tender), tender=tender, market="de")
        # R8 runs via compare_round_trip; R7/R9/R13 are input-gated, not
        # market-gated (this run passes no preisspiegel/quotes). R15-R18 and
        # R21 are market-marked (DE-only) and therefore not "unmarked".
        unmarked = set(RULE_CODES) - {R15, R16, R17, R18, R21} - {R8, R7, R9, R13}
        for code in unmarked:
            assert code in at.rules_run
            assert code in de.rules_run


class TestPurity:
    def test_rules_do_not_mutate_tender(self):
        tender = _tender(
            [
                _pos("Entsorgung Altholz A II"),
                _pos("Abbruch Beton", ordinal="02"),
            ]
        )
        before = tender.model_copy(deep=True)
        for rule in WASTE_KNOWLEDGE_RULES:
            _rule_violations(rule, tender)
        assert tender == before


# ---------------------------------------------------------------------------
# Data-table consistency
# ---------------------------------------------------------------------------


class TestDataTables:
    def test_altholz_categories_complete(self):
        # Statute set: A I–A IV plus PCB-Altholz as a SEPARATE category (5 entries).
        assert set(ALTHOLZ_CATEGORIES) == {"A I", "A II", "A III", "A IV", "PCB-Altholz"}
        assert ALTHOLZ_CATEGORY_ALIASES == {"A V": "PCB-Altholz"}
        assert frozenset({"A IV", "PCB-Altholz"}) == ALTHOLZ_SONDERABFALL
        assert all(label.strip() for label in ALTHOLZ_CATEGORIES.values())

    def test_deponieklassen_dk_0_to_dk_5_complete(self):
        assert set(DEPONIEKLASSEN) == {"DK 0", "DK 1", "DK 2", "DK 3", "DK 4", "DK 5"}
        assert "Sonderabfälle" in DEPONIEKLASSEN["DK 5"]

    def test_avv_chapter_17_complete(self):
        assert set(AVV_CHAPTER_17) == {f"17 0{i}" for i in range(1, 10)}

    def test_avv_codes_consistent_with_chapters(self):
        for code in AVV_WASTE_CODES:
            compact = code.rstrip("*").replace(" ", "")
            chapter = f"{compact[:2]} {compact[2:4]}"
            assert chapter in AVV_CHAPTER_17, code
            assert len(compact) == 6, code  # 17 xx xx shape

    def test_hazardous_avv_codes_are_starred(self):
        assert "17 02 04*" in AVV_WASTE_CODES
        assert "17 06 01*" in AVV_WASTE_CODES
        assert AVV_WASTE_CODES["17 05 04"].endswith("17 05 01*")  # non-hazardous exclusion

    def test_laga_m20_classes_match_corpus(self):
        assert set(LAGA_M20_CLASSES) == {"Z0", "Z0*", "Z1", "Z1.1", "Z1.2", "Z2"}

    def test_sources_cite_every_regulation(self):
        joined = " ".join(SOURCES)
        for term in ("EBV", "AltholzV", "DepV", "LAGA", "AVV"):
            assert term in joined
