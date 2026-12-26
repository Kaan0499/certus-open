"""E4 — origin marker (herkunftskennzeichen) end to end.

The official XSD defines ``herkunftskennzeichen.type`` as a CLOSED
enumeration of exactly {"+", "Z"} (ontypdef.xsd, editions 2011/2015/2021).
This file pins every link of the E4 fix
(field validation): the contract represents both markers, the
real-A2063 parser captures them, XSD-invalid markers escalate typed, the
legacy dialect round-trips them, the T09 exporter writes '+' back, and a
dropped marker is a loud R8 round-trip KO — never a silent meaning change.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from domains.construction.export_onlv import export_onlv, verify_export
from domains.construction.parser_onlv import parse_onlv
from domains.construction.parser_onlv.errors import (
    ONLVContractEscalationError,
    ONLVFieldError,
)
from spec.contracts.compliance import Violation
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    Position,
    PositionOrigin,
    StructuredTender,
)

# ---------------------------------------------------------------------------
# Builders (mirrors of the canonical real-dialect and legacy-dialect
# builders in test_onlv_normalization.py / test_t09_export_onlv.py)
# ---------------------------------------------------------------------------

NS = "http://www.oenorm.at/schema/A2063/2021-03-01"


def _real_onlv(*, positions_xml: str, title: str = "Origin marker test LV") -> str:
    """Canonical A2063 document with one lg(07)/ulg(01) and given positions."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<onlv xmlns="{NS}" version="2021-03-01" sprachcode="de">
  <metadaten>
    <programmsystem>OriginMarkerTest</programmsystem>
  </metadaten>
  <entwurfs-lv>
    <kenndaten>
      <vorhaben>{title}</vorhaben>
      <wkz>EUR</wkz>
    </kenndaten>
    <gliederung-lg>
      <lg-liste>
        <lg nr="07">
          <lg-eigenschaften>
            <ueberschrift>Beton- und Stahlbetonarbeiten</ueberschrift>
          </lg-eigenschaften>
          <ulg-liste>
            <ulg nr="01">
              <ulg-eigenschaften>
                <ueberschrift>Allgemeine Betonarbeiten</ueberschrift>
              </ulg-eigenschaften>
              <positionen>
{positions_xml}
              </positionen>
            </ulg>
          </ulg-liste>
        </lg>
      </lg-liste>
    </gliederung-lg>
  </entwurfs-lv>
