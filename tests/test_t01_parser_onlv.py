"""T01 paranoid test suite for the ÖNORM A 2063 .ONLV parser.

Covers every acceptance criterion from tasks/dag.yaml T01.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from domains.construction.parser_onlv import (
    ONLVFieldError,
    ONLVMalformedError,
    ONLVParseResult,
    ONLVSchemaError,
    parse_onlv,
)
from spec.contracts.extraction import ExtractionResult
from spec.contracts.tender import (
    PAUSCHAL_UNIT,
    HierarchyLevel,
    ItemType,
    PriceStatus,
    StructuredTender,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "onlv"
FIXTURE_VALID = FIXTURES / "multi_level.onlv"


# ---------------------------------------------------------------------------
# Helper: build minimal valid ONLV XML in-memory
# ---------------------------------------------------------------------------


def _build_onlv_xml(
    *,
    kurztext: str = "Aushub",
    quantity: str = "10,000",
    unit: str = "m3",
    positionsart: str = "Grundposition",
    zpos: str = "",
    langtext: str = "",
    lbref: str = "",
    basis: str = "",
    zuschlag_pct: str = "",
    extra_positions: str = "",
    extra_ulg: str = "",
    title: str = "Testprojekt",
    version: str = "A2063",
) -> str:
    """Build a minimal but valid ONLV XML string for testing."""
    zpos_attr = f' ZPos="{zpos}"' if zpos else ""
    langtext_el = f"\n                      <Langtext>{langtext}</Langtext>" if langtext else ""
    lbref_el = f"\n                      <LBRef>{lbref}</LBRef>" if lbref else ""
    basis_el = f"\n                      <Basis>{basis}</Basis>" if basis else ""
    zuschlag_el = (
        f"\n                      <ZuschlagProzent>{zuschlag_pct}</ZuschlagProzent>"
        if zuschlag_pct
        else ""
    )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<ONLV version="{version}" sprachcode="de">
  <Kopf>
    <Bezeichnung>{title}</Bezeichnung>
    <Auftraggeber>Test AG</Auftraggeber>
    <Waehrung>EUR</Waehrung>
  </Kopf>
  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="Hochbau">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="Rohbau">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="01" Bezeichnung="Erdarbeiten">
              <Unterleistungsgruppen>
                <Unterleistungsgruppe Nr="01" Bezeichnung="Aushub">
                  <Positionen>
                    <Position Nr="01" Positionsart="{positionsart}"{zpos_attr}>
                      <Kurztext>{kurztext}</Kurztext>{langtext_el}
                      <Menge>{quantity}</Menge>
                      <Einheit>{unit}</Einheit>{lbref_el}{basis_el}{zuschlag_el}
                    </Position>{extra_positions}
                  </Positionen>
                </Unterleistungsgruppe>{extra_ulg}
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
</ONLV>"""


# ---------------------------------------------------------------------------
# 1. Valid multi-level .ONLV fixture parses correctly
# ---------------------------------------------------------------------------


