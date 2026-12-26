"""Dialect-adapter regression + safety-line tests (dialect-agnostic ingest).

Covers:
* dialect detection for every known container dialect,
* the GAEB adapters (A2) end-to-end on clean synthetic documents
  (DA-XML, GAEB 2000 P83, GAEB 90 D83),
* the HARD SAFETY LINE: bidder-deferred quantities (QtyTBD / FrMenge /
  X flag), missing kurztext, ordinal overflow and oversized units are
  NEVER fabricated — they escalate typed (ONLVContractEscalationError),
* the typed <onlb> rejection (ONLVUnsupportedDialectError),
* no-regression probes for the legacy <ONLV> path.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from domains.construction.parser_onlv import (
    ONLVDialect,
    detect_dialect,
    parse_onlv,
)
from domains.construction.parser_onlv.errors import (
    ONLVContractEscalationError,
    ONLVSchemaError,
    ONLVUnsupportedDialectError,
)

# ---------------------------------------------------------------------------
# Fixtures (inline; self-contained)
# ---------------------------------------------------------------------------

GAEB_XML = """<?xml version="1.0" encoding="utf-8"?>
<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA83/3.2">
  <GAEBInfo><Version>3.2</Version></GAEBInfo>
  <PrjInfo><NamePrj>Synthetic Project</NamePrj><Cur>EUR</Cur></PrjInfo>
  <Award>
    <AwardInfo><Cur>EUR</Cur></AwardInfo>
    <OWN><Address><Name1>Owner GmbH</Name1></Address></OWN>
    <BoQ>
      <BoQInfo><Name>Synthetic Project</Name></BoQInfo>
      <BoQBody>
        <BoQCtgy RNoPart="01">
          <LblTx><span>Level One</span></LblTx>
          <BoQBody>
            <BoQCtgy RNoPart="01">
              <LblTx><span>Level Two</span></LblTx>
              <BoQBody>
                <Itemlist>
                  <Item RNoPart="001">
                    <Qty>1</Qty><QU>Psch.</QU>
                    <Description><CompleteText>
                      <DetailTxt><Text><p><span>Detailed scope text here.</span></p></Text></DetailTxt>
                      <OutlineText><OutlTxt><TextOutlTxt><span>Short title</span></TextOutlTxt></OutlTxt></OutlineText>
                    </CompleteText></Description>
                  </Item>
                  <Item RNoPart="002">
                    <Qty>2.5</Qty><QU>m3</QU>
                    <Description><CompleteText>
                      <DetailTxt><Text><p><span>Second item detail.</span></p></Text></DetailTxt>
                      <OutlineText><OutlTxt><TextOutlTxt><span>Second title</span></TextOutlTxt></OutlTxt></OutlineText>
                    </CompleteText></Description>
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


def _gaeb_xml_item(item_id: str, extra: str = "") -> str:
    return f"""
        <Item RNoPart="{item_id}">
          {extra}
          <Qty>1</Qty><QU>Stk</QU>
          <Description><CompleteText>
            <DetailTxt><Text><p><span>Detail text.</span></p></Text></DetailTxt>
            <OutlineText><OutlTxt><TextOutlTxt><span>Title {item_id}</span></TextOutlTxt></OutlTxt></OutlineText>
          </CompleteText></Description>
        </Item>"""


def _build_gaeb_xml(items_xml: str) -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA83/3.2">
  <PrjInfo><NamePrj>Overflow Project</NamePrj><Cur>EUR</Cur></PrjInfo>
  <Award>
    <BoQ><BoQInfo><Name>Overflow Project</Name></BoQInfo>
      <BoQBody>
        <BoQCtgy RNoPart="01"><LblTx><span>L1</span></LblTx>
          <BoQBody>
            <BoQCtgy RNoPart="01"><LblTx><span>L2</span></LblTx>
              <BoQBody><Itemlist>{items_xml}</Itemlist></BoQBody>
            </BoQCtgy>
          </BoQBody>
        </BoQCtgy>
      </BoQBody>
    </BoQ>
  </Award>