</onlv>
"""


def _gtnr(nr: str, *children: str) -> str:
    return f'<grundtextnr nr="{nr}">\n{"".join(children)}\n</grundtextnr>'


def _pe(*content: str) -> str:
    return f"<pos-eigenschaften>\n{''.join(content)}\n</pos-eigenschaften>"


def _legacy_onlv(body: str) -> str:
    """Minimal legacy <ONLV> document (the T09 exporter dialect) with one
    position; the caller supplies the full <Position ...> element."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<ONLV version="legacy">
  <Kopf>
    <Bezeichnung>Legacy origin test</Bezeichnung>
  </Kopf>
  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="HG">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="OG">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="01" Bezeichnung="LG">
              <Unterleistungsgruppen>
                <Unterleistungsgruppe Nr="01" Bezeichnung="ULG">
                  <Positionen>
                    {body}
                  </Positionen>
                </Unterleistungsgruppe>
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
</ONLV>
"""


def _position(**overrides: object) -> Position:
    """Contract Position with the E4-relevant defaults overridable."""
    kwargs: dict = {
        "hauptgruppe": "01",
        "obergruppe": "01",
        "leistungsgruppe": "01",
        "unterleistungsgruppe": "01",
        "ordinal": "01",
        "kurztext": "Ergaenzungsposition Domaene",
        "quantity": Decimal("1.000"),
        "unit": "m2",
        "is_z_position": False,
        "lb_reference": "LB-HB 010",
    }
    kwargs.update(overrides)
    return Position(**kwargs)


def _tender(positions: list[Position]) -> StructuredTender:
    """A tender with a fully declared 4-level hierarchy for the positions."""
    seen_groups: dict[tuple[str, ...], str] = {}
    for pos in positions:
        gp = pos.group_path
        if gp not in seen_groups:
            seen_groups[gp] = pos.kurztext
    nodes: list[HierarchyNode] = []
    for gp, label in sorted(seen_groups.items()):
        for i in range(4):
            path = gp[: i + 1]
            node_label = label if i == 3 else f"Group {'/'.join(path)}"
            if not any(n.path == path for n in nodes):
                nodes.append(
                    HierarchyNode(level=HierarchyLevel(i + 1), path=path, bezeichnung=node_label)
                )
    return StructuredTender(
        tender_id="tnd_origin_test",
        title="Origin Marker Test Tender",
        source_document_id="origin_test_src",
        hierarchy=Hierarchy(nodes=nodes),
        positions=positions,
    )


# ---------------------------------------------------------------------------
# 1. Contract invariants
# ---------------------------------------------------------------------------


class TestContract:
    def test_z_flag_derives_z_origin(self) -> None:
        """Back-compat: setting only is_z_position derives marker 'Z'."""
        pos = _position(is_z_position=True, lb_reference=None, langtext="Frei formuliert")
        assert pos.origin is PositionOrigin.Z_POSITION

    def test_explicit_z_origin_requires_z_flag(self) -> None:
        """origin='Z' with is_z_position=False is a loud contradiction."""
        with pytest.raises(ValidationError, match="contradicts is_z_position=False"):
            _position(origin=PositionOrigin.Z_POSITION)

    def test_plus_origin_rejects_z_flag(self) -> None:
        """origin='+' (Ergänzungsposition) with is_z_position=True is a loud
        contradiction: an Ergänzungsposition is not freely formulated."""
        with pytest.raises(ValidationError, match="contradicts is_z_position=True"):
            _position(origin=PositionOrigin.ERGAENZUNG, is_z_position=True, lb_reference=None)

    def test_plus_origin_on_plain_position_ok(self) -> None:
        """A '+' Ergänzungsposition is a valid plain (non-Z) position and
        gets no Z prefix in its position number."""
        pos = _position(origin=PositionOrigin.ERGAENZUNG)
        assert pos.origin is PositionOrigin.ERGAENZUNG
        assert pos.is_z_position is False
        assert not pos.position_number.startswith("Z")

    def test_plain_position_has_no_origin(self) -> None:
        """No marker stated -> origin stays None (an LB position proper)."""
        pos = _position()
        assert pos.origin is None

    def test_assignment_maintains_consistency(self) -> None:
        """validate_assignment keeps the invariant on mutation, both ways."""
        pos = _position(origin=PositionOrigin.ERGAENZUNG)
        with pytest.raises(ValidationError):
            pos.is_z_position = True
        zpos = _position(is_z_position=True, lb_reference=None, langtext="Frei formuliert")
        with pytest.raises(ValidationError):
            zpos.origin = PositionOrigin.ERGAENZUNG


# ---------------------------------------------------------------------------
# 2. Real A2063 grammar capture
# ---------------------------------------------------------------------------


class TestRealGrammar:
    def test_plus_marker_captured_as_ergaenzung(self) -> None:
        """The real '+' marker becomes origin='+' — no longer dropped."""
        xml = _real_onlv(
            positions_xml=_gtnr(
                "01",
                "<ungeteilteposition>",
                _pe(
                    "<stichwort>Ergaenzungsposition</stichwort>",
                    "<herkunftskennzeichen>+</herkunftskennzeichen>",
                    "<einheit>m2</einheit>",
                    "<lvmenge>5.000</lvmenge>",
                    "<pzzv><normalposition/></pzzv>",
                ),
                "</ungeteilteposition>",
            )
        )
        pos = parse_onlv(xml, source_document_id="origin_plus").tender.positions[0]
        assert pos.origin is PositionOrigin.ERGAENZUNG
        assert pos.is_z_position is False
        assert not pos.position_number.startswith("Z")

    def test_z_marker_captured(self) -> None:
        """The real 'Z' marker becomes origin='Z' with is_z_position=True."""
        xml = _real_onlv(
            positions_xml=_gtnr(
                "01",
                "<ungeteilteposition>",
                _pe(
                    "<stichwort>Z Position</stichwort>",
                    "<langtext>Frei formulierte Leistung</langtext>",
                    "<herkunftskennzeichen>Z</herkunftskennzeichen>",
                    "<einheit>Stk</einheit>",
                    "<lvmenge>1.000</lvmenge>",
                    "<pzzv><normalposition/></pzzv>",
                ),
                "</ungeteilteposition>",
            )
        )
        pos = parse_onlv(xml, source_document_id="origin_z").tender.positions[0]
        assert pos.origin is PositionOrigin.Z_POSITION
        assert pos.is_z_position is True
        assert pos.position_number.startswith("Z")

    def test_unknown_marker_escalates_typed(self) -> None:
        """A marker outside the XSD's closed enumeration escalates with
        evidence — never a silent drop."""
        xml = _real_onlv(
            positions_xml=_gtnr(
                "01",
                "<ungeteilteposition>",
                _pe(
                    "<stichwort>Unbekannter Marker</stichwort>",
                    "<herkunftskennzeichen>E</herkunftskennzeichen>",
                    "<einheit>Stk</einheit>",
                    "<lvmenge>1.000</lvmenge>",
                    "<pzzv><normalposition/></pzzv>",
                ),
                "</ungeteilteposition>",
            )
        )
        with pytest.raises(ONLVContractEscalationError) as excinfo:
            parse_onlv(xml, source_document_id="origin_unknown")
        conflict = excinfo.value.conflicts[0]
        assert conflict["field"] == "Position.origin"
        assert conflict["observed"] == "E"


# ---------------------------------------------------------------------------
# 3. Legacy dialect (T09 exporter grammar)
# ---------------------------------------------------------------------------


class TestLegacyDialect:
    def test_zpos_only_derives_origin(self) -> None:
        """A legacy ZPos='1' (no Herkunft attribute) derives origin='Z'."""
        xml = _legacy_onlv(
            "<Position Nr='01' Positionsart='Grundposition' ZPos='1'>"
            "<Kurztext>Frei formuliert</Kurztext>"
            "<Langtext>Frei formulierte Leistung</Langtext>"
            "<Menge>1.000</Menge>"
            "<Einheit>Stk</Einheit>"
            "</Position>"
        )
        pos = parse_onlv(xml, source_document_id="legacy_zpos").tender.positions[0]
        assert pos.is_z_position is True
        assert pos.origin is PositionOrigin.Z_POSITION

    def test_herkunft_plus_attribute_parsed(self) -> None:
        """The exporter's Herkunft='+' attribute parses as origin='+'."""
        xml = _legacy_onlv(
            "<Position Nr='01' Positionsart='Grundposition' Herkunft='+'>"
            "<Kurztext>Ergaenzung Domaene</Kurztext>"
            "<Menge>1.000</Menge>"
            "<Einheit>m2</Einheit>"
            "</Position>"
        )
        pos = parse_onlv(xml, source_document_id="legacy_plus").tender.positions[0]
        assert pos.origin is PositionOrigin.ERGAENZUNG
        assert pos.is_z_position is False

    def test_herkunft_z_derives_z_position(self) -> None:
        """An explicit Herkunft='Z' without ZPos still means a Z-Position."""
        xml = _legacy_onlv(
            "<Position Nr='01' Positionsart='Grundposition' Herkunft='Z'>"
            "<Kurztext>Frei formuliert</Kurztext>"
            "<Langtext>Frei formulierte Leistung</Langtext>"
            "<Menge>1.000</Menge>"
            "<Einheit>Stk</Einheit>"
            "</Position>"
        )
        pos = parse_onlv(xml, source_document_id="legacy_hk_z").tender.positions[0]
        assert pos.is_z_position is True
        assert pos.origin is PositionOrigin.Z_POSITION

    def test_herkunft_plus_contradicts_zpos_typed(self) -> None:
        """Herkunft='+' together with ZPos='1' is a typed field error."""
        xml = _legacy_onlv(
            "<Position Nr='01' Positionsart='Grundposition' Herkunft='+' ZPos='1'>"
            "<Kurztext>Widerspruch</Kurztext>"
            "<Menge>1.000</Menge>"
            "<Einheit>m2</Einheit>"
            "</Position>"
        )
        with pytest.raises(ONLVFieldError, match="contradicts"):
            parse_onlv(xml, source_document_id="legacy_contra")

    def test_unknown_herkunft_typed(self) -> None:
        """A Herkunft value outside {'+', 'Z'} is a typed field error."""
        xml = _legacy_onlv(
            "<Position Nr='01' Positionsart='Grundposition' Herkunft='Q'>"
            "<Kurztext>Unbekannt</Kurztext>"
            "<Menge>1.000</Menge>"
            "<Einheit>m2</Einheit>"
            "</Position>"
        )
        with pytest.raises(ONLVFieldError, match="unknown Herkunft marker"):
            parse_onlv(xml, source_document_id="legacy_unknown")


