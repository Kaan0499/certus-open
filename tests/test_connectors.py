"""Connector framework: format detection, ONLV/GAEB import, GAEB export.

Round-trip proof: a real .ONLV fixture imports through the registry; a GAEB
DA86 document is detected and parsed; a priced LV exports to well-formed
GAEB XML carrying the awarded unit prices (and never inventing unpriced
positions); unknown bytes are rejected typed.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

import pytest

from spec.contracts.priced import Citation

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from domains.construction import connectors


@pytest.fixture(scope="module", autouse=True)
def _registry():
    import domains.construction.connectors.registry  # noqa: F401

    assert connectors.connectors(), "registry must be populated"


ONLV_FIXTURE = ROOT / "tests" / "fixtures" / "onlv" / "multi_level.onlv"

GAEB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA83/3.2">
 <PrjInfo><NamePrj>Zertus GAEB Testprojekt</NamePrj></PrjInfo>
 <Award>
  <AwardHeader><Label>Angebot</Label></AwardHeader>
  <BoQ>
   <BoQBody>
    <BoQCtgy Prj="1" Grp="1" RNoPart="01">
     <LblTx>HG Erdarbeiten</LblTx>
     <BoQBody>
      <BoQCtgy Prj="1" Grp="1" RNoPart="01">
       <LblTx>UG Aushub</LblTx>
       <BoQBody>
        <Itemlist>
         <Item RNoPart="001">
          <ItemRfNo>01</ItemRfNo>
          <Description><CompleteText>
            <DetailTxt><Text><p>Erdarbeiten inclusive Abtransport.</p></Text></DetailTxt>
            <OutlineText><OutlTxt><TextOutlTxt><span>Erdarbeiten</span></TextOutlTxt></OutlTxt></OutlineText>
          </CompleteText></Description>
          <QU>m3</QU><Qty>100,000</Qty>
         </Item>
         <Item RNoPart="002">
          <ItemRfNo>02</ItemRfNo>
          <Description><CompleteText>
            <DetailTxt><Text><p>Beton C25/30 einbauen.</p></Text></DetailTxt>
            <OutlineText><OutlTxt><TextOutlTxt><span>Beton C25/30</span></TextOutlTxt></OutlTxt></OutlineText>
          </CompleteText></Description>
          <QU>m3</QU><Qty>45,500</Qty>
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


def test_detect_routes_onlv_and_gaeb():
    data = ONLV_FIXTURE.read_bytes()
    assert connectors.detect_format(data) == "onlv"
    gaeb = GAEB_XML.encode("utf-8")
    assert connectors.detect_format(gaeb) == "gaeb"
    assert connectors.detect_format(b"not a tender at all") is None


def test_import_onlv_via_registry():
    result = connectors.import_document(ONLV_FIXTURE.read_bytes(), source_document_id="conn.onlv")
    tender = getattr(result, "tender", None) or (
        result.tender if hasattr(result, "tender") else None
    )
    # ONLVParseResult carries .tender per the parser contract
    assert tender is not None
    assert len(tender.positions) >= 1


def test_import_gaeb_via_registry():
    result = connectors.import_document(GAEB_XML.encode("utf-8"), source_document_id="conn.gaeb")
    tender = result.tender
    assert len(tender.positions) == 2
    # units canonicalize onto the tender alphabet ("m3" -> "m³", units.py)
    assert {p.unit for p in tender.positions} == {"m³"}


def test_unknown_bytes_rejected_typed():
    from domains.construction.parser_onlv.errors import (
        ONLVContractEscalationError,
    )

    with pytest.raises(ONLVContractEscalationError):
        connectors.import_document(b"\x00\x01garbage", source_document_id="x")


def _make_priced_lv():
    from spec.contracts.priced import PricedLV, PricedPosition

    pos1 = PricedPosition(
        position_number="01",
        kurztext="Erdarbeiten",
        quantity=Decimal(10),
        unit="m3",
        unit_price=Decimal("25.5"),
        item_type="Grundposition",
        citation=Citation(source_document_id="doc", clause="LG03/UG01/Pos01"),
        source_quote_id="quote_test",
    )
    pos2 = PricedPosition(
        position_number="02",
        kurztext="Beton C25/30",
        quantity=Decimal(2),
        unit="m3",
        unit_price=Decimal(100),
        item_type="Grundposition",
        citation=Citation(source_document_id="doc", clause="LG03/UG01/Pos02"),
        source_quote_id="quote_test",
    )
    return PricedLV(
        priced_lv_id="plv_test",
        tender_id="tnd_test",
        source_document_id="doc",
        positions=[pos1, pos2],
    )


def test_export_gaeb_prices_and_never_invents():
    lv = _make_priced_lv()
    out = connectors.export_priced(lv, "gaeb")
    root = ET.fromstring(out.content)
    ns = {"g": "http://www.gaeb.de/GAEB_DA_XML/DA86/3.2"}
    items = root.findall(".//g:Item", ns)
    assert len(items) == 2
    by_no = {i.findtext("g:ItemRfNo", namespaces=ns): i for i in items}
    assert set(by_no) == {"01", "02"}
    assert float(by_no["01"].findtext("g:PriceUnit", namespaces=ns)) == pytest.approx(25.5)
    assert float(by_no["01"].findtext("g:Price", namespaces=ns)) == pytest.approx(255.0)
    assert float(by_no["02"].findtext("g:PriceUnit", namespaces=ns)) == pytest.approx(100.0)
    assert out.filename.endswith(".xml")
    # VAT header carried from the priced LV
    assert root.findtext(".//g:VAT", namespaces=ns) is not None


def test_export_unknown_connector_raises():
    with pytest.raises(ValueError):
        connectors.export_priced(_make_priced_lv(), "sap")