</GAEB>"""


GAEB_P83 = """#begin[GAEB]
 #begin[PrjInfo]
  [Name]Synthetic P83[end]
  [Wae]EUR[end]
 #end[PrjInfo]
 #begin[Vergabe]
  [DP]83[end]
  #begin[AG]
   #begin[Adresse]
    [Name1]Owner AG[end]
   #end[Adresse]
  #end[AG]
  #begin[LV]
   #begin[LVInfo]
    [Name]Synthetic P83[end]
    #begin[LVGlied]
     [Typ]LVStufe[end]
     [Laenge]2[end]
    #end[LVGlied]
    #begin[LVGlied]
     [Typ]LVStufe[end]
     [Laenge]2[end]
    #end[LVGlied]
    #begin[LVGlied]
     [Typ]Position[end]
     [Laenge]3[end]
    #end[LVGlied]
   #end[LVInfo]
   #begin[LVBereich]
    [OZ]01[end]
    [BezTx]Group One[end]
    #begin[LVBereich]
     [OZ]0101[end]
     [BezTx]Sub Group[end]
     #begin[Position]
      [OZ]0101001[end]
      [Menge]10[end]
      [ME]m2[end]
      #begin[Beschreibung]
       [Langtext]{\\rtf1Long text for item one.}[end]
       [Kurztext]{\\rtf1Item one}[end]
      #end[Beschreibung]
     #end[Position]
     #begin[Position]
      [OZ]0101002[end]
      [Menge]2,5[end]
      [ME]Stk[end]
      #begin[Beschreibung]
       [Kurztext]{\\rtf1Item two}[end]
      #end[Beschreibung]
     #end[Position]
    #end[LVBereich]
   #end[LVBereich]
  #end[LV]
 #end[Vergabe]
#end[GAEB]"""


def _d83_line(rec: str, seq: int) -> str:
    line = rec.ljust(74)
    return f"{line}{seq:06d}\n"


def _build_d83(position_records: list[str]) -> str:
    lines: list[str] = []
    seq = 0

    def add(rec: str) -> None:
        nonlocal seq
        seq += 1
        lines.append(_d83_line(rec, seq))

    add("T0")
    add("00        83L                                                 1122PPP0090")
    add("01Synthetic D83 Project")
    add("02Synthetic D83 Project")
    add("03Owner KG")
    add("08?     Euro")
    add("20")
    add("1101       N")
    add("12Group One")
    add("110101     N")
    add("12Sub Group")
    for rec in position_records:
        add(rec)
        add("25Kurztext placeholder")
        add("26   Detail text line.")
    add("310101")
    add("3101")
    add("99")
    return "".join(lines)