# ---------------------------------------------------------------------------
# 4. Round-trip survival (T09 write -> T01 read -> R8 compare)
# ---------------------------------------------------------------------------


class TestRoundTrip:
    def test_plus_marker_survives_export_round_trip(self) -> None:
        """A '+' position exports with Herkunft='+' and re-parses with
        origin='+' intact; verify_export (R8) reports no violations."""
        tender = _tender([_position(origin=PositionOrigin.ERGAENZUNG)])
        xml = export_onlv(tender)
        assert 'Herkunft="+"' in xml
        reparsed = parse_onlv(xml, source_document_id="rt_plus").tender
        assert reparsed.positions[0].origin is PositionOrigin.ERGAENZUNG
        assert reparsed.positions[0].is_z_position is False
        assert verify_export(xml, tender) == []

    def test_z_origin_survives_export_round_trip(self) -> None:
        """A Z-Position still round-trips via ZPos='1' (origin derived)."""
        tender = _tender(
            [
                _position(
                    is_z_position=True,
                    lb_reference=None,
                    langtext="Frei formulierte Leistung",
                )
            ]
        )
        xml = export_onlv(tender)
        reparsed = parse_onlv(xml, source_document_id="rt_z").tender
        assert reparsed.positions[0].origin is PositionOrigin.Z_POSITION
        assert verify_export(xml, tender) == []

    def test_dropped_marker_is_a_loud_roundtrip_ko(self) -> None:
        """The E4 failure mode is now loud: if the marker is stripped from
        the export, R8 reports a ROUNDTRIP KO on the origin field instead of
        silently changing the document's meaning."""
        tender = _tender([_position(origin=PositionOrigin.ERGAENZUNG)])
        xml = export_onlv(tender)
        stripped = xml.replace(' Herkunft="+"', "")
        assert "Herkunft" not in stripped
        violations: list[Violation] = verify_export(stripped, tender)
        origin_kos = [v for v in violations if "origin" in v.message]
        assert origin_kos, f"expected an origin round-trip KO, got: {violations}"
        assert origin_kos[0].code == "ROUNDTRIP_PARSE"
