"""T09 sibling tests: GAEB DA86 priced-offer export.

Mirrors tests/test_t09_export_onlv.py for the export_gaeb module:

- DA86 shape: GAEB root in the DA-XML namespace, GAEBInfo, Award/DP=86,
  BoQInfo with BoQBkdn + Totals, nested BoQCtgy hierarchy, one <Item> per
  position with Qty/QU/UP/IT and the CompleteText description.
- Austrian number formatting (comma, 3dp quantities, 2dp prices).
- THE WRITE GATE (defense in depth): a priced DA86 offer is ALWAYS an
  award-side bid document, so even pure string serialization refuses to run
  without a passed ComplianceReport (the ONLV string path is ungated because
  it is the T01-inverse test path; DA86 has no such inverse).
- verify_export: DA86 shape + price survival to the cent (UP and IT).
- API endpoint: flag-gated (gaeb_export, off -> 404), identical
  gate/approver semantics as the .ONLV export (409 blocked, 403 without
  human confirmation, 404 unknown tender).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

import pytest

from domains.construction.export_gaeb import (
    GAEB_NS,
    ExportGateNotPassedError,
    export_gaeb,
    verify_export,
)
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
# Helpers (mirror of tests/test_t09_export_onlv.py)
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
) -> Position:
    kwargs: dict[str, Any] = {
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


def _passed_report(tender: StructuredTender) -> ComplianceReport:
    return ComplianceReport(
        tender_id=tender.tender_id,
        subject_id="plv_1",
        subject_type="PricedLV",
        rules_run=["R1", "R2", "R4"],
        violations=[],
    )


def _blocked_report(tender: StructuredTender) -> ComplianceReport:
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


# ---------------------------------------------------------------------------
# DA86 shape
# ---------------------------------------------------------------------------


class TestDa86Shape:
    def test_root_namespace_and_header(self) -> None:
        """Root is GAEB in the DA-XML namespace with GAEBInfo + PrjInfo."""
        tender = _tender([_pos()])
        xml_str = export_gaeb(tender, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        assert root.tag == f"{{{GAEB_NS}}}GAEB"
        assert xml_str.startswith("<?xml")
        info = root.find(f"{{{GAEB_NS}}}GAEBInfo")
        assert info is not None
        assert info.findtext(f"{{{GAEB_NS}}}Version") == "3.2"
        prj = root.find(f"{{{GAEB_NS}}}PrjInfo")
        assert prj is not None
        assert prj.findtext(f"{{{GAEB_NS}}}NamePrj") == "Test Tender"
        assert prj.findtext(f"{{{GAEB_NS}}}Cur") == "EUR"

    def test_award_declares_da86(self) -> None:
        """Award/DP is 86 (the DA86 phase marker)."""
        tender = _tender([_pos()])
        xml_str = export_gaeb(tender, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        dp = root.find(f"{{{GAEB_NS}}}Award/{{{GAEB_NS}}}DP")
        assert dp is not None
        assert (dp.text or "").strip() == "86"

    def test_own_address_when_auftraggeber(self) -> None:
        """The contracting authority is written into Award/OWN/Address/Name1."""
        tender = _tender([_pos()])
        tender.auftraggeber = "Stadt Linz - Magistrat"
        xml_str = export_gaeb(tender, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        name1 = root.find(
            f"{{{GAEB_NS}}}Award/{{{GAEB_NS}}}OWN/{{{GAEB_NS}}}Address/{{{GAEB_NS}}}Name1"
        )
        assert name1 is not None
        assert name1.text == "Stadt Linz - Magistrat"

    def test_no_own_without_auftraggeber(self) -> None:
        tender = _tender([_pos()])
        xml_str = export_gaeb(tender, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        assert root.find(f"{{{GAEB_NS}}}Award/{{{GAEB_NS}}}OWN") is None

    def test_hierarchy_nests_as_boqctgy(self) -> None:
        """All four group levels nest as BoQCtgy with RNoPart + LblTx."""
        positions = [
            _pos(hg="01", og="02", lg="03", ulg="04", ordinal="01", kurztext="Aushub"),
        ]
        tender = _tender(positions)
        xml_str = export_gaeb(tender, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        categories = root.findall(f".//{{{GAEB_NS}}}BoQCtgy")
        assert [c.get("RNoPart") for c in categories] == ["01", "02", "03", "04"]
        assert categories[0].findtext(f"{{{GAEB_NS}}}LblTx/{{{GAEB_NS}}}span") is not None

    def test_item_fields(self) -> None:
        """One Item per position: RNoPart, Qty (3dp), QU, Kurztext in CompleteText."""
        positions = [_pos(ordinal="01", quantity=Decimal("250.000"), unit="m3")]
        tender = _tender(positions)
        xml_str = export_gaeb(tender, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        item = root.find(f".//{{{GAEB_NS}}}Item")
        assert item is not None
        assert item.get("RNoPart") == "01"
        assert item.findtext(f"{{{GAEB_NS}}}Qty") == "250,000"
        assert item.findtext(f"{{{GAEB_NS}}}QU") == "m3"
        span = item.findtext(
            f"{{{GAEB_NS}}}Description/{{{GAEB_NS}}}CompleteText"
            f"/{{{GAEB_NS}}}OutlineText/{{{GAEB_NS}}}OutlTxt"
            f"/{{{GAEB_NS}}}TextOutlTxt/{{{GAEB_NS}}}span"
        )
        assert span == "Testarbeiten"

    def test_langtext_in_detailtxt(self) -> None:
        positions = [_pos(ordinal="01", kurztext="Spezialpflaster", langtext="Granit 8cm verlegen")]
        tender = _tender(positions)
        xml_str = export_gaeb(tender, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        detail = root.find(f".//{{{GAEB_NS}}}DetailTxt/{{{GAEB_NS}}}Text/{{{GAEB_NS}}}span")
        assert detail is not None
        assert detail.text == "Granit 8cm verlegen"

    def test_lb_reference_in_stlno(self) -> None:
        positions = [_pos(lb_reference="LB-HB 010")]
        tender = _tender(positions)
        xml_str = export_gaeb(tender, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        stl = root.find(f".//{{{GAEB_NS}}}StLNo")
        assert stl is not None
        assert stl.text == "LB-HB 010"


# ---------------------------------------------------------------------------
# Priced data: UP/IT + Totals
# ---------------------------------------------------------------------------


class TestPricedData:
    def test_unit_price_and_line_total(self) -> None:
        """UP (2dp) and IT (quantity x EP) in Austrian format."""
        positions = [_pos(ordinal="01", quantity=Decimal("10.000"))]
        tender = _tender(positions)
        priced = _priced_lv(tender, prices={"01.01.01.01.01": Decimal("25.50")})
        xml_str = export_gaeb(tender, priced_lv=priced, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        item = root.find(f".//{{{GAEB_NS}}}Item")
        assert item is not None
        assert item.findtext(f"{{{GAEB_NS}}}UP") == "25,50"
        assert item.findtext(f"{{{GAEB_NS}}}IT") == "255,00"

    def test_totals_block(self) -> None:
        """The BoQInfo/Totals block mirrors the PricedLV money rules."""
        positions = [_pos(ordinal="01", quantity=Decimal("10.000"))]
        tender = _tender(positions)
        priced = _priced_lv(tender, prices={"01.01.01.01.01": Decimal("25.50")})
        xml_str = export_gaeb(tender, priced_lv=priced, export_report=_passed_report(tender))
        root = ET.fromstring(xml_str)
        totals = root.find(f".//{{{GAEB_NS}}}Totals")
        assert totals is not None
        assert totals.findtext(f"{{{GAEB_NS}}}Total") == "255,00"
        assert totals.findtext(f"{{{GAEB_NS}}}TotalNet") == "255,00"
        assert totals.findtext(f"{{{GAEB_NS}}}VAT") == "20,00"
        assert totals.findtext(f"{{{GAEB_NS}}}VATAmount") == "51,00"
        assert totals.findtext(f"{{{GAEB_NS}}}TotalGross") == "306,00"

    def test_no_prices_without_priced_lv(self) -> None:
        """An unpriced export carries no UP/IT and no Totals block."""
        tender = _tender([_pos()])
        xml_str = export_gaeb(tender)
        root = ET.fromstring(xml_str)
        assert root.find(f".//{{{GAEB_NS}}}UP") is None
        assert root.find(f".//{{{GAEB_NS}}}IT") is None
        assert root.find(f".//{{{GAEB_NS}}}Totals") is None


# ---------------------------------------------------------------------------
# THE WRITE GATE (self-gated like export_onlv, but also on the string path)
# ---------------------------------------------------------------------------


class TestWriteGate:
    def test_priced_string_export_refused_without_report(self) -> None:
        """A priced DA86 offer never leaves the write path ungated."""
        tender = _tender([_pos()])
        priced = _priced_lv(tender)
        with pytest.raises(ExportGateNotPassedError):
            export_gaeb(tender, priced_lv=priced)

    def test_priced_export_refused_on_blocked_report(self) -> None:
        tender = _tender([_pos()])
        priced = _priced_lv(tender)
        with pytest.raises(ExportGateNotPassedError):
            export_gaeb(
                tender,
                priced_lv=priced,
                export_report=_blocked_report(tender),
            )

    def test_priced_export_allowed_with_passed_report(self) -> None:
        tender = _tender([_pos()])
        priced = _priced_lv(tender)
        xml_str = export_gaeb(tender, priced_lv=priced, export_report=_passed_report(tender))
        assert GAEB_NS in xml_str

    def test_unpriced_export_ungated(self) -> None:
        """An unpriced export is not a bid file and needs no gate evidence."""
        tender = _tender([_pos()])
        xml_str = export_gaeb(tender, export_report=None)
        assert "<GAEB" in xml_str


# ---------------------------------------------------------------------------
# verify_export: DA86 shape + price survival
# ---------------------------------------------------------------------------


class TestVerifyExport:
    def _exported(self) -> tuple[StructuredTender, PricedLV, str]:
        tender = _tender(
            [
                _pos(ordinal="01", quantity=Decimal("10.000"), kurztext="Aushub"),
                _pos(ordinal="02", quantity=Decimal("2.500"), kurztext="Verdichtung"),
            ]
        )
        priced = _priced_lv(
            tender,
            prices={"01.01.01.01.01": Decimal("25.50"), "01.01.01.01.02": Decimal("8.00")},
        )
        xml_str = export_gaeb(tender, priced_lv=priced, export_report=_passed_report(tender))
        return tender, priced, xml_str

    def test_clean_export_verifies(self) -> None:
        tender, priced, xml_str = self._exported()
        assert verify_export(xml_str, tender, priced) == []

    def test_tampered_unit_price_is_ko(self) -> None:
        tender, priced, xml_str = self._exported()
        tampered = xml_str.replace("<UP>25,50</UP>", "<UP>9,99</UP>")
        violations = verify_export(tampered, tender, priced)
        assert violations
        assert all(v.code == "GAEB_ROUNDTRIP" for v in violations)
        assert all(v.severity is Severity.KO for v in violations)

    def test_missing_price_is_ko(self) -> None:
        tender, priced, xml_str = self._exported()
        stripped = xml_str.replace("<UP>8,00</UP>", "")
        violations = verify_export(stripped, tender, priced)
        assert any(v.position_number == "01.01.01.01.02" for v in violations)

    def test_malformed_xml_is_ko_never_raises(self) -> None:
        tender, priced, _ = self._exported()
        violations = verify_export("<not-xml", tender, priced)
        assert len(violations) == 1
        assert violations[0].severity is Severity.KO

    def test_unpriced_verify_checks_shape_only(self) -> None:
        tender = _tender([_pos()])
        xml_str = export_gaeb(tender)
        assert verify_export(xml_str, tender, None) == []


# ---------------------------------------------------------------------------
# API endpoint: flag gate + approver semantics (mirror of TestExport in
# tests/test_api_surface.py)
# ---------------------------------------------------------------------------


def _upload_multipart(client: Any) -> dict:
    from tests.test_api_surface import ONLV

    with open(ONLV, "rb") as fh:
        resp = client.post(
            "/api/v1/tenders/upload",
            files={"file": ("multi_level.onlv", fh, "application/xml")},
        )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _run_to_gate(client: Any, pipe_id: str) -> None:
    from tests.test_api_surface import REPLY_TEXT, SUPPLIER

    r1 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={"suppliers": [SUPPLIER], "replies": []},
    )
    assert r1.status_code == 200, r1.text
    request_ids = r1.json()["request_ids"]
    r2 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={
            "suppliers": [SUPPLIER],
            "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in request_ids],
        },
    )
    assert r2.status_code == 200, r2.text


class TestGaebEndpoint:
    def test_flag_off_is_404(self, make_app, monkeypatch: pytest.MonkeyPatch) -> None:
        """The gaeb_export flag is a dark launch: off -> 404 (billing pattern)."""
        monkeypatch.setenv("CERTUS_FLAG_GAEB_EXPORT", "0")
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        resp = client.post(
            f"/api/v1/tenders/{pipe_id}/export/gaeb",
            json={"approved_by": "hans@certus.example.com"},
        )
        assert resp.status_code == 404

    def test_export_returns_da86_offer(self, make_app) -> None:
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        resp = client.post(
            f"/api/v1/tenders/{pipe_id}/export/gaeb",
            json={"approved_by": "hans@certus.example.com"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["filename"].endswith(".X86")
        assert body["content"].startswith("<?xml")
        assert "http://www.gaeb.de/GAEB_DA_XML/DA86/3.2" in body["content"]
        assert "<UP>" in body["content"]
        assert "<IT>" in body["content"]
        assert "report" in body

    def test_export_refused_without_human_confirmation(self, make_app) -> None:
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        resp = client.post(
            f"/api/v1/tenders/{pipe_id}/export/gaeb",
            json={"approved_by": ""},
        )
        assert resp.status_code == 422

    def test_export_blocked_ko_is_409(self, make_app) -> None:
        client = make_app(passed=False)
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        resp = client.post(
            f"/api/v1/tenders/{pipe_id}/export/gaeb",
            json={"approved_by": "hans@certus.example.com"},
        )
        assert resp.status_code == 409
        assert "KO" in resp.json()["detail"]

    def test_export_unknown_tender_is_404(self, make_app) -> None:
        client = make_app()
        resp = client.post(
            "/api/v1/tenders/nope/export/gaeb",
            json={"approved_by": "hans@certus.example.com"},
        )
        assert resp.status_code == 404