LEGACY_ONLV = """<?xml version="1.0" encoding="UTF-8"?>
<ONLV version="A2063" sprachcode="de">
  <Kopf>
    <Bezeichnung>Legacy Round Trip</Bezeichnung>
    <Auftraggeber>Stadt Linz</Auftraggeber>
  </Kopf>
  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="Hochbau">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="Rohbau">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="03" Bezeichnung="Erdarbeiten">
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

ONLB_BYTES = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<onlb xmlns="http://www.oenorm.at/schema/A2063/2021-03-01">'
    b"<metadaten><programmsystem>ABK8-LB</programmsystem></metadaten>"
    b"</onlb>"
)


# ---------------------------------------------------------------------------
# 1. Dialect detection
# ---------------------------------------------------------------------------


def test_detect_a2063_namespaced_root():
    info = detect_dialect(
        b'<?xml version="1.0"?><onlv xmlns="http://www.oenorm.at/schema/A2063/2021-03-01"/>'
    )
    assert info.dialect is ONLVDialect.A2063_ONLV
    assert info.root_tag == "onlv"
    assert info.namespace == "http://www.oenorm.at/schema/A2063/2021-03-01"


def test_detect_legacy_uppercase_root():
    info = detect_dialect(b'<ONLV version="A2063"><Kopf/></ONLV>')
    assert info.dialect is ONLVDialect.LEGACY_ONLV
    assert info.namespace is None


def test_detect_gaeb_xml_root():
    info = detect_dialect(b'<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA86/3.2"/>')
    assert info.dialect is ONLVDialect.GAEB_XML
    assert info.root_tag == "GAEB"


def test_detect_gaeb_2000_marker():
    info = detect_dialect(b"#begin[GAEB]\n #begin[PrjInfo]\n")
    assert info.dialect is ONLVDialect.GAEB_2000


def test_detect_gaeb_90_line_records():
    # Real D83 files are ANSI/cp1252 (e.g. m³ = 0xB3) — non-UTF8 bytes must
    # select the cp1252 decoding path.
    data = _build_d83(["210101001  NNN         00000001000m\xb3"]).encode("cp1252")
    info = detect_dialect(data)
    assert info.dialect is ONLVDialect.GAEB_90
    assert info.encoding == "cp1252"


def test_detect_onlb_library():
    info = detect_dialect(ONLB_BYTES)
    assert info.dialect is ONLVDialect.ONLB_LIBRARY
    assert info.root_tag == "onlb"


def test_detect_unknown_root():
    info = detect_dialect(b"<something-else/>")
    assert info.dialect is ONLVDialect.UNKNOWN


def test_detect_skips_comments_before_root():
    data = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<!-- toolbox comment with http://example.com/ -->\n"
        b'<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA83/3.2"/>'
    )
    info = detect_dialect(data)
    assert info.dialect is ONLVDialect.GAEB_XML


# ---------------------------------------------------------------------------
# 2. GAEB DA-XML adapter
# ---------------------------------------------------------------------------


def test_gaeb_xml_parses_end_to_end():
    result = parse_onlv(GAEB_XML, source_document_id="t_xml")
    tender = result.tender
    assert tender.title == "Synthetic Project"
    assert tender.auftraggeber == "Owner GmbH"
    assert tender.currency == "EUR"
    assert tender.onlv_version == "GAEB-DA83-3.2"
    assert len(tender.positions) == 2


def test_gaeb_xml_maps_fields_and_provenance():
    result = parse_onlv(GAEB_XML, source_document_id="t_xml")
    first, second = result.tender.positions
    # G-N1 unit canonicalization + G-N4 quantity scale-up. "Psch" canonicalizes
    # onto the contract's 8-char tender alphabet as "PA" (units.py re-spell).
    assert first.unit == "PA"
    assert second.unit == "m³"
    assert first.quantity == Decimal("1.000")
    assert second.quantity == Decimal("2.500")
    # G-N5 deterministic ordinals + original number in citation
    assert first.ordinal == "01"
    assert second.ordinal == "02"
    assert "@RNoPart='001'" in first.citation.clause
    assert "@RNoPart='002'" in second.citation.clause
    # hierarchy: synthesized HG/OG 00 + real LG/ULG codes, no phantom ULG
    paths = [n.path for n in result.tender.hierarchy.nodes]
    assert ("00",) in paths
    assert ("00", "00") in paths
    assert ("00", "00", "01") in paths
    assert ("00", "00", "01", "01") in paths
    assert ("00", "00", "01", "00") not in paths


def test_gaeb_xml_string_input_matches_path_semantics():
    via_str = parse_onlv(GAEB_XML, source_document_id="t_str")
    assert len(via_str.tender.positions) == 2


# ---------------------------------------------------------------------------
# 3. GAEB 2000 (P83) adapter
# ---------------------------------------------------------------------------


def test_gaeb_2000_parses_end_to_end():
    result = parse_onlv(GAEB_P83, source_document_id="t_p83")
    tender = result.tender
    assert tender.title == "Synthetic P83"
    assert tender.auftraggeber == "Owner AG"
    assert tender.onlv_version == "GAEB-2000-P83"
    first, second = tender.positions
    assert first.quantity == Decimal("10.000")
    assert second.quantity == Decimal("2.500")  # comma decimal accepted
    assert first.kurztext == "Item one"
    assert "{\\rtf1" not in (first.langtext or "")
    assert first.langtext == "Long text for item one."
    assert "@RNoPart='0101001'" in first.citation.clause


# ---------------------------------------------------------------------------
# 4. GAEB 90 (D83) adapter
# ---------------------------------------------------------------------------


def test_gaeb_90_parses_end_to_end_with_implied_decimals():
    d83 = _build_d83(
        [
            "210101001  NNN         00000001000Flat",
            "210101002  NNN         00000250000m3",
        ]
    )
    result = parse_onlv(d83, source_document_id="t_d83")
    tender = result.tender
    assert tender.title == "Synthetic D83 Project"
    assert tender.auftraggeber == "Owner KG"
    assert tender.currency == "EUR"
    assert tender.onlv_version.startswith("GAEB-90-D83")
    first, second = tender.positions
    # 11 digits with 3 IMPLIED decimals — never a 1000x lie
    assert first.quantity == Decimal("1.000")
    assert second.quantity == Decimal("250.000")
    assert first.unit == "Flat"
    assert first.kurztext == "Kurztext placeholder"
    assert first.langtext == "Detail text line."
    assert "@RNoPart='0101001'" in first.citation.clause


# ---------------------------------------------------------------------------
# 5. SAFETY LINE — bidder-deferred quantities never become 0.000
# ---------------------------------------------------------------------------


def test_gaeb_xml_qty_tbd_escalates_not_fabricates():
    xml = _build_gaeb_xml(_gaeb_xml_item("001", extra="<QtyTBD>Yes</QtyTBD>"))
    with pytest.raises(ONLVContractEscalationError) as excinfo:
        parse_onlv(xml, source_document_id="t_tbd")
    assert "Position.quantity" in str(excinfo.value)


def test_gaeb_2000_frmenge_escalates_not_fabricates():
    p83 = GAEB_P83.replace("[Menge]10[end]", "[FrMenge]J[end]")
    with pytest.raises(ONLVContractEscalationError) as excinfo:
        parse_onlv(p83, source_document_id="t_frmenge")
    assert "Position.quantity" in str(excinfo.value)


def test_gaeb_90_x_flag_escalates_not_fabricates():
    d83 = _build_d83(["210101001  NNN       X            m3"])
    with pytest.raises(ONLVContractEscalationError) as excinfo:
        parse_onlv(d83, source_document_id="t_xflag")
    assert "Position.quantity" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 6. SAFETY LINE — missing / oversized kurztext escalates
# ---------------------------------------------------------------------------


def test_gaeb_xml_missing_kurztext_escalates():
    item = """<Item RNoPart="001">
          <Qty>1</Qty><QU>Stk</QU>
          <Description><CompleteText>
            <DetailTxt><Text><p><span>Only detail.</span></p></Text></DetailTxt>
          </CompleteText></Description>
        </Item>"""
    with pytest.raises(ONLVContractEscalationError) as excinfo:
        parse_onlv(_build_gaeb_xml(item), source_document_id="t_nokurz")
    assert "Position.kurztext" in str(excinfo.value)


def test_gaeb_xml_overlong_kurztext_escalates_not_truncated():
    long_title = "X" * 61
    item = f"""<Item RNoPart="001">
          <Qty>1</Qty><QU>Stk</QU>
          <Description><CompleteText>
            <OutlineText><OutlTxt><TextOutlTxt><span>{long_title}</span></TextOutlTxt></OutlTxt></OutlineText>
          </CompleteText></Description>
        </Item>"""
    with pytest.raises(ONLVContractEscalationError) as excinfo:
        parse_onlv(_build_gaeb_xml(item), source_document_id="t_long")
    assert "Position.kurztext" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 7. Contract-capacity conflicts escalate
# ---------------------------------------------------------------------------


def test_gaeb_xml_ordinal_overflow_escalates():
    items = "".join(_gaeb_xml_item(f"{i:03d}") for i in range(1, 101))
    with pytest.raises(ONLVContractEscalationError) as excinfo:
        parse_onlv(_build_gaeb_xml(items), source_document_id="t_overflow")
    assert "Position.ordinal" in str(excinfo.value)


def test_gaeb_xml_unit_too_long_escalates():
    # "Kilogramm" now canonicalizes to "kg" (legal 8-char alphabet), so the
    # escalation needs an UNKNOWN long spelling: unknown units pass through
    # verbatim, and >8 chars then violates the Position.unit contract.
    item = _gaeb_xml_item("001").replace("<QU>Stk</QU>", "<QU>Sackmeter</QU>")
    with pytest.raises(ONLVContractEscalationError) as excinfo:
        parse_onlv(_build_gaeb_xml(item), source_document_id="t_unit")
    assert "Position.unit" in str(excinfo.value)


def test_gaeb_xml_unknown_currency_escalates():
    xml = GAEB_XML.replace("<Cur>EUR</Cur>", "<Cur>¤</Cur>", 1)
    with pytest.raises(ONLVContractEscalationError) as excinfo:
        parse_onlv(xml, source_document_id="t_cur")
    assert "currency" in str(excinfo.value).lower()


# ---------------------------------------------------------------------------
# 8. Typed <onlb> rejection
# ---------------------------------------------------------------------------


def test_onlb_rejected_with_typed_unsupported_dialect_error(tmp_path):
    p = tmp_path / "lib.onlb"
    p.write_bytes(ONLB_BYTES)
    with pytest.raises(ONLVUnsupportedDialectError) as excinfo:
        parse_onlv(p)
    assert isinstance(excinfo.value, ONLVSchemaError)
    assert "onlb" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 9. No regression: legacy <ONLV> round-trip grammar still parses
# ---------------------------------------------------------------------------


def test_legacy_onlv_still_parses():
    result = parse_onlv(LEGACY_ONLV, source_document_id="t_legacy")
    tender = result.tender
    assert tender.title == "Legacy Round Trip"
    assert len(tender.positions) == 1
    pos = tender.positions[0]
    assert pos.hauptgruppe == "01"
    assert pos.leistungsgruppe == "03"
    assert pos.quantity == Decimal("250.000")


def test_legacy_onlv_via_file_path(tmp_path):
    p = tmp_path / "legacy.onlv"
    p.write_text(LEGACY_ONLV, encoding="utf-8")
    result = parse_onlv(p)
    assert result.tender.title == "Legacy Round Trip"
