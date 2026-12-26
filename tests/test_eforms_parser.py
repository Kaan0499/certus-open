"""Phase 4 eForms parser tests (EU 2019/1780 UBL XML fixture)."""

from __future__ import annotations

import pytest

from core.data_ingestion.eforms_parser import parse_eforms_xml
from db.models.enums import NoticeSource

EFORMS_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<efac:Notice xmlns:efac="https://data.europa.eu/a4g/ontology"
             xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
             xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2">
  <cbc:ID>AT-2026-98765</cbc:ID>
  <cbc:IssueDate>2026-07-01</cbc:IssueDate>
  <cac:ContractingParty>
    <cac:Party>
      <cac:PartyName><cbc:Name>Stadt Wien — MA 29</cbc:Name></cac:PartyName>
      <cac:PartyIdentification><cbc:ID>AT-123456</cbc:ID></cac:PartyIdentification>
    </cac:Party>
  </cac:ContractingParty>
  <cac:ProcurementProject>
    <cbc:ID>P-2026-00042</cbc:ID>
    <cbc:Name>Brückensanierung Donaukanal</cbc:Name>
    <cbc:Description>Sanierung der Brücke über den Donaukanal inkl. Fahrbahnbelag.</cbc:Description>
    <cac:ProcurementProcess>
      <cbc:ProcedureCode listName="procedure-type">open</cbc:ProcedureCode>
    </cac:ProcurementProcess>
    <cac:BudgetAmount>
      <cbc:EstimatedOverallContractAmount currencyID="EUR">3800000.00</cbc:EstimatedOverallContractAmount>
    </cac:BudgetAmount>
    <cac:MainCommodityClassification>
      <cbc:ItemClassificationCode listName="cpv">45221119</cbc:ItemClassificationCode>
    </cac:MainCommodityClassification>
  </cac:ProcurementProject>
  <cac:TenderingTerms>
    <cac:TenderDeadlinePeriod>
      <cbc:EndDate>2026-08-15</cbc:EndDate>
    </cac:TenderDeadlinePeriod>
  </cac:TenderingTerms>
  <cac:Result>
    <cac:WinningParty>
      <cac:Party>
        <cac:PartyName><cbc:Name>Baufirma Hubex GmbH</cbc:Name></cac:PartyName>
      </cac:Party>
    </cac:WinningParty>
  </cac:Result>
</efac:Notice>
"""


def test_parse_eforms_extracts_business_fields() -> None:
    notice = parse_eforms_xml(
        EFORMS_FIXTURE.encode("utf-8"), source_url="https://ted.europa.eu/AT-2026-98765"
    )
    assert notice is not None
    assert notice.source == NoticeSource.EFORMS
    assert notice.notice_id == "AT-2026-98765"
    assert notice.title == "Brückensanierung Donaukanal"
    assert "Fahrbahnbelag" in (notice.description or "")
    assert notice.cpv_codes == ["45221119"]  # construction (45xxxxxx)
    assert notice.estimated_value is not None
    assert float(notice.estimated_value) == 3800000.0
    assert notice.currency == "EUR"
    assert notice.procedure_type is not None
    assert notice.procedure_type.value == "open"
    assert notice.deadline is not None
    assert notice.publication_date is not None
    assert notice.contracting_authority is not None
    assert notice.contracting_authority.name == "Stadt Wien — MA 29"
    assert notice.contracting_authority.identifier == "AT-123456"
    assert (notice.award_result or {}).get("winner_name") == "Baufirma Hubex GmbH"
    assert notice.country == "AT"


def test_parse_eforms_skips_non_construction() -> None:
    xml = EFORMS_FIXTURE.replace("45221119", "72000000")
    assert parse_eforms_xml(xml.encode("utf-8")) is None


def test_parse_eforms_skips_missing_title() -> None:
    xml = EFORMS_FIXTURE.replace("<cbc:Name>Brückensanierung Donaukanal</cbc:Name>", "")
    assert parse_eforms_xml(xml.encode("utf-8")) is None


def test_parse_eforms_handles_malformed_xml() -> None:
    assert parse_eforms_xml(b"<not-xml") is None


def test_parse_eforms_below_threshold() -> None:
    xml = EFORMS_FIXTURE.replace("3800000.00", "250000.00")
    notice = parse_eforms_xml(xml.encode("utf-8"))
    assert notice is not None
    assert notice.threshold_type is not None
    assert notice.threshold_type.value == "national"


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
