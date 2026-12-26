"""WS-3 conformance suite: DATEV EXTF + SAP OData/IDoc.

Sample provenance (honesty first):
- DATEV samples are SYNTHESIZED strictly per the publicly documented EXTF
  structural rules; no proprietary DATEV material is in the repo.
- SAP OData responses follow the documented OData V2 envelope; IDoc files use
  a MARKED-SYNTHETIC ORDERS05-style layout.
Every conformance claim that needs real partner material is listed in
CERTIFICATION_READINESS.md instead of being asserted here.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from domains.construction import connectors
from domains.construction.connectors import registry  # noqa: F401


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _make_priced_lv():
    from spec.contracts.priced import Citation, PricedLV, PricedPosition

    def pos(number: str, text: str, qty: Decimal, price: Decimal | None):
        return PricedPosition(
            position_number=number,
            kurztext=text,
            quantity=qty,
            unit="m3",
            unit_price=price,
            item_type="Grundposition",
            citation=Citation(source_document_id="doc", clause=f"LG03/UG01/Pos{number}"),
            source_quote_id="quote_test",
        )

    return PricedLV(
        priced_lv_id="plv_test",
        tender_id="tnd_test",
        source_document_id="doc",
        positions=[
            pos("01", "Erdarbeiten", Decimal(10), Decimal("25.5")),
            pos("02", "Beton C25/30", Decimal(2), Decimal(100)),
        ],
    )


def _synth_extf_booking(rows: list[list[str]]) -> bytes:
    """A SYNTHESIZED EXTF Buchungsstapel per the public structural rules."""
    header = '"EXTF";700;"Buchungsstapel";16;230820261200;"TESTER";"";"";"";"sample"'
    cols = (
        "Umsatz (ohne Soll/Haben-Kz)",
        "Soll/Haben-Kennzeichen",
        "Konto",
        "Gegenkonto (ohne BU-Schluessel)",
        "Belegfeld 1",
        "Buchungstext",
    )
    lines = [header, ";".join('"' + c + '"' for c in cols)]
    lines += [";".join('"' + v + '"' for v in r) for r in rows]
    return ("\r\n".join(lines) + "\r\n").encode("cp1252")


SYNTHETIC_IDOC = "01EDIDC 000001ORDERS05ORDR\n02E2EDK01001 47000112345.00\n03E2EDP01001 00001010.000            MATERIAL001   255.00"


# ==========================================================================
# DATEV
# ==========================================================================
class TestDatevConformance:
    def test_export_produces_extf_structure(self):
        from domains.construction.connectors import export_priced
        from domains.construction.connectors.datev_format import parse_extf

        out = export_priced(_make_priced_lv(), "datev")
        assert out.format_name == "datev"
        doc = parse_extf(out.content)  # must round-trip cleanly
        assert doc["header"]["file_version"] == "700"
        assert doc["header"]["format_name"] == "Buchungsstapel"
        assert len(doc["rows"]) == 2  # one booking per priced pos

    def test_amounts_and_references_match_award(self):
        from domains.construction.connectors import export_priced
        from domains.construction.connectors.datev_format import parse_extf

        doc = parse_extf(export_priced(_make_priced_lv(), "datev").content)
        by_ref = {r["document_ref"]: r for r in doc["rows"]}
        assert by_ref["01"]["amount"] == 255.0  # 10 * 25.5
        assert by_ref["01"]["amount_raw"] == "255,00"
        assert by_ref["02"]["amount"] == 200.0  # 2 * 100

    def test_every_position_gets_exactly_one_booking(self):
        """Frozen contracts only carry PRICED positions - so the batch must
        book every position exactly once (nothing dropped, nothing invented)."""
        lv = _make_priced_lv()
        out = connectors.export_priced(lv, "datev")
        from domains.construction.connectors.datev_format import parse_extf

        doc = parse_extf(out.content)
        assert {r["document_ref"] for r in doc["rows"]} == {"01", "02"}
        assert not any("unpriced" in n for n in out.notes)

    def test_import_of_extf_escalates_typed(self):
        """EXTF bytes are accounting data - offering them as a tender is a
        typed escalation, never a silent misparse (framework safety line)."""
        from domains.construction.connectors import detect_format
        from domains.construction.parser_onlv.errors import ONLVContractEscalationError

        sample = _synth_extf_booking([["255,00+", "S", "10000", "4000", "01", "Erdarbeiten"]])
        assert detect_format(sample) == "datev"
        with pytest.raises(ONLVContractEscalationError, match="EXTF"):
            from domains.construction.connectors import import_document

            import_document(sample, source_document_id="x")

    def test_parse_rejects_bad_timestamp_and_magic(self):
        from domains.construction.connectors.datev_format import (
            DatevError,
            DatevHeader,
            parse_extf,
        )

        header = DatevHeader(generated_at="230820261200").render()
        row = ("255,00".rjust(10) + "S" + "10000".ljust(9) + "4000".ljust(9)).ljust(256)
        good_ts = (header + "\r\n" + row + "\r\n").encode("cp1252")
        bad_ts = good_ts.replace(b"230820261200", b"NOTATIMESXYZ")
        with pytest.raises(DatevError, match="timestamp"):
            parse_extf(bad_ts)
        no_magic = b"NOPF" + good_ts[4:]
        with pytest.raises(DatevError, match="magic"):
            parse_extf(no_magic)

    def test_quoting_roundtrip_embedded_quotes(self):
        from domains.construction.connectors.datev_format import extf_escape

        tricky = 'Bau "Am Berg" GmbH'
        # embedded quotes are doubled, whole value wrapped
        assert extf_escape(tricky) == '"Bau ""Am Berg"" GmbH"'
        assert extf_escape("plain") == '"plain"'


# ==========================================================================
# SAP OData
# ==========================================================================
class _FakeRequest:
    """Records calls; returns a documented-shape OData V2 envelope."""

    def __init__(self, body: dict, status: int = 200):
        self.calls = []
        self._body = body
        self._status = status

    def __call__(self, method, url, *, json=None, params=None, json_override=None):
        self.calls.append(
            {"method": method, "url": url, "params": params, "payload": json_override or json}
        )
        return self._status, self._body


_ODATA_SAMPLE = {  # documented V2 envelope: d.results
    "d": {
        "results": [
            {"__metadata": {"uri": "x"}, "Vendor": "0001000010", "PurchaseOrder": "4500000001"},
            {"Vendor": "0001000011", "PurchaseOrder": "4500000002"},
        ]
    }
}


class TestSapOData:
    def test_fetch_builds_documented_query(self):
        from core.integrations.sap import odata_fetch

        fake = _FakeRequest(_ODATA_SAMPLE)
        rows = odata_fetch(
            fake,
            service_url="https://sap.example/sap/opu",
            entity_set="PurchaseOrderSet",
            filter_expr="Vendor eq '0001000010'",
            top=5,
        )
        call = fake.calls[0]
        assert call["method"] == "GET"
        assert call["url"].endswith("/PurchaseOrderSet")
        assert call["params"]["$format"] == "json"
        assert call["params"]["$filter"] == "Vendor eq '0001000010'"
        assert call["params"]["$top"] == "5"
        assert len(rows) == 2

    def test_fetch_error_is_typed(self):
        from core.integrations.base import IntegrationError
        from core.integrations.sap import odata_fetch

        with pytest.raises(IntegrationError):
            odata_fetch(
                _FakeRequest({}, status=404), service_url="https://sap.example/srv", entity_set="X"
            )

    def test_purchase_order_payload_limits_and_types(self):
        from core.integrations.sap import build_purchase_order_payload

        payload = build_purchase_order_payload(
            vendor_number="0001000010",
            position_number="01",
            short_text="x" * 80,
            quantity=10,
            unit_price=25.5,
        )
        assert len(payload["ShortText"]) == 40  # SAP Txz01 limit enforced
        assert payload["Quantity"] == "10"


# ==========================================================================
# SAP IDoc (SYNTHETIC layout - marked)
# ==========================================================================
class TestSapIdoc:
    def test_parse_synthetic_orders05_sample(self):
        from core.integrations.sap import parse_idoc_file

        records = parse_idoc_file(SYNTHETIC_IDOC)
        segs = [r["segment"] for r in records]
        assert segs == ["EDIDC", "E2EDK01001", "E2EDP01001"]
        header = records[0]
        assert header["idoctyp"] == "ORDERS05"
        item = records[2]
        assert item["posnr"] == "000010"

    def test_unknown_segment_kept_not_dropped(self):
        from core.integrations.sap import parse_idoc_file

        text = "01E2EDK01001 47000112345.00\n02ZZZSEGMENT mystery"
        records = parse_idoc_file(text)
        assert records[1]["segment"] == "ZZZSEGMENT"
        assert records[1]["_raw"] == "mystery"

    def test_short_record_is_typed_error(self):
        from core.integrations.base import IntegrationError
        from core.integrations.sap import parse_idoc_file

        with pytest.raises(IntegrationError, match="too_short"):
            parse_idoc_file("ab")


# ==========================================================================
# registry integration
# ==========================================================================
def test_datev_registered_and_detectable():
    from domains.construction import connectors

    assert "datev" in {c.name for c in connectors.connectors()}
    sample = _synth_extf_booking([["255,00+", "S", "10000", "4000", "01", "Erdarbeiten"]])
    assert connectors.detect_format(sample) == "datev"
