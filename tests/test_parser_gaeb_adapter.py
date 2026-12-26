"""Wave 2b — GAEB fallback adapter (``looks_like_gaeb`` / ``parse_gaeb`` /
``parse_with_fallback``) tests.

DB-free: all fixtures are small synthetic inline documents.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from domains.construction.parser_onlv import (
    ONLVError,
    ONLVSchemaError,
    looks_like_gaeb,
    parse_gaeb,
    parse_onlv,
    parse_with_fallback,
)

# ---------------------------------------------------------------------------
# Synthetic fixtures
# ---------------------------------------------------------------------------

GAEB_X31 = """<?xml version="1.0" encoding="UTF-8"?>
<GAEB>
  <GAEBInfo Version="X31"/>
  <PrjInfo>
    <NamePrj>Testprojekt GAEB</NamePrj>
    <Cur>EUR</Cur>
  </PrjInfo>
  <Award>
    <OWN><Address><Name1>Test AG</Name1></Address></OWN>
    <Boq>
      <BoqInfo><LblBoq>Aussenanlagen</LblBoq></BoqInfo>
      <BoqBody>
        <BoqCtgyItem RNoPart="01">
          <LblTx>Pflasterarbeiten</LblTx>
          <BoqCtgyItem RNoPart="01">
            <LblTx>Verlegen</LblTx>
            <Itemlist>
              <Item ItemRNo="001">
                <ShortText>Pflaster verlegen</ShortText>
                <DspItemDesc>Kunststeinpflaster 8cm auf Schotterbett</DspItemDesc>
                <Qtly>120,500</Qtly>
                <QU>m2</QU>
              </Item>
              <Item ItemRNo="002">
                <ShortText>Randsteinen setzen</ShortText>
                <Qtly>45</Qtly>
                <QU>lm</QU>
              </Item>
            </Itemlist>
          </BoqCtgyItem>
          <Itemlist>
            <Item ItemRNo="003">
              <ShortText>Reinigen</ShortText>
              <Qtly>1</Qtly>
              <QU>PA</QU>
            </Item>
          </Itemlist>
        </BoqCtgyItem>
      </BoqBody>
    </Boq>
  </Award>
</GAEB>"""

GAEB_DA_XML = """<?xml version="1.0" encoding="UTF-8"?>
<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA86/3.2">
  <PrjInfo><NamePrj>DA Testprojekt</NamePrj><Cur>EUR</Cur></PrjInfo>
  <Award>
    <BoQ>
      <BoQBody>
        <BoQCtgy RNoPart="01">
          <LblTx>Test LG</LblTx>
          <BoQBody>
            <BoQCtgy RNoPart="01">
              <LblTx>Test ULG</LblTx>
              <BoQBody>
                <Itemlist>
                  <Item RNoPart="01">
                    <Qty>10</Qty>
                    <QU>m3</QU>
                    <Description>
                      <CompleteText>
                        <OutlineText>
                          <OutlTxt><TextOutlTxt>Grab aushuben</TextOutlTxt></OutlTxt>
                        </OutlineText>
                      </CompleteText>
                    </Description>
                  </Item>
                  <Item RNoPart="02">
                    <Qty>5</Qty>
                    <QU>m2</QU>
                    <Description>
                      <CompleteText>
                        <OutlineText>
                          <OutlTxt><TextOutlTxt>Planum abziehen</TextOutlTxt></OutlTxt>
                        </OutlineText>
                      </CompleteText>
                    </Description>
                  </Item>
                </Itemlist>
              </BoQBody>
            </BoQCtgy>
          </BoQBody>
        </BoQCtgy>
      </BoQBody>
    </BoQ>
  </Award>