class TestValidFixture:
    """Parse the representative multi-level fixture and verify structure."""

    def test_fixture_loads_without_error(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        assert isinstance(result, ONLVParseResult)
        assert isinstance(result.tender, StructuredTender)
        assert isinstance(result.extraction, ExtractionResult)

    def test_fixture_has_correct_title(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        assert result.tender.title == "Neubau Buerogebaeude Linz"

    def test_fixture_has_auftraggeber(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        assert result.tender.auftraggeber == "Stadt Linz - Magistrat"

    def test_fixture_version_preserved(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        assert result.tender.onlv_version == "A2063"

    def test_fixture_price_status_is_unpriced(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        assert result.tender.price_status == PriceStatus.UNPRICED

    def test_fixture_builds_all_four_group_levels(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        hierarchy = result.tender.hierarchy
        levels_present = {node.level for node in hierarchy.nodes}
        assert HierarchyLevel.HAUPTGRUPPE in levels_present
        assert HierarchyLevel.OBERGRUPPE in levels_present
        assert HierarchyLevel.LEISTUNGSGRUPPE in levels_present
        assert HierarchyLevel.UNTERLEISTUNGSGRUPPE in levels_present

    def test_fixture_hierarchy_has_correct_count(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        nodes = result.tender.hierarchy.nodes
        # 2 HG + 2 OG + 3 LG + 3 ULG = 10
        assert len(nodes) == 10

    def test_fixture_positions_resolve_to_declared_ulg(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        assert len(result.tender.positions) == 6
        for pos in result.tender.positions:
            assert result.tender.hierarchy.contains(pos.group_path)

    def test_fixture_has_all_item_types(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        types = {pos.item_type for pos in result.tender.positions}
        assert ItemType.GRUNDPOSITION in types
        assert ItemType.EVENTUALPOSITION in types
        assert ItemType.ZUSCHLAGSPOSITION in types
        assert ItemType.PAUSCHALPOSITION in types

    def test_fixture_zuschlag_references_basis(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        zuschlag = next(
            p for p in result.tender.positions if p.item_type == ItemType.ZUSCHLAGSPOSITION
        )
        assert zuschlag.zuschlag_basis == "01.01.07.03.01"
        assert zuschlag.zuschlag_percent == Decimal("12.50")

    def test_fixture_pauschalposition_is_1_pa(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        pauschal = next(
            p for p in result.tender.positions if p.item_type == ItemType.PAUSCHALPOSITION
        )
        assert pauschal.quantity == Decimal("1.000")
        assert pauschal.unit == PAUSCHAL_UNIT

    def test_fixture_z_position_has_langtext(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        zpos = [p for p in result.tender.positions if p.is_z_position]
        assert len(zpos) == 1
        assert zpos[0].langtext is not None
        assert len(zpos[0].langtext) > 0

    def test_fixture_eventualposition_excluded_from_total(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        eventual = next(
            p for p in result.tender.positions if p.item_type == ItemType.EVENTUALPOSITION
        )
        assert eventual.counts_toward_total is False

    def test_fixture_all_positions_have_citations(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        for pos in result.tender.positions:
            assert pos.citation is not None
            assert pos.citation.source_document_id == "doc_fixture"
            assert pos.citation.clause is not None
            assert pos.citation.clause.startswith("/ONLV/")

    def test_fixture_extraction_result_is_fully_grounded(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        assert result.extraction.is_fully_grounded

    def test_fixture_extraction_has_title_field(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        title_field = result.extraction.get("title")
        assert title_field is not None
        assert title_field.value == "Neubau Buerogebaeude Linz"
        assert title_field.is_grounded

    def test_fixture_quantities_are_exact_3dp(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_fixture")
        for pos in result.tender.positions:
            assert pos.quantity == pos.quantity.quantize(Decimal("0.001"))


# ---------------------------------------------------------------------------
# 2. >60-char Kurztext is rejected
# ---------------------------------------------------------------------------


class TestKurztextRejection:
    """Kurztext longer than 60 characters must be hard-rejected."""

    def test_61_char_kurztext_rejected(self):
        xml = _build_onlv_xml(kurztext="x" * 61)
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "kurztext"
        assert "61" in exc_info.value.detail

    def test_60_char_kurztext_accepted(self):
        xml = _build_onlv_xml(kurztext="A" * 60)
        result = parse_onlv(xml)
        assert result.tender.positions[0].kurztext == "A" * 60

    def test_newline_in_kurztext_rejected(self):
        xml = _build_onlv_xml(kurztext="line one\nline two")
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "kurztext"
        assert "single line" in exc_info.value.detail


# ---------------------------------------------------------------------------
# 3. 4-decimal quantity is rejected
# ---------------------------------------------------------------------------


class TestQuantityRejection:
    """Quantities with more than 3 decimal places must fail at contract level."""

    def test_4_decimal_quantity_rejected(self):
        xml = _build_onlv_xml(quantity="10,1234")
        with pytest.raises(Exception):
            parse_onlv(xml)

    def test_austrian_comma_quantity_accepted(self):
        xml = _build_onlv_xml(quantity="1.234,567")
        result = parse_onlv(xml)
        assert result.tender.positions[0].quantity == Decimal("1234.567")

    def test_plain_integer_quantity_accepted(self):
        xml = _build_onlv_xml(quantity="10")
        result = parse_onlv(xml)
        assert result.tender.positions[0].quantity == Decimal("10.000")


# ---------------------------------------------------------------------------
# 4. Blank mandatory field is flagged
# ---------------------------------------------------------------------------


class TestMandatoryFieldRejection:
    """Missing mandatory elements in the XML must raise ONLVFieldError."""

    def test_missing_kurztext_rejected(self):
        xml = _build_onlv_xml(kurztext="__SKIP__")
        # Remove the Kurztext element from the XML
        xml = xml.replace("<Kurztext>__SKIP__</Kurztext>", "")
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "kurztext"

    def test_missing_menge_rejected(self):
        xml = _build_onlv_xml(quantity="__SKIP__")
        xml = xml.replace("<Menge>__SKIP__</Menge>", "")
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "quantity"

    def test_missing_einheit_rejected(self):
        xml = _build_onlv_xml(unit="__SKIP__")
        xml = xml.replace("<Einheit>__SKIP__</Einheit>", "")
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "unit"

    def test_missing_positionsart_rejected(self):
        xml = _build_onlv_xml()
        xml = xml.replace('Positionsart="Grundposition"', "")
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "item_type"

    def test_missing_title_rejected(self):
        xml = _build_onlv_xml(title="__SKIP__")
        xml = xml.replace("<Bezeichnung>__SKIP__</Bezeichnung>", "")
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "title"


# ---------------------------------------------------------------------------
# 5. Z-Position without langtext is rejected
# ---------------------------------------------------------------------------


class TestZPositionLangtext:
    """A Z-Position must carry a langtext; the contract enforces this."""

    def test_z_position_without_langtext_rejected(self):
        xml = _build_onlv_xml(zpos="1")
        with pytest.raises(Exception) as exc_info:
            parse_onlv(xml)
        assert "langtext" in str(exc_info.value).lower()

    def test_z_position_with_langtext_accepted(self):
        xml = _build_onlv_xml(
            zpos="1",
            langtext="Frei formulierte Leistung gemäß Vertrag.",
        )
        result = parse_onlv(xml)
        zpos = result.tender.positions[0]
        assert zpos.is_z_position is True
        assert zpos.langtext == "Frei formulierte Leistung gemäß Vertrag."

    def test_z_position_position_number_starts_with_z(self):
        xml = _build_onlv_xml(
            zpos="1",
            langtext="Frei formulierte Leistung.",
        )
        result = parse_onlv(xml)
        assert result.tender.positions[0].position_number.startswith("Z")

    def test_z_position_rejects_lb_reference(self):
        """A Z-Position with lb_reference is a contract violation."""
        xml = _build_onlv_xml(zpos="1", langtext="text", lbref="LB-HB 020")
        with pytest.raises(Exception):
            parse_onlv(xml)


# ---------------------------------------------------------------------------
# 6. Unknown Positionsart raises rather than defaulting
# ---------------------------------------------------------------------------


class TestUnknownPositionsart:
    """Unknown Positionsart values must raise, never silently default."""

    def test_unknown_positionsart_raises(self):
        xml = _build_onlv_xml(positionsart="Regieposition")
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "item_type"
        assert "Regieposition" in exc_info.value.detail


# ---------------------------------------------------------------------------
# 7. Zuschlagsposition without Basis is rejected
# ---------------------------------------------------------------------------


class TestZuschlagsposition:
    """Zuschlagspositionen must name the position they surcharge."""

    def test_zuschlag_without_basis_rejected(self):
        xml = _build_onlv_xml(positionsart="Zuschlagsposition")
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "zuschlag_basis"

    def test_zuschlag_with_basis_accepted(self):
        # Need two positions: one for the surcharge, one as the basis
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<ONLV version="A2063" sprachcode="de">
  <Kopf>
    <Bezeichnung>Testprojekt</Bezeichnung>
    <Auftraggeber>Test AG</Auftraggeber>
    <Waehrung>EUR</Waehrung>
  </Kopf>
  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="Hochbau">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="Rohbau">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="01" Bezeichnung="Erdarbeiten">
              <Unterleistungsgruppen>
                <Unterleistungsgruppe Nr="01" Bezeichnung="Aushub">
                  <Positionen>
                    <Position Nr="01" Positionsart="Grundposition">
                      <Kurztext>Grundposition</Kurztext>
                      <Menge>10,000</Menge>
                      <Einheit>m3</Einheit>
                    </Position>
                    <Position Nr="02" Positionsart="Zuschlagsposition">
                      <Kurztext>Zuschlag</Kurztext>
                      <Menge>10,000</Menge>
                      <Einheit>m3</Einheit>
                      <Basis>01.01.01.01.01</Basis>
                      <ZuschlagProzent>10,00</ZuschlagProzent>
                    </Position>
                  </Positionen>
                </Unterleistungsgruppe>
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
</ONLV>"""
        result = parse_onlv(xml)
        zuschlag = next(
            p for p in result.tender.positions if p.item_type == ItemType.ZUSCHLAGSPOSITION
        )
        assert zuschlag.zuschlag_basis == "01.01.01.01.01"
        assert zuschlag.zuschlag_percent == Decimal("10.00")


# ---------------------------------------------------------------------------
# 8. Malformed / truncated XML fails loudly
# ---------------------------------------------------------------------------


class TestMalformedInput:
    """Corrupt, truncated, or non-XML input must raise ONLVMalformedError."""

    def test_empty_file_raises(self):
        with pytest.raises(ONLVMalformedError):
            parse_onlv("")

    def test_truncated_xml_raises(self):
        with pytest.raises(ONLVMalformedError):
            parse_onlv('<?xml version="1.0"?><ONLV><Kopf>')

    def test_not_xml_raises(self):
        with pytest.raises(ONLVMalformedError):
            parse_onlv("this is not xml at all, just plain text")

    def test_wrong_root_element_raises(self):
        xml = '<?xml version="1.0"?><Root><Kopf><Bezeichnung>X</Bezeichnung></Kopf></Root>'
        with pytest.raises(ONLVSchemaError) as exc_info:
            parse_onlv(xml)
        assert "ONLV" in str(exc_info.value)

    def test_missing_kopf_raises(self):
        xml = '<?xml version="1.0"?><ONLV></ONLV>'
        with pytest.raises(ONLVSchemaError) as exc_info:
            parse_onlv(xml)
        assert "Kopf" in str(exc_info.value)

    def test_missing_hauptgruppen_raises(self):
        xml = '<?xml version="1.0"?><ONLV><Kopf><Bezeichnung>X</Bezeichnung></Kopf></ONLV>'
        with pytest.raises(ONLVSchemaError) as exc_info:
            parse_onlv(xml)
        assert "Hauptgruppen" in str(exc_info.value)

    def test_no_positions_raises(self):
        xml = """<?xml version="1.0"?>
<ONLV version="A2063">
  <Kopf><Bezeichnung>X</Bezeichnung></Kopf>
  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="HG">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="OG">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="01" Bezeichnung="LG">
              <Unterleistungsgruppen>
                <Unterleistungsgruppe Nr="01" Bezeichnung="ULG"/>
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
</ONLV>"""
        with pytest.raises(ONLVSchemaError) as exc_info:
            parse_onlv(xml)
        assert "no <Position>" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 9. Round-trip identity: parse twice yields same StructuredTender
# ---------------------------------------------------------------------------


class TestRoundTripIdentity:
    """Parsing the same file twice must yield identical StructuredTender data."""

    def test_fixture_double_parse_identity(self):
        r1 = parse_onlv(FIXTURE_VALID, source_document_id="doc1")
        r2 = parse_onlv(FIXTURE_VALID, source_document_id="doc1")
        # Same positions
        assert len(r1.tender.positions) == len(r2.tender.positions)
        for p1, p2 in zip(r1.tender.positions, r2.tender.positions, strict=True):
            assert p1.position_number == p2.position_number
            assert p1.kurztext == p2.kurztext
            assert p1.quantity == p2.quantity
            assert p1.unit == p2.unit
            assert p1.item_type == p2.item_type
            assert p1.is_z_position == p2.is_z_position
        # Same hierarchy
        assert len(r1.tender.hierarchy.nodes) == len(r2.tender.hierarchy.nodes)
        for n1, n2 in zip(r1.tender.hierarchy.nodes, r2.tender.hierarchy.nodes, strict=True):
            assert n1.path == n2.path
            assert n1.bezeichnung == n2.bezeichnung

    def test_in_memory_double_parse_identity(self):
        xml = _build_onlv_xml(
            kurztext="Stahlbeton C25/30",
            quantity="45,500",
            unit="m3",
        )
        r1 = parse_onlv(xml, source_document_id="doc1")
        r2 = parse_onlv(xml, source_document_id="doc1")
        # tender_id is random — compare positions and hierarchy
        assert len(r1.tender.positions) == len(r2.tender.positions)
        for p1, p2 in zip(r1.tender.positions, r2.tender.positions, strict=True):
            assert p1.position_number == p2.position_number
            assert p1.kurztext == p2.kurztext
            assert p1.quantity == p2.quantity
            assert p1.unit == p2.unit
        assert len(r1.tender.hierarchy.nodes) == len(r2.tender.hierarchy.nodes)


# ---------------------------------------------------------------------------
# 10. File-path vs string parsing
# ---------------------------------------------------------------------------


class TestInputModes:
    """Both file paths and raw XML strings should work."""

    def test_parse_from_path(self):
        result = parse_onlv(FIXTURE_VALID, source_document_id="doc_path")
        assert result.tender.title == "Neubau Buerogebaeude Linz"

    def test_parse_from_string(self):
        xml = _build_onlv_xml()
        result = parse_onlv(xml, source_document_id="doc_str")
        assert result.tender.title == "Testprojekt"

    def test_auto_generated_source_document_id(self):
        xml = _build_onlv_xml()
        result = parse_onlv(xml)
        assert result.tender.source_document_id.startswith("onlv_")


# ---------------------------------------------------------------------------
# 11. Austrian decimal handling
# ---------------------------------------------------------------------------


class TestAustrianDecimal:
    """Austrian comma notation and thousands separators."""

    def test_thousands_separator_with_comma_decimal(self):
        xml = _build_onlv_xml(quantity="1.234,567")
        result = parse_onlv(xml)
        assert result.tender.positions[0].quantity == Decimal("1234.567")

    def test_dot_decimal(self):
        xml = _build_onlv_xml(quantity="1234.567")
        result = parse_onlv(xml)
        assert result.tender.positions[0].quantity == Decimal("1234.567")

    def test_integer_quantity(self):
        xml = _build_onlv_xml(quantity="100")
        result = parse_onlv(xml)
        assert result.tender.positions[0].quantity == Decimal("100.000")

    def test_empty_quantity_rejected(self):
        xml = _build_onlv_xml(quantity="")
        with pytest.raises(ONLVFieldError) as exc_info:
            parse_onlv(xml)
        assert exc_info.value.field == "quantity"
