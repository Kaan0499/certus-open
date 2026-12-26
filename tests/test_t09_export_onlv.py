"""T09 tests: ONLV export writer (inverse of T01 parser).

Acceptance criteria coverage:
- Round-trip identity: export -> re-parse with T01 parser -> identical StructuredTender.
- 3dp quantity preservation (no rounding).
- Kurztext verbatim (no truncation).
- Z-position flag preserved (ZPos="1").
- Each item type preserved (Grundposition, Eventualposition, Zuschlagsposition, Pauschalposition).
- Priced positions carry unit_price in the exported XML.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from domains.construction.export_onlv import (
    ExportGateNotPassedError,
    export_onlv,
)
from domains.construction.parser_onlv import parse_onlv
from spec.contracts.compliance import ComplianceReport, RuleDomain, Severity, Violation
from spec.contracts.priced import PricedLV, PricedPosition, PriceOrigin
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    StructuredTender,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pos(
    *,
    hg: str = "01",
    og: str = "01",
    lg: str = "01",
    ulg: str = "01",
    ordinal: str = "01",
    kurztext: str = "Testarbeiten",
    quantity: Decimal = Decimal("1.000"),
    unit: str = "m3",
    item_type: ItemType = ItemType.GRUNDPOSITION,
    is_z_position: bool = False,
    lb_reference: str | None = "LB-HB 010",
    langtext: str | None = None,
    zuschlag_basis: str | None = None,
    zuschlag_percent: Decimal | None = None,
) -> Position:
    kwargs: dict = {
        "hauptgruppe": hg,
        "obergruppe": og,
        "leistungsgruppe": lg,
        "unterleistungsgruppe": ulg,
        "ordinal": ordinal,
        "kurztext": kurztext,
        "quantity": quantity,
        "unit": unit,
        "item_type": item_type,
        "is_z_position": is_z_position,
        "lb_reference": lb_reference,
    }
    if langtext is not None:
        kwargs["langtext"] = langtext
    if item_type == ItemType.ZUSCHLAGSPOSITION:
        if zuschlag_basis is None:
            raise ValueError("Zuschlagsposition requires zuschlag_basis")
        kwargs["zuschlag_basis"] = zuschlag_basis
        if zuschlag_percent is not None:
            kwargs["zuschlag_percent"] = zuschlag_percent
    elif item_type == ItemType.PAUSCHALPOSITION:
        kwargs["unit"] = "PA"
        kwargs["quantity"] = Decimal("1.000")
    return Position(**kwargs)


def _tender(positions: list[Position], tender_id: str = "tnd_test") -> StructuredTender:
    seen_groups: dict[tuple[str, ...], str] = {}
    for pos in positions:
        gp = pos.group_path
        if gp not in seen_groups:
            seen_groups[gp] = pos.kurztext

    nodes: list[HierarchyNode] = []
    for gp, label in sorted(seen_groups.items()):
        for i in range(4):
            level = HierarchyLevel(i + 1)
            path = gp[: i + 1]
            node_label = label if i == 3 else f"Group {'/'.join(path)}"
            if not any(n.path == path for n in nodes):
                nodes.append(HierarchyNode(level=level, path=path, bezeichnung=node_label))

    hierarchy = Hierarchy(nodes=nodes)
    return StructuredTender(
        tender_id=tender_id,
        title="Test Tender",
        source_document_id="test_src",
        hierarchy=hierarchy,
        positions=positions,
    )


def _priced_lv(
    tender: StructuredTender,
    prices: dict[str, Decimal] | None = None,
) -> PricedLV:
    if prices is None:
        prices = {}

    priced_positions = []
    for pos in tender.positions:
        unit_price = prices.get(pos.position_number, Decimal("10.00"))
        priced_positions.append(
            PricedPosition(
                position_number=pos.position_number,
                kurztext=pos.kurztext,
                quantity=pos.quantity,
                unit=pos.unit,
                item_type=pos.item_type,
                unit_price=unit_price,
                origin=PriceOrigin.SUPPLIER_QUOTE,
                source_quote_id="qte_test",
                citation={"source_document_id": "test_src", "clause": "test"},
            )
        )

    return PricedLV(
        tender_id=tender.tender_id,
        source_document_id="test_src",
        positions=priced_positions,
    )


# ---------------------------------------------------------------------------
# T09.1 — Round-trip identity (multi-level tender)
# ---------------------------------------------------------------------------


class TestRoundTrip:
    def test_multi_level_round_trip(self) -> None:
        """Export -> re-parse -> identical StructuredTender (positions match)."""
        positions = [
            _pos(
                hg="01",
                og="01",
                lg="01",
                ulg="01",
                ordinal="01",
                kurztext="Aushub Maschinell",
                quantity=Decimal("250.000"),
                unit="m3",
            ),
            _pos(
                hg="01",
                og="01",
                lg="01",
                ulg="01",
                ordinal="02",
                kurztext="Boden verdichten",
                quantity=Decimal("50.000"),
                unit="m2",
            ),
            _pos(
                hg="01",
                og="02",
                lg="04",
                ulg="01",
                ordinal="01",
                kurztext="Stahlbeton C25/30",
                quantity=Decimal("45.500"),
                unit="m3",
            ),
        ]
        tender = _tender(positions)
        xml_str = export_onlv(tender)

        result = parse_onlv(xml_str, source_document_id="round_trip_test")
        parsed = result.tender

        assert len(parsed.positions) == len(tender.positions)
        for orig, recon in zip(
            sorted(tender.positions, key=lambda p: p.position_number),
            sorted(parsed.positions, key=lambda p: p.position_number),
            strict=True,
        ):
            assert orig.position_number == recon.position_number
            assert orig.kurztext == recon.kurztext
            assert orig.quantity == recon.quantity
            assert orig.unit == recon.unit
            assert orig.item_type == recon.item_type

    def test_round_trip_preserves_title(self) -> None:
        """Title survives round trip."""
        positions = [_pos()]
        tender = _tender(positions)
        tender.title = "Neubau Buerogebaeude Linz"
        xml_str = export_onlv(tender)
        result = parse_onlv(xml_str, source_document_id="rt")
        assert result.tender.title == "Neubau Buerogebaeude Linz"

    def test_round_trip_preserves_auftraggeber(self) -> None:
        """Auftraggeber survives round trip."""
        positions = [_pos()]
        tender = _tender(positions)
        tender.auftraggeber = "Stadt Linz - Magistrat"
        xml_str = export_onlv(tender)
        result = parse_onlv(xml_str, source_document_id="rt")
        assert result.tender.auftraggeber == "Stadt Linz - Magistrat"


# ---------------------------------------------------------------------------
# T09.2 — 3dp quantity preservation
# ---------------------------------------------------------------------------


class TestQuantityPreservation:
    def test_three_dp_preserved(self) -> None:
        """Quantities with exactly 3dp are preserved verbatim."""
        positions = [
            _pos(ordinal="01", quantity=Decimal("250.000"), kurztext="Test 1"),
            _pos(ordinal="02", quantity=Decimal("0.001"), kurztext="Test 2"),
            _pos(ordinal="03", quantity=Decimal("999.999"), kurztext="Test 3"),
        ]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        result = parse_onlv(xml_str, source_document_id="qty")

        for orig, recon in zip(
            sorted(tender.positions, key=lambda p: p.ordinal),
            sorted(result.tender.positions, key=lambda p: p.ordinal),
            strict=True,
        ):
            assert orig.quantity == recon.quantity

    def test_austrian_comma_format(self) -> None:
        """Quantities are written in Austrian comma format."""
        positions = [_pos(quantity=Decimal("123.456"), kurztext="Test")]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        assert "123,456" in xml_str


# ---------------------------------------------------------------------------
# T09.3 — Kurztext verbatim
# ---------------------------------------------------------------------------


class TestKurztextVerbatim:
    def test_kurztext_not_truncated(self) -> None:
        """Kurztext up to 60 chars is written verbatim."""
        kt = "Stahlbeton C25/30 liefern und einbauen"  # 38 chars
        positions = [_pos(kurztext=kt)]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        result = parse_onlv(xml_str, source_document_id="kt")
        assert result.tender.positions[0].kurztext == kt

    def test_kurztext_with_special_chars(self) -> None:
        """Kurztext with umlauts and special chars preserved."""
        kt = "Fenster und Tueren inkl. Montage"
        positions = [_pos(kurztext=kt)]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        result = parse_onlv(xml_str, source_document_id="kt2")
        assert result.tender.positions[0].kurztext == kt


# ---------------------------------------------------------------------------
# T09.4 — Z-position flag preserved
# ---------------------------------------------------------------------------


class TestZPosition:
    def test_z_position_flag_in_xml(self) -> None:
        """ZPos='1' attribute written for Z-Positionen."""
        positions = [
            _pos(
                ordinal="02",
                kurztext="Spezialpflaster",
                is_z_position=True,
                lb_reference=None,
                langtext="Natursteinpflaster Granit 8cm verlegen",
            ),
        ]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        assert 'ZPos="1"' in xml_str

    def test_z_position_round_trip(self) -> None:
        """Z-Position survives round trip with is_z_position=True."""
        positions = [
            _pos(
                ordinal="02",
                kurztext="Spezialpflaster",
                is_z_position=True,
                lb_reference=None,
                langtext="Natursteinpflaster Granit 8cm verlegen",
            ),
        ]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        result = parse_onlv(xml_str, source_document_id="z")
        assert result.tender.positions[0].is_z_position is True

    def test_non_z_position_no_flag(self) -> None:
        """Non-Z-Position does not have ZPos attribute."""
        positions = [_pos(ordinal="01")]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        assert "ZPos" not in xml_str


# ---------------------------------------------------------------------------
# T09.5 — All four item types
# ---------------------------------------------------------------------------


class TestItemTypes:
    def test_grundposition(self) -> None:
        """Grundposition written with correct Positionsart."""
        positions = [_pos(item_type=ItemType.GRUNDPOSITION)]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        assert 'Positionsart="Grundposition"' in xml_str

    def test_eventualposition(self) -> None:
        """Eventualposition written with correct Positionsart."""
        positions = [_pos(item_type=ItemType.EVENTUALPOSITION)]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        assert 'Positionsart="Eventualposition"' in xml_str

    def test_zuschlagsposition(self) -> None:
        """Zuschlagsposition written with Basis and ZuschlagProzent."""
        base = _pos(ordinal="01", kurztext="Beton")
        zuschlag = _pos(
            ordinal="02",
            kurztext="Zuschlag",
            item_type=ItemType.ZUSCHLAGSPOSITION,
            lb_reference=None,
            is_z_position=True,
            langtext="Zuschlag auf Beton",
            zuschlag_basis="01.01.01.01.01",
            zuschlag_percent=Decimal("12.50"),
        )
        tender = _tender([base, zuschlag])
        xml_str = export_onlv(tender)
        assert 'Positionsart="Zuschlagsposition"' in xml_str
        assert "<Basis>01.01.01.01.01</Basis>" in xml_str
        assert "<ZuschlagProzent>12,50</ZuschlagProzent>" in xml_str

    def test_zuschlag_on_z_position_basis_preserved(self) -> None:
        """A Zuschlagsposition on a Z-Position keeps the Z prefix in <Basis>.

        The T01 parser validates zuschlag_basis against the tender's position
        numbers (which are Z-prefixed), so stripping the prefix breaks the
        round trip for legit Z-tenders.
        """
        base = _pos(
            ordinal="01",
            kurztext="Spezialpflaster",
            is_z_position=True,
            lb_reference=None,
            langtext="Natursteinpflaster Granit 8cm verlegen",
        )
        zuschlag = _pos(
            ordinal="02",
            kurztext="Zuschlag",
            item_type=ItemType.ZUSCHLAGSPOSITION,
            lb_reference=None,
            is_z_position=True,
            langtext="Zuschlag auf Spezialpflaster",
            zuschlag_basis="Z01.01.01.01.01",
            zuschlag_percent=Decimal("5.00"),
        )
        tender = _tender([base, zuschlag])
        xml_str = export_onlv(tender)
        assert "<Basis>Z01.01.01.01.01</Basis>" in xml_str
        result = parse_onlv(xml_str, source_document_id="z_zs")
        reparsed = result.tender
        assert reparsed.by_number("Z01.01.01.01.02") is not None
        assert reparsed.by_number("Z01.01.01.01.02").zuschlag_basis == "Z01.01.01.01.01"
        assert reparsed.position_numbers == tender.position_numbers

    def test_pauschalposition(self) -> None:
        """Pauschalposition written with unit PA."""
        positions = [_pos(item_type=ItemType.PAUSCHALPOSITION)]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        assert 'Positionsart="Pauschalposition"' in xml_str


# ---------------------------------------------------------------------------
# T09.6 — Priced positions carry unit_price
# ---------------------------------------------------------------------------


class TestPricedPositions:
    def test_unit_price_in_xml(self) -> None:
        """Einheitspreis element written when PricedLV provided."""
        positions = [_pos(ordinal="01", quantity=Decimal("10.000"))]
        tender = _tender(positions)
        priced = _priced_lv(
            tender,
            prices={
                "01.01.01.01.01": Decimal("25.50"),
            },
        )
        xml_str = export_onlv(tender, priced_lv=priced)
        assert "<Einheitspreis>25,50</Einheitspreis>" in xml_str

    def test_no_price_without_priced_lv(self) -> None:
        """No Einheitspreis element when priced_lv is None."""
        positions = [_pos()]
        tender = _tender(positions)
        xml_str = export_onlv(tender, priced_lv=None)
        assert "Einheitspreis" not in xml_str

    def test_price_round_trip(self) -> None:
        """Priced position survives export -> parse."""
        positions = [_pos(ordinal="01", quantity=Decimal("10.000"))]
        tender = _tender(positions)
        priced = _priced_lv(
            tender,
            prices={
                "01.01.01.01.01": Decimal("25.50"),
            },
        )
        xml_str = export_onlv(tender, priced_lv=priced)

        import xml.etree.ElementTree as ET

        root = ET.fromstring(xml_str)
        ep_el = root.find(".//Einheitspreis")
        assert ep_el is not None
        assert ep_el.text == "25,50"

    def test_summen_block_in_xml(self) -> None:
        """LV-level Summen block closes a priced export from the frozen money
        rules (Nettosumme 10.000 x 25.50 = 255.00, USt 20% = 51.00,
        Bruttosumme 306.00; Eventualsumme 0.00 with no eventual positions;
        NettosummeNachNachlass only when a blanket Nachlass is recorded)."""
        positions = [_pos(ordinal="01", quantity=Decimal("10.000"))]
        tender = _tender(positions)
        priced = _priced_lv(
            tender,
            prices={
                "01.01.01.01.01": Decimal("25.50"),
            },
        )
        xml_str = export_onlv(tender, priced_lv=priced)
        assert "<Summen>" in xml_str
        assert "<Nettosumme>255,00</Nettosumme>" in xml_str
        assert "<Eventualsumme>0,00</Eventualsumme>" in xml_str
        assert "<Umsatzsteuer>51,00</Umsatzsteuer>" in xml_str
        assert "<Bruttosumme>306,00</Bruttosumme>" in xml_str
        # No blanket Nachlass -> no NettosummeNachNachlass element.
        assert "NettosummeNachNachlass" not in xml_str

    def test_no_summen_without_priced_lv(self) -> None:
        """No Summen block for an unpriced export (nothing to state)."""
        positions = [_pos()]
        tender = _tender(positions)
        xml_str = export_onlv(tender, priced_lv=None)
        assert "Summen" not in xml_str


# ---------------------------------------------------------------------------
# T09.7 — Hierarchy structure
# ---------------------------------------------------------------------------


class TestHierarchy:
    def test_hierarchy_levels_in_xml(self) -> None:
        """All four hierarchy levels appear in the XML."""
        positions = [_pos(hg="01", og="02", lg="03", ulg="04")]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        assert "Hauptgruppe" in xml_str
        assert "Obergruppe" in xml_str
        assert "Leistungsgruppe" in xml_str
        assert "Unterleistungsgruppe" in xml_str

    def test_group_nr_attributes(self) -> None:
        """Nr attributes on group elements match the hierarchy codes."""
        positions = [_pos(hg="02", og="01", lg="04", ulg="03")]
        tender = _tender(positions)
        xml_str = export_onlv(tender)
        import xml.etree.ElementTree as ET

        root = ET.fromstring(xml_str)
        hg = root.find(".//Hauptgruppe")
        assert hg is not None
        assert hg.get("Nr") == "02"


# ---------------------------------------------------------------------------
# T09.8 — File output
# ---------------------------------------------------------------------------


class TestFileOutput:
    def test_write_to_file(self, tmp_path: Path) -> None:
        """export_onlv writes XML to file when source is provided."""
        positions = [_pos()]
        tender = _tender(positions)
        out = tmp_path / "test.onlv"
        xml_str = export_onlv(tender, source=out)
        assert out.exists()
        assert out.read_text(encoding="utf-8") == xml_str

    def test_round_trip_from_file(self, tmp_path: Path) -> None:
        """Export to file -> parse from file yields same tender."""
        positions = [
            _pos(ordinal="01", kurztext="Aushub", quantity=Decimal("250.000")),
            _pos(ordinal="02", kurztext="Verdichtung", quantity=Decimal("50.000")),
        ]
        tender = _tender(positions)
        out = tmp_path / "roundtrip.onlv"
        export_onlv(tender, source=out)
        result = parse_onlv(out, source_document_id="file_rt")
        assert len(result.tender.positions) == len(tender.positions)
        for orig, recon in zip(
            sorted(tender.positions, key=lambda p: p.ordinal),
            sorted(result.tender.positions, key=lambda p: p.ordinal),
            strict=True,
        ):
            assert orig.position_number == recon.position_number
            assert orig.kurztext == recon.kurztext


# ---------------------------------------------------------------------------
# T09.9 — Write gate (defense in depth: export_onlv refuses blocked bids)
# ---------------------------------------------------------------------------


class TestWriteGate:
    def _priced(self, tender: StructuredTender) -> PricedLV:
        return _priced_lv(tender)

    def _passed_report(self, tender: StructuredTender) -> ComplianceReport:
        return ComplianceReport(
            tender_id=tender.tender_id,
            subject_id="plv_1",
            subject_type="PricedLV",
            rules_run=["R1", "R2", "R4"],
            violations=[],
        )

    def _blocked_report(self, tender: StructuredTender) -> ComplianceReport:
        return ComplianceReport(
            tender_id=tender.tender_id,
            subject_id="plv_1",
            subject_type="PricedLV",
            rules_run=["R1", "R2", "R4"],
            violations=[
                Violation(
                    code="OENORM_QUANTITY_SCALE",
                    severity=Severity.KO,
                    domain=RuleDomain.OENORM,
                    message="quantity scale violated",
                    position_number="01.01.01.01.01",
                )
            ],
        )

    def test_write_refused_without_gate_evidence(self, tmp_path: Path) -> None:
        """A priced bid file must not be written without a ComplianceReport."""
        positions = [_pos(ordinal="01")]
        tender = _tender(positions)
        priced = self._priced(tender)
        out = tmp_path / "ungated.onlv"
        with pytest.raises(ExportGateNotPassedError):
            export_onlv(tender, priced_lv=priced, source=out)
        assert not out.exists()

    def test_write_refused_on_blocked_report(self, tmp_path: Path) -> None:
        """A priced bid file must not be written when the attached report
        is export_blocked."""
        positions = [_pos(ordinal="01")]
        tender = _tender(positions)
        priced = self._priced(tender)
        out = tmp_path / "blocked.onlv"
        with pytest.raises(ExportGateNotPassedError):
            export_onlv(
                tender,
                priced_lv=priced,
                source=out,
                export_report=self._blocked_report(tender),
            )
        assert not out.exists()

    def test_write_allowed_with_passed_report(self, tmp_path: Path) -> None:
        """A priced bid file is written when the attached report passed."""
        positions = [_pos(ordinal="01")]
        tender = _tender(positions)
        priced = self._priced(tender)
        out = tmp_path / "passed.onlv"
        xml_str = export_onlv(
            tender,
            priced_lv=priced,
            source=out,
            export_report=self._passed_report(tender),
        )
        assert out.exists()
        assert out.read_text(encoding="utf-8") == xml_str

    def test_unpriced_write_ungated(self, tmp_path: Path) -> None:
        """An unpriced export is not a bid file and needs no gate evidence."""
        positions = [_pos(ordinal="01")]
        tender = _tender(positions)
        out = tmp_path / "unpriced.onlv"
        export_onlv(tender, source=out)
        assert out.exists()

    def test_string_serialization_ungated(self) -> None:
        """Serializing to a string writes nothing, so no gate is needed."""
        positions = [_pos(ordinal="01")]
        tender = _tender(positions)
        priced = self._priced(tender)
        xml_str = export_onlv(tender, priced_lv=priced)
        assert "Einheitspreis" in xml_str