</GAEB>"""

_ONLV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ONLV version="A2063" sprachcode="de">
  <Kopf><Bezeichnung>Routing Testprojekt</Bezeichnung></Kopf>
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
                      <Kurztext>Aushub Maschinell</Kurztext>
                      <Menge>250,000</Menge>
                      <Einheit>m3</Einheit>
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


# ---------------------------------------------------------------------------
# 1. Structural sniff
# ---------------------------------------------------------------------------


class TestLooksLikeGaeb:
    def test_x31_fixture_detected(self):
        assert looks_like_gaeb(GAEB_X31) is True

    def test_da_xml_fixture_detected(self):
        assert looks_like_gaeb(GAEB_DA_XML) is True

    def test_onlv_not_detected(self):
        assert looks_like_gaeb(_ONLV_XML) is False

    def test_garbage_not_detected(self):
        assert looks_like_gaeb("no xml here at all") is False
        assert looks_like_gaeb("") is False

    def test_gaebinfo_fragment_detected(self):
        assert looks_like_gaeb('<GAEBInfo Version="X31"/>') is True

    def test_gaeb_namespace_alone_detected(self):
        assert looks_like_gaeb('<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA86/3.2"/>') is True


# ---------------------------------------------------------------------------
# 2. X31/D81/P81 walking
# ---------------------------------------------------------------------------


class TestParseX31:
    def test_minimal_x31_parses_into_internal_structure(self):
        result = parse_gaeb(GAEB_X31, source_document_id="gaeb-x31")
        tender = result.tender
        assert tender.source_document_id == "gaeb-x31"
        assert tender.title == "Testprojekt GAEB"
        assert tender.auftraggeber == "Test AG"
        assert tender.currency == "EUR"
        assert tender.onlv_version == "GAEB-X31"
        assert len(tender.positions) == 3

    def test_item_field_mapping(self):
        tender = parse_gaeb(GAEB_X31).tender
        p1, p2, p3 = tender.positions
        assert p1.kurztext == "Pflaster verlegen"
        assert p1.langtext == "Kunststeinpflaster 8cm auf Schotterbett"
        assert p1.quantity == Decimal("120.500")
        assert p1.unit == "m²"  # alias canonicalized via units.py ("m2" -> m²)
        assert p1.ordinal == "01"
        assert p1.group_path == ("00", "00", "01", "01")
        assert p2.quantity == Decimal("45.000")
        assert p2.unit == "lm"
        assert p2.langtext is None
        # Direct <Itemlist> under the level-1 category: synthesized ULG "00".
        assert p3.group_path == ("00", "00", "01", "00")
        assert p3.ordinal == "01"

    def test_positions_resolve_to_declared_ulg_nodes(self):
        tender = parse_gaeb(GAEB_X31).tender
        for pos in tender.positions:
            assert tender.hierarchy.contains(pos.group_path)

    def test_extraction_payload_carries_tender(self):
        result = parse_gaeb(GAEB_X31)
        assert result.extraction.payload["tender"]["title"] == "Testprojekt GAEB"


class TestDaxmlDelegation:
    def test_da_xml_delegates_to_trunk_adapter(self):
        result = parse_gaeb(GAEB_DA_XML, source_document_id="da86")
        tender = result.tender
        assert tender.onlv_version == "GAEB-DA86-3.2"
        assert tender.title == "DA Testprojekt"
        assert len(tender.positions) == 2
        assert tender.positions[0].kurztext == "Grab aushuben"
        assert tender.positions[0].quantity == Decimal("10.000")


# ---------------------------------------------------------------------------
# 3. Fallback routing + typed failures
# ---------------------------------------------------------------------------


class TestFallbackRouting:
    def test_onlv_routes_to_onlv_path_unchanged(self):
        via_fallback = parse_with_fallback(_ONLV_XML, source_document_id="route")
        direct = parse_onlv(_ONLV_XML, source_document_id="route")
        # tender_id is a random default_factory value — compare everything else.
        old_dump = via_fallback.tender.model_dump(mode="json")
        old_dump.pop("tender_id")
        new_dump = direct.tender.model_dump(mode="json")
        new_dump.pop("tender_id")
        assert old_dump == new_dump
        assert via_fallback.extraction.fields == direct.extraction.fields
        assert via_fallback.extraction.source_format == direct.extraction.source_format

    def test_x31_succeeds_via_fallback_where_trunk_fails(self):
        # The trunk's dialect router sends any <GAEB> root to the DA-XML
        # parser, which cannot find its BoQ shape in an X31 document — this
        # is exactly the gap the fallback adapter closes.
        with pytest.raises(ONLVError):
            parse_onlv(GAEB_X31, source_document_id="gaeb-x31")
        result = parse_with_fallback(GAEB_X31, source_document_id="gaeb-x31")
        assert len(result.tender.positions) == 3

    def test_garbage_raises_onlv_error(self):
        garbage = "that is not XML at all <<<>>>"
        with pytest.raises(ONLVError):
            parse_with_fallback(garbage)
        with pytest.raises(ONLVError):
            parse_gaeb(garbage)

    def test_gaeb_missing_parts_raises_typed_error(self):
        broken = '<GAEB><GAEBInfo Version="X31"/></GAEB>'
        with pytest.raises(ONLVSchemaError):
            parse_gaeb(broken)
        with pytest.raises(ONLVSchemaError):
            parse_with_fallback(broken)

    def test_non_gaeb_root_rejected_typed(self):
        with pytest.raises(ONLVError):
            parse_gaeb("<SomethingElse/>")
