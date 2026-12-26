"""T05: GroundedExtractor tests.

Every test drives the deterministic verification pipeline with a recorded
model proposal (no live API, no ML runtime). The five canonical fixtures under
tests/fixtures/replies/ are diffed against their expected SupplierQuote; the
six adversarial fixtures under tests/fixtures/edge/ assert the grounded /
ungrounded / status outcome their expected_*.json documents.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from domains.construction.parser_onlv import parse_onlv
from domains.construction.response_ingest import ingest_reply
from domains.construction.response_ingest.errors import (
    ModelOutputError,
    SourceParseError,
    UnknownTokenError,
)
from spec.contracts.extraction import ExtractionResult
from spec.contracts.supplier import (
    PriceRequest,
    QuoteStatus,
    RequestChannel,
    RequestStatus,
    SupplierQuote,
)

ROOT = Path(__file__).resolve().parent.parent
ONLV = ROOT / "tests/fixtures/onlv/multi_level.onlv"
REPLIES = ROOT / "tests/fixtures/replies"
EDGE = ROOT / "tests/fixtures/edge"

TENDER_ID = "tnd_neubau_linz_001"
PACKAGE_ID = "pkg_rohbau_001"
SUPPLIER_ID = "sup_belgor_bau_001"


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------


def _positions() -> list:
    """The 6 LV positions from multi_level.onlv, in LV order."""
    result = parse_onlv(ONLV, "doc_onlv_001")
    return result.tender.positions


POSITIONS = _positions()
DISCLOSED = [p.position_number for p in POSITIONS]


def _request(
    token: str, request_id: str, *, sent_at: str = "2026-07-28T10:00:00+00:00"
) -> PriceRequest:
    return PriceRequest(
        request_id=request_id,
        tender_id=TENDER_ID,
        package_id=PACKAGE_ID,
        supplier_id=SUPPLIER_ID,
        token=token,
        channel=RequestChannel.EMAIL,
        status=RequestStatus.SENT,
        created_at=datetime.fromisoformat("2026-07-25T08:00:00+00:00"),
        sent_at=datetime.fromisoformat(sent_at),
        disclosed_positions=list(DISCLOSED),
    )


def _model_call(proposal: dict, *, retry: bool = False):
    """A model_call that returns one recorded proposal (optionally retries once)."""
    calls = {"n": 0}

    def model_call(system: str, user: str) -> str:
        calls["n"] += 1
        return json.dumps(proposal, ensure_ascii=False)

    model_call.calls = calls  # type: ignore[attr-defined]
    return model_call


def _strip_bbox(obj):
    if isinstance(obj, dict):
        return {k: _strip_bbox(v) for k, v in obj.items() if k != "bbox"}
    if isinstance(obj, list):
        return [_strip_bbox(x) for x in obj]
    return obj


def _quote_to_dict(
    quote: SupplierQuote, quote_id: str, extraction_id: str, received_at: str
) -> dict:
    """Normalise auto ids to the fixture values, then dump for diffing."""
    quote.quote_id = quote_id
    quote.extraction_id = extraction_id
    quote.received_at = datetime.fromisoformat(received_at)
    return _strip_bbox(quote.model_dump(mode="json", exclude_none=False))


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _line(
    raw_line_id: str,
    source_text: str,
    position_number,
    unit_price,
    *,
    quantity=None,
    unit=None,
    line_total=None,
    confidence=0.95,
    page=None,
    clause=None,
    snippet=None,
    source_document_id=None,
):
    """Build one LineDraft-shaped dict for a recorded model proposal."""
    citation = None
    if page is not None or clause is not None:
        citation = {
            "source_document_id": source_document_id,
            "page": page,
            "clause": clause,
            "snippet": snippet if snippet is not None else source_text,
        }
    return {
        "raw_line_id": raw_line_id,
        "source_text": source_text,
        "position_number": position_number,
        "unit_price": unit_price,
        "quantity": quantity,
        "unit": unit,
        "line_total": line_total,
        "lead_time_days": None,
        "alternative": False,
        "confidence": confidence,
        "citation": citation,
        "notes": None,
    }


def _unmapped(
    raw_line_id,
    source_text,
    confidence=0.5,
    page=None,
    clause=None,
    snippet=None,
    source_document_id=None,
    notes=None,
):
    citation = None
    if page is not None or clause is not None:
        citation = {
            "source_document_id": source_document_id,
            "page": page,
            "clause": clause,
            "snippet": snippet if snippet is not None else source_text,
        }
    return {
        "raw_line_id": raw_line_id,
        "source_text": source_text,
        "confidence": confidence,
        "citation": citation,
        "notes": notes,
    }


def _proposal(
    token,
    source_document_id,
    source_format,
    *,
    status="received",
    valid_until=None,
    currency="EUR",
    nachlass_percent=None,
    stated_total=None,
    conditions=None,
    decline_reason=None,
    lines=None,
    unmapped=None,
) -> dict:
    return {
        "schema_version": "1.0",
        "token": token,
        "source_document_id": source_document_id,
        "source_format": source_format,
        "quote": {
            "status": status,
            "valid_until": valid_until,
            "currency": currency,
            "nachlass_percent": nachlass_percent,
            "stated_total": stated_total,
            "conditions": conditions or [],
            "decline_reason": decline_reason,
        },
        "lines": lines or [],
        "unmapped": unmapped or [],
    }


def _ingest(
    fixture_path: Path,
    request: PriceRequest,
    proposal: dict,
    positions=None,
    received_at: str | None = None,
):
    text = fixture_path.read_text(encoding="utf-8")
    # The frozen received_at pins the acceptance moment next to the fixture's
    # frozen valid_until — the live default now() would outdate the fixture
    # (the SupplierQuote contract rejects valid_until < received_at).
    return ingest_reply(
        text,
        lv_positions=positions if positions is not None else POSITIONS,
        request=request,
        model_call=_model_call(proposal),
        **({} if received_at is None else {"received_at": datetime.fromisoformat(received_at)}),
    )


# ---------------------------------------------------------------------------
# Recorded proposals for the five canonical fixtures
# ---------------------------------------------------------------------------

PDF_TOKEN = "Bq9vX2mQ8tLk4nRz7cFw5hJg1aKd3uPxY"
PDF_SRC = "src_pdf_reply_0001"

PDF_PROPOSAL = _proposal(
    PDF_TOKEN,
    PDF_SRC,
    "pdf",
    valid_until="2027-09-30T00:00:00Z",
    stated_total="19600.00",
    conditions=["Angebot gueltig bis 30.09.2027", "Zahlung: 30 Tage netto"],
    lines=[
        _line(
            "p1-L8",
            "01.01.03.01.01  Aushub Maschinell             250,000   m3   8,50      2.125,00",
            "01.01.03.01.01",
            "8.50",
            quantity="250.000",
            unit="m3",
            line_total="2125.00",
            confidence=0.98,
            page=1,
            clause="L8",
            source_document_id=PDF_SRC,
        ),
        _line(
            "p1-L9",
            "01.01.03.01.02  Sonderbodensondierung         10,000    m2   15,20     152,00",
            "01.01.03.01.02",
            "15.20",
            quantity="10.000",
            unit="m2",
            line_total="152.00",
            confidence=0.96,
            page=1,
            clause="L9",
            source_document_id=PDF_SRC,
        ),
        _line(
            "p1-L10",
            "01.01.07.03.01  Stahlbeton C25/30             45,500    m3   185,00    8.417,50",
            "01.01.07.03.01",
            "185.00",
            quantity="45.500",
            unit="m3",
            line_total="8417.50",
            confidence=0.97,
            page=1,
            clause="L10",
            source_document_id=PDF_SRC,
        ),
        _line(
            "p1-L11",
            "01.01.07.03.02  Betonpumpenzuschlag           45,500    m3   12,50     568,75",
            "01.01.07.03.02",
            "12.50",
            quantity="45.500",
            unit="m3",
            line_total="568.75",
            confidence=0.72,
            page=1,
            clause="L11",
            source_document_id=PDF_SRC,
        ),
        _line(
            "p2-L2",
            "02.01.13.01.01  Pauschal fuer Gehwegpflaster   1,000     PA   3.500,00  3.500,00",
            "02.01.13.01.01",
            "3500.00",
            quantity="1.000",
            unit="PA",
            line_total="3500.00",
            confidence=0.95,
            page=2,
            clause="L2",
            source_document_id=PDF_SRC,
        ),
        _line(
            "p2-L3",
            "02.01.13.01.02  Spezialpflaster Naturstein     120,000   m2   42,00     5.040,00",
            "02.01.13.01.02",
            "42.00",
            quantity="120.000",
            unit="m2",
            line_total="5040.00",
            confidence=0.94,
            page=2,
            clause="L3",
            source_document_id=PDF_SRC,
        ),
    ],
    unmapped=[
        _unmapped(
            "p2-L4",
            "Vermessung und Absteckung                    1,000     PA   850,00    850,00",
            confidence=0.5,
            page=2,
            clause="L4",
            source_document_id=PDF_SRC,
            notes="no LV position matches",
        ),
    ],
)

XLS_TOKEN = "P4sTq8Wk2vBn5mHj9cLd7xFg6rZy3uQw"
XLS_SRC = "src_xls_reply_0001"

XLS_PROPOSAL = _proposal(
    XLS_TOKEN,
    XLS_SRC,
    "excel",
    stated_total="19651.25",
    lines=[
        _line(
            "sheet!E2",
            "01.01.03.01.01;Aushub Maschinell;250,000;m3;8,50;2.125,00",
            "01.01.03.01.01",
            "8.50",
            quantity="250.000",
            unit="m3",
            line_total="2125.00",
            confidence=0.97,
            clause="sheet!E2",
            source_document_id=XLS_SRC,
        ),
        _line(
            "sheet!E3",
            "01.01.03.01.02;Sonderbodensondierung;10,000;m2;15,20;152,00",
            "01.01.03.01.02",
            "15.20",
            quantity="10.000",
            unit="m2",
            line_total="152.00",
            confidence=0.96,
            clause="sheet!E3",
            source_document_id=XLS_SRC,
        ),
        _line(
            "sheet!E4",
            "01.01.07.03.01;Stahlbeton C25/30;45,500;m3;185,00;8.417,50",
            "01.01.07.03.01",
            "185.00",
            quantity="45.500",
            unit="m3",
            line_total="8417.50",
            confidence=0.97,
            clause="sheet!E4",
            source_document_id=XLS_SRC,
        ),
        _line(
            "sheet!E5",
            "01.01.07.03.02;Betonpumpenzuschlag;45,500;m3;12,50;568,75",
            "01.01.07.03.02",
            "12.50",
            quantity="45.500",
            unit="m3",
            line_total="568.75",
            confidence=0.95,
            clause="sheet!E5",
            source_document_id=XLS_SRC,
        ),
        _line(
            "sheet!E6",
            "02.01.13.01.01;Pauschal Gehwegpflaster;1,000;PA;3.500,00;3.500,00",
            "02.01.13.01.01",
            "3500.00",
            quantity="1.000",
            unit="PA",
            line_total="3500.00",
            confidence=0.95,
            clause="sheet!E6",
            source_document_id=XLS_SRC,
        ),
        _line(
            "sheet!E7",
            "02.01.13.01.02;Spezialpflaster Naturstein;120,000;m2;42,00;5.040,00",
            "02.01.13.01.02",
            "42.00",
            quantity="120.000",
            unit="m2",
            line_total="5040.00",
            confidence=0.94,
            clause="sheet!E7",
            source_document_id=XLS_SRC,
        ),
    ],
)

EMAIL_TOKEN = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6"
EMAIL_SRC = "src_email_reply_0001"

EMAIL_PROPOSAL = _proposal(
    EMAIL_TOKEN,
    EMAIL_SRC,
    "email",
    status="declined",
    decline_reason="Kapazitaeten fuer den Zeitraum vollstaendig ausgelastet",
)

PARTIAL_TOKEN = "Xy8Zw3Vn6Qa1Lm4Ks7Rt2Ue5Fh9Gd3Wb"
PARTIAL_SRC = "src_partial_reply_0001"

PARTIAL_PROPOSAL = _proposal(
    PARTIAL_TOKEN,
    PARTIAL_SRC,
    "pdf",
    valid_until="2026-11-14T00:00:00Z",
    stated_total="11719.75",
    lines=[
        _line(
            "p1-L6",
            "01.01.03.01.01  Aushub Maschinell             250,000   m3   8,90      2.225,00",
            "01.01.03.01.01",
            "8.90",
            quantity="250.000",
            unit="m3",
            line_total="2225.00",
            confidence=0.97,
            page=1,
            clause="L6",
            source_document_id=PARTIAL_SRC,
        ),
        _line(
            "p1-L7",
            "01.01.07.03.01  Stahlbeton C25/30             45,500    m3   192,00    8.736,00",
            "01.01.07.03.01",
            "192.00",
            quantity="45.500",
            unit="m3",
            line_total="8736.00",
            confidence=0.96,
            page=1,
            clause="L7",
            source_document_id=PARTIAL_SRC,
        ),
        _line(
            "p1-L8",
            "01.01.07.03.02  Betonpumpenzuschlag           45,500    m3   12,50     568,75",
            "01.01.07.03.02",
            "12.50",
            quantity="45.500",
            unit="m3",
            line_total="568.75",
            confidence=0.94,
            page=1,
            clause="L8",
            source_document_id=PARTIAL_SRC,
        ),
    ],
    unmapped=[
        _unmapped(
            "p1-L9",
            "Aushub zusaetzlich (Restmenge)               20,000    m3   9,50      190,00",
            confidence=0.7,
            page=1,
            clause="L9",
            source_document_id=PARTIAL_SRC,
            notes="no LV position matches",
        ),
    ],
)

UNITS_TOKEN = "M3vN7bG1hJ5kL9pQ2wE8rT4yU6iO0aSd"
UNITS_SRC = "src_units_reply_0001"

UNITS_PROPOSAL = _proposal(
    UNITS_TOKEN,
    UNITS_SRC,
    "pdf",
    stated_total="19803.25",
    lines=[
        _line(
            "p1-L6",
            "01.01.03.01.01  Aushub Maschinell             250,000   m3   8,50      2.125,00",
            "01.01.03.01.01",
            "8.50",
            quantity="250.000",
            unit="m3",
            line_total="2125.00",
            confidence=0.97,
            page=1,
            clause="L6",
            source_document_id=UNITS_SRC,
        ),
        _line(
            "p1-L7",
            "01.01.03.01.02  Sonderbodensondierung         10,000    m3   15,20     152,00",
            "01.01.03.01.02",
            "15.20",
            quantity="10.000",
            unit="m3",
            line_total="152.00",
            confidence=0.90,
            page=1,
            clause="L7",
            source_document_id=UNITS_SRC,
        ),
        _line(
            "p1-L8",
            "01.01.07.03.01  Stahlbeton C25/30             45,500    m3   185,00    8.417,50",
            "01.01.07.03.01",
            "185.00",
            quantity="45.500",
            unit="m3",
            line_total="8417.50",
            confidence=0.96,
            page=1,
            clause="L8",
            source_document_id=UNITS_SRC,
        ),
        _line(
            "p1-L9",
            "01.01.07.03.02  Betonpumpenzuschlag           45,500    STK  12,50     568,75",
            "01.01.07.03.02",
            "12.50",
            quantity="45.500",
            unit="STK",
            line_total="568.75",
            confidence=0.89,
            page=1,
            clause="L9",
            source_document_id=UNITS_SRC,
        ),
        _line(
            "p1-L10",
            "02.01.13.01.01  Pauschal fuer Gehwegpflaster   1,000     PA   3.500,00  3.500,00",
            "02.01.13.01.01",
            "3500.00",
            quantity="1.000",
            unit="PA",
            line_total="3500.00",
            confidence=0.95,
            page=1,
            clause="L10",
            source_document_id=UNITS_SRC,
        ),
        _line(
            "p1-L11",
            "02.01.13.01.02  Spezialpflaster Naturstein     120,000   m2   42,00     5.040,00",
            "02.01.13.01.02",
            "42.00",
            quantity="120.000",
            unit="m2",
            line_total="5040.00",
            confidence=0.94,
            page=1,
            clause="L11",
            source_document_id=UNITS_SRC,
        ),
    ],
)


# ---------------------------------------------------------------------------
# Canonical fixtures: byte-for-byte SupplierQuote diff
# ---------------------------------------------------------------------------


class TestCanonicalFixtures:
    @pytest.mark.parametrize(
        "fixture,proposal,token,request_id,quote_id,extraction_id,received_at,expected",
        [
            (
                "reply_pdf_dump.txt",
                PDF_PROPOSAL,
                PDF_TOKEN,
                "req_rohbau_belgor_0001",
                "qte_fixture_pdf_0001",
                "ext_fixture_pdf_0001",
                "2026-07-28T10:15:00+00:00",
                "expected_reply_pdf_dump.json",
            ),
            (
                "reply_excel_table.csv",
                XLS_PROPOSAL,
                XLS_TOKEN,
                "req_rohbau_belgor_0002",
                "qte_fixture_xls_0001",
                "ext_fixture_xls_0001",
                "2026-07-29T14:02:00+00:00",
                "expected_reply_excel_table.json",
            ),
            (
                "reply_partial_quote.txt",
                PARTIAL_PROPOSAL,
                PARTIAL_TOKEN,
                "req_rohbau_belgor_0004",
                "qte_fixture_partial_0001",
                "ext_fixture_partial_0001",
                "2026-07-30T16:20:00+00:00",
                "expected_reply_partial_quote.json",
            ),
            (
                "reply_wrong_units.txt",
                UNITS_PROPOSAL,
                UNITS_TOKEN,
                "req_rohbau_belgor_0005",
                "qte_fixture_units_0001",
                "ext_fixture_units_0001",
                "2026-07-31T09:05:00+00:00",
                "expected_reply_wrong_units.json",
            ),
        ],
    )
    def test_quote_matches_expected(
        self, fixture, proposal, token, request_id, quote_id, extraction_id, received_at, expected
    ):
        request = _request(token, request_id)
        extraction, quote = _ingest(REPLIES / fixture, request, proposal, received_at=received_at)
        assert isinstance(extraction, ExtractionResult)
        assert isinstance(quote, SupplierQuote)
        actual = _quote_to_dict(quote, quote_id, extraction_id, received_at)
        assert actual == _load_json(REPLIES / expected)

    def test_terse_email_declined(self):
        request = _request(
            EMAIL_TOKEN, "req_rohbau_belgor_0003", sent_at="2026-07-28T10:00:00+00:00"
        )
        extraction, quote = _ingest(REPLIES / "reply_terse_email.txt", request, EMAIL_PROPOSAL)
        assert quote.status is QuoteStatus.DECLINED
        assert quote.lines == []
        assert quote.stated_total is None
        assert extraction.errors == []


# ---------------------------------------------------------------------------
# Edge fixtures: assertion-based outcomes
# ---------------------------------------------------------------------------


class TestEdgeGermanComma:
    def test_comma_decimals_and_total(self):
        token = "TknG0ermanC0mmaD3c1malA2b3c4d5e6f"
        src = "src_edge_german_0001"
        proposal = _proposal(
            token,
            src,
            "pdf",
            stated_total="11529.75",
            conditions=["Bindefrist: 14.11.2026"],
            lines=[
                _line(
                    "p1-L6",
                    "01.01.03.01.01  Aushub maschinell           250,000    m3    8,90      2.225,00",
                    "01.01.03.01.01",
                    "8,90",
                    quantity="250,000",
                    unit="m3",
                    line_total="2.225,00",
                    confidence=0.97,
                    page=1,
                    clause="L6",
                    source_document_id=src,
                ),
                _line(
                    "p1-L7",
                    "01.01.07.03.01  Stahlbeton C25/30            45,500    m3  192,00      8.736,00",
                    "01.01.07.03.01",
                    "192,00",
                    quantity="45,500",
                    unit="m3",
                    line_total="8.736,00",
                    confidence=0.96,
                    page=1,
                    clause="L7",
                    source_document_id=src,
                ),
                _line(
                    "p1-L8",
                    "01.01.07.03.02  Betonpumpenzuschlag          45,500    m3   12,50        568,75",
                    "01.01.07.03.02",
                    "12,50",
                    quantity="45,500",
                    unit="m3",
                    line_total="568,75",
                    confidence=0.94,
                    page=1,
                    clause="L8",
                    source_document_id=src,
                ),
            ],
        )
        request = _request(token, "req_edge_german_0001")
        extraction, quote = _ingest(EDGE / "reply_german_comma.txt", request, proposal)
        assert quote.status is QuoteStatus.PARSED
        assert quote.stated_total == 11529.75
        assert [line.position_number for line in quote.lines] == [
            "01.01.03.01.01",
            "01.01.07.03.01",
            "01.01.07.03.02",
        ]
        # Austrian comma notation coerced by the contract layer
        assert quote.lines[0].unit_price == Decimal("8.90")
        assert quote.lines[0].quantity == 250.000
        assert quote.lines[0].total_price == 2225.00
        assert quote.conditions == ["Bindefrist: 14.11.2026"]
        assert extraction.get("stated_total_mismatch") is None  # arithmetic agrees
        assert len(quote.grounded_lines) == 3


class TestEdgeBlankQuote:
    def test_received_without_fabrication(self):
        token = "TknB1ankQu0teN0rP1cesN0rDecl1n3y5X"
        src = "src_edge_blank_0001"
        proposal = _proposal(token, src, "email", status="received")
        request = _request(token, "req_edge_blank_0001")
        extraction, quote = _ingest(EDGE / "reply_blank_quote.txt", request, proposal)
        assert quote.status is QuoteStatus.RECEIVED
        assert quote.lines == []
        assert quote.grounded_lines == []
        assert extraction.ungrounded() == []
        assert extraction.errors == [
            "no priced lines found; quote held as RECEIVED pending a follow-up"
        ]


class TestEdgeMissingPrices:
    def test_blank_price_cell_not_a_quoteline(self):
        token = "TknM1ss1ngPr1c3s0rBlankC3lls0N0t0rP"
        src = "src_edge_missingprice_0001"
        proposal = _proposal(
            token,
            src,
            "excel",
            stated_total="3000.00",
            lines=[
                _line(
                    "sheet1!E2",
                    "01.01.03.01.01  Aushub maschinell         250,000    m3    8,90    2.225,00",
                    "01.01.03.01.01",
                    "8.90",
                    quantity="250.000",
                    unit="m3",
                    line_total="2225.00",
                    confidence=0.97,
                    clause="sheet1!E2",
                    source_document_id=src,
                ),
                _line(
                    "sheet1!E4",
                    "01.01.07.03.02  Betonpumpenzuschlag        45,500    m3   12,50      568,75",
                    "01.01.07.03.02",
                    "12.50",
                    quantity="45.500",
                    unit="m3",
                    line_total="568.75",
                    confidence=0.95,
                    clause="sheet1!E4",
                    source_document_id=src,
                ),
            ],
            unmapped=[
                _unmapped(
                    "sheet1!E3",
                    "01.01.07.03.01  Stahlbeton C25/30          45,500    m3   k.A.     k.A.",
                    confidence=0.6,
                    clause="sheet1!E3",
                    source_document_id=src,
                    notes="no unit price (k.A.) - cannot build a QuoteLine",
                ),
            ],
        )
        request = _request(token, "req_edge_missingprice_0001")
        extraction, quote = _ingest(EDGE / "reply_missing_prices.txt", request, proposal)
        assert quote.status is QuoteStatus.PARSED
        assert [line.position_number for line in quote.lines] == [
            "01.01.03.01.01",
            "01.01.07.03.02",
        ]
        # The k.A. row must NOT become a QuoteLine
        assert "01.01.07.03.01" not in [line.position_number for line in quote.lines]
        assert quote.stated_total == 3000.00
        # stated_total 3000.00 != sum(quantity x unit_price) = 2793.75
        mismatch = extraction.get("stated_total_mismatch")
        assert mismatch is not None
        assert "3000.00" in mismatch.value
        assert "2793.75" in mismatch.value


class TestEdgeMultiCurrency:
    def test_chf_surfaced_not_converted(self):
        token = "TknMult1CurrencyU5dC0nfus1ngPr1c3s0Z1"
        src = "src_edge_multicur_0001"
        proposal = _proposal(
            token,
            src,
            "email",
            currency="CHF",
            stated_total="10961.00",
            conditions=["Alle Positionspreise in CHF - Waehrung weicht vom EUR-Angebot ab"],
            lines=[
                _line(
                    "p1-L6",
                    "01.01.03.01.01  Aushub maschinell       250,000    m3    8,90 CHF    2.225,00 CHF",
                    "01.01.03.01.01",
                    "8.90",
                    quantity="250.000",
                    unit="m3",
                    line_total="2225.00",
                    confidence=0.97,
                    page=1,
                    clause="L6",
                    source_document_id=src,
                ),
                _line(
                    "p1-L7",
                    "01.01.07.03.01  Stahlbeton C25/30        45,500    m3  192,00 CHF    8.736,00 CHF",
                    "01.01.07.03.01",
                    "192.00",
                    quantity="45.500",
                    unit="m3",
                    line_total="8736.00",
                    confidence=0.96,
                    page=1,
                    clause="L7",
                    source_document_id=src,
                ),
            ],
        )
        request = _request(token, "req_edge_multicur_0001")
        extraction, quote = _ingest(EDGE / "reply_multi_currency.txt", request, proposal)
        assert quote.status is QuoteStatus.PARSED
        assert quote.currency == "CHF"
        assert len(quote.grounded_lines) == 2
        # Prices are NOT silently converted to EUR
        assert quote.lines[0].unit_price == Decimal("8.90")
        assert extraction.get("stated_total_mismatch") is None  # 10961.00 == 2225+8736
        # Currency deviation is surfaced to the reviewer
        assert any("CHF" in e for e in extraction.errors)
        assert any("CHF" in c for c in quote.conditions)


class TestEdgeScannedGarbage:
    def test_nothing_grounded_no_fabricated_citation(self):
        token = "Tkn5cannedG4rbage0cR1jumb1edN015eA9x2B"
        src = "src_edge_scanned_0001"
        proposal = _proposal(
            token,
            src,
            "pdf",
            lines=[
                _line(
                    "p1-L8",
                    "1.0Ù.0l.0l.0l  Aushub              ???",
                    "1.0Ù.0l.0l.0l",
                    "8.90",
                    quantity="250.000",
                    unit="m3",
                    confidence=0.3,
                    page=None,
                    clause=None,
                    source_document_id=src,
                ),
                _line(
                    "p1-L11",
                    "00.00.0l.0l    aushub              8,9o ???",
                    "00.00.0l.0l",
                    "8.90",
                    confidence=0.2,
                    page=None,
                    clause=None,
                    source_document_id=src,
                ),
            ],
        )
        request = _request(token, "req_edge_scanned_0001")
        extraction, quote = _ingest(EDGE / "reply_scanned_garbage.txt", request, proposal)
        assert quote.status is QuoteStatus.RECEIVED
        assert quote.lines == []
        assert quote.grounded_lines == []
        # Corrupt lines survive as visible ungrounded fields, never dropped
        assert extraction.ungrounded()
        # No citation was ever fabricated
        for field in extraction.ungrounded():
            assert field.citation is None
        assert extraction.errors == ["OCR quality insufficient - no reliable position/price pairs"]


class TestEdgeUnknownPosition:
    def test_non_existent_position_rejected_not_coerced(self):
        token = "TknUnkn0wnP0sition99n0t1nLvW4r1needyZ"
        src = "src_edge_unknownpos_0001"
        proposal = _proposal(
            token,
            src,
            "pdf",
            stated_total="4445.00",
            lines=[
                _line(
                    "p1-L3",
                    "99.99.99.99.01  Fundamenterder nachziehen      120,000    m     18,50    2.220,00",
                    "99.99.99.99.01",
                    "18.50",
                    quantity="120.000",
                    unit="m",
                    line_total="2220.00",
                    confidence=0.9,
                    page=1,
                    clause="L3",
                    source_document_id=src,
                ),
                _line(
                    "p1-L4",
                    "01.01.03.01.01  Aushub maschinell             250,000    m3     8,90    2.225,00",
                    "01.01.03.01.01",
                    "8.90",
                    quantity="250.000",
                    unit="m3",
                    line_total="2225.00",
                    confidence=0.97,
                    page=1,
                    clause="L4",
                    source_document_id=src,
                ),
            ],
        )
        request = _request(token, "req_edge_unknownpos_0001")
        extraction, quote = _ingest(EDGE / "reply_unknown_position.txt", request, proposal)
        assert quote.status is QuoteStatus.PARSED
        assert [line.position_number for line in quote.lines] == ["01.01.03.01.01"]
        # 99.99.99.99.01 must NOT appear as a QuoteLine nor be coerced
        assert quote.grounded_lines[0].position_number == "01.01.03.01.01"
        ungrounded = {f.name for f in extraction.ungrounded()}
        assert any("p1-L3" in n for n in ungrounded)


# ---------------------------------------------------------------------------
# Deterministic verification: the five hard rules
# ---------------------------------------------------------------------------


class TestTokenResolution:
    def test_unknown_token_raises(self):
        _token = PDF_TOKEN
        request = _request("a" * 32, "req_other_0001")
        proposal = dict(PDF_PROPOSAL)
        proposal["token"] = "b" * 32  # model claims a different token
        with pytest.raises(UnknownTokenError):
            _ingest(REPLIES / "reply_pdf_dump.txt", request, proposal)

    def test_model_output_never_supplies_request_metadata(self):
        # request_id/tender/package/supplier come from the resolved request,
        # never from the model (the schema has no such fields).
        request = _request(PDF_TOKEN, "req_rohbau_belgor_0001")
        _extraction, quote = _ingest(REPLIES / "reply_pdf_dump.txt", request, PDF_PROPOSAL)
        assert quote.request_id == "req_rohbau_belgor_0001"
        assert quote.tender_id == TENDER_ID
        assert quote.package_id == PACKAGE_ID
        assert quote.supplier_id == SUPPLIER_ID


class TestSchemaValidation:
    def test_invalid_json_retries_once_then_succeeds(self):
        request = _request(PDF_TOKEN, "req_rohbau_belgor_0001")
        text = (REPLIES / "reply_pdf_dump.txt").read_text(encoding="utf-8")
        bad_first = {"n": 0}

        def flaky(system, user):
            bad_first["n"] += 1
            if bad_first["n"] == 1:
                return "not json at all{{{"
            return json.dumps(PDF_PROPOSAL)

        _extraction, quote = ingest_reply(
            text, lv_positions=POSITIONS, request=request, model_call=flaky
        )
        assert bad_first["n"] == 2
        assert quote.status is QuoteStatus.PARSED
        assert len(quote.lines) == 6

    def test_markdown_fenced_json_parses(self):
        # Claude via the OpenAI-compatible endpoint wraps the JSON object in
        # ```json ... ``` fences; the deterministic pipeline strips the fence
        # before json.loads (the payload itself is unchanged and still passes
        # the schema gate).
        request = _request(PDF_TOKEN, "req_rohbau_belgor_0001")
        text = (REPLIES / "reply_pdf_dump.txt").read_text(encoding="utf-8")
        payload = json.dumps(PDF_PROPOSAL)

        def fenced(system, user):
            return f"```json\n{payload}\n```"

        _extraction, quote = ingest_reply(
            text, lv_positions=POSITIONS, request=request, model_call=fenced
        )
        assert quote.status is QuoteStatus.PARSED
        assert len(quote.lines) == 6

    def test_prose_prefixed_fenced_json_parses(self):
        # Claude often prefixes the fenced block with a sentence ("Hier ist das
        # JSON:"); the fenced JSON block must still be located and parsed.
        request = _request(PDF_TOKEN, "req_rohbau_belgor_0001")
        text = (REPLIES / "reply_pdf_dump.txt").read_text(encoding="utf-8")
        payload = json.dumps(PDF_PROPOSAL)

        def chatty(system, user):
            return f"Hier ist das JSON:\n```json\n{payload}\n```\nViel Erfolg!"

        _extraction, quote = ingest_reply(
            text, lv_positions=POSITIONS, request=request, model_call=chatty
        )
        assert quote.status is QuoteStatus.PARSED
        assert len(quote.lines) == 6

    def test_json_with_backticks_inside_string_parses(self):
        # A triple backtick INSIDE a JSON string is legal payload content: the
        # raw text must be parsed first so the fence-stripper cannot corrupt it.
        request = _request(PDF_TOKEN, "req_rohbau_belgor_0001")
        text = (REPLIES / "reply_pdf_dump.txt").read_text(encoding="utf-8")
        payload = json.dumps(PDF_PROPOSAL)
        contaminated = json.loads(payload)
        contaminated["schema_version"] = "1.0 ``` not a fence ```"
        raw = json.dumps(contaminated)

        def backticks(system, user):
            return raw

        _extraction, quote = ingest_reply(
            text, lv_positions=POSITIONS, request=request, model_call=backticks
        )
        assert quote.status is QuoteStatus.PARSED
        assert len(quote.lines) == 6

    def test_repeated_schema_failure_raises(self):
        request = _request(PDF_TOKEN, "req_rohbau_belgor_0001")
        text = (REPLIES / "reply_pdf_dump.txt").read_text(encoding="utf-8")

        def always_bad(system, user):
            return json.dumps(
                {
                    "schema_version": "1.0",
                    "token": PDF_TOKEN,
                    "quote": {},
                    "lines": [],
                    "unmapped": [],
                }
            )

        with pytest.raises(ModelOutputError):
            ingest_reply(text, lv_positions=POSITIONS, request=request, model_call=always_bad)

    def test_source_format_consistency_enforced(self):
        request = _request(PDF_TOKEN, "req_rohbau_belgor_0001")
        proposal = dict(PDF_PROPOSAL)
        proposal["source_format"] = "excel"  # docling header says pdf
        with pytest.raises(SourceParseError):
            _ingest(REPLIES / "reply_pdf_dump.txt", request, proposal)

    def test_declined_with_lines_rejected(self):
        token = EMAIL_TOKEN
        src = EMAIL_SRC
        bad = _proposal(
            token,
            src,
            "email",
            status="declined",
            decline_reason="no",
            lines=[
                _line(
                    "p1-L1",
                    "some line",
                    "01.01.03.01.01",
                    "5.00",
                    page=1,
                    clause="L1",
                    source_document_id=src,
                ),
            ],
        )
        request = _request(token, "req_rohbau_belgor_0003")
        # The schema validator rejects declined-with-lines before any mapping.
        with pytest.raises(ModelOutputError):
            _ingest(REPLIES / "reply_terse_email.txt", request, bad)


class TestZPositionTrap:
    def test_bare_number_normalised_to_z_form(self):
        request = _request(UNITS_TOKEN, "req_rohbau_belgor_0005")
        _extraction, quote = _ingest(REPLIES / "reply_wrong_units.txt", request, UNITS_PROPOSAL)
        z_lines = [line for line in quote.lines if line.position_number.startswith("Z")]
        assert [line.position_number for line in z_lines] == ["Z02.01.13.01.02"]

    def test_bare_number_not_a_real_position_rejected(self):
        token = "TknZ4traPR0posalN0t1nLvN0tF0rced0fB"
        src = "src_edge_z_0001"
        proposal = _proposal(
            token,
            src,
            "pdf",
            lines=[
                # 03.01.01.01.99 exists neither as itself nor as a Z-position
                _line(
                    "p1-L1",
                    "03.01.01.01.99  Nicht vorhanden",
                    "03.01.01.01.99",
                    "10.00",
                    confidence=0.9,
                    page=1,
                    clause="L1",
                    source_document_id=src,
                ),
            ],
        )
        request = _request(token, "req_edge_z_0001")
        # Write a minimal matching docling export in-memory
        text = (
            "# DOCLING_EXPORT v1\n"
            "source_document_id: src_edge_z_0001\n"
            "source_format: pdf\n"
            "---- page 1 ----\n"
            "03.01.01.01.99  Nicht vorhanden"
        )
        extraction, quote = ingest_reply(
            text, lv_positions=POSITIONS, request=request, model_call=_model_call(proposal)
        )
        assert quote.lines == []
        # The rejected line survives as an ungrounded ExtractedField
        assert extraction.ungrounded()


class TestGrounding:
    def test_uncited_line_excluded_from_grounded_lines(self):
        token = "TknGr0und1ngCh3ckN0c1tat10n0f0fF"
        src = "src_edge_uncited_0001"
        proposal = _proposal(
            token,
            src,
            "pdf",
            stated_total="10.00",
            lines=[
                # No citation -> UNGROUNDED -> must never reach the quote
                _line(
                    "p1-L1",
                    "01.01.03.01.01  Aushub maschinell",
                    "01.01.03.01.01",
                    "10.00",
                    confidence=0.9,
                    page=None,
                    clause=None,
                    source_document_id=src,
                ),
            ],
        )
        request = _request(token, "req_edge_uncited_0001")
        text = (
            "# DOCLING_EXPORT v1\n"
            "source_document_id: src_edge_uncited_0001\n"
            "source_format: pdf\n"
            "---- page 1 ----\n"
            "01.01.03.01.01  Aushub maschinell"
        )
        extraction, quote = ingest_reply(
            text, lv_positions=POSITIONS, request=request, model_call=_model_call(proposal)
        )
        assert quote.lines == []
        assert quote.grounded_lines == []
        assert quote.status is QuoteStatus.RECEIVED
        assert extraction.ungrounded()

    def test_citation_anchor_that_does_not_resolve_demotes_to_ungrounded(self):
        token = "TknWr0ngAnch0rDem0t1on0f0f0fA9x2Q"
        src = "src_edge_anchor_0001"
        # cites L99 which does not exist on page 1
        proposal = _proposal(
            token,
            src,
            "pdf",
            lines=[
                _line(
                    "p1-L1",
                    "01.01.03.01.01  Aushub maschinell",
                    "01.01.03.01.01",
                    "10.00",
                    confidence=0.9,
                    page=1,
                    clause="L99",
                    source_document_id=src,
                ),
            ],
        )
        request = _request(token, "req_edge_anchor_0001")
        text = (
            "# DOCLING_EXPORT v1\n"
            "source_document_id: src_edge_anchor_0001\n"
            "source_format: pdf\n"
            "---- page 1 ----\n"
            "01.01.03.01.01  Aushub maschinell"
        )
        extraction, quote = ingest_reply(
            text, lv_positions=POSITIONS, request=request, model_call=_model_call(proposal)
        )
        assert quote.lines == []
        assert quote.grounded_lines == []
        # Never fabricate a citation to force the line through
        assert all(f.citation is None for f in extraction.ungrounded())


class TestDuplicatePositionDemotion:
    """Defensive guard (live model): a model that prices the same canonical
    position twice in one reply must not crash SupplierQuote construction
    (SupplierQuote._check_quote rejects a position priced twice). The first
    satisfying grounded line keeps its grounded status; the duplicate falls
    through to the UNGROUNDED branch with an explicit note.
    """

    TOKEN = "TknDupl1cateP0s1t10nD3m0t10nR3gr3s"
    SRC = "src_duplicate_position_0001"
    LINE_TEXT = "01.01.03.01.01  Aushub Maschinell  250,000 m3 8,50 2.125,00"

    def _source(self) -> str:
        return (
            "# DOCLING_EXPORT v1\n"
            f"source_document_id: {self.SRC}\n"
            "source_format: pdf\n"
            "---- page 1 ----\n"
            f"{self.LINE_TEXT}\n"
            f"{self.LINE_TEXT}\n"
        )

    def _ingest(self, proposal: dict):
        return ingest_reply(
            self._source(),
            lv_positions=POSITIONS,
            request=_request(self.TOKEN, "req_duplicate_position_0001"),
            model_call=_model_call(proposal),
        )

    def test_second_grounded_line_for_same_position_is_demoted(self):
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            lines=[
                _line(
                    "p1-L1",
                    self.LINE_TEXT,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.95,
                    page=1,
                    clause="L1",
                    source_document_id=self.SRC,
                ),
                _line(
                    "p1-L2",
                    self.LINE_TEXT,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.95,
                    page=1,
                    clause="L2",
                    source_document_id=self.SRC,
                ),
            ],
        )
        extraction, quote = self._ingest(proposal)
        # SupplierQuote construction succeeds: exactly one line per position
        assert isinstance(quote, SupplierQuote)
        assert quote.status is QuoteStatus.PARSED
        assert [line.position_number for line in quote.lines] == ["01.01.03.01.01"]
        assert len(quote.grounded_lines) == 1
        # The duplicate survives as an UNGROUNDED field carrying the note
        duplicates = [f for f in extraction.ungrounded() if f.name == "line_p1-L2_unmapped"]
        assert len(duplicates) == 1
        assert duplicates[0].notes == (
            "Position 01.01.03.01.01 bereits bepreist (erste Zeile behalten); "
            "Duplikat ausgeschieden"
        )


class TestArithmetic:
    def test_stated_total_mismatch_surfaced_not_overwritten(self):
        request = _request(PDF_TOKEN, "req_rohbau_belgor_0001")
        extraction, quote = _ingest(REPLIES / "reply_pdf_dump.txt", request, PDF_PROPOSAL)
        # The supplier's number is kept verbatim
        assert quote.stated_total == 19600.00
        mismatch = extraction.get("stated_total_mismatch")
        assert mismatch is not None
        assert "19600.00" in mismatch.value
        assert "19803.25" in mismatch.value

    def test_excel_eventual_exclusion_still_mismatch(self):
        # DESIGN.md §7: the excel supplier excluded the Eventualposition (152.00)
        # from their own total. The carve-out does NOT belong to T05, so the
        # mismatch is surfaced here; T06 nettosumme does the carve-out.
        request = _request(XLS_TOKEN, "req_rohbau_belgor_0002")
        extraction, quote = _ingest(REPLIES / "reply_excel_table.csv", request, XLS_PROPOSAL)
        assert quote.stated_total == 19651.25
        mismatch = extraction.get("stated_total_mismatch")
        assert mismatch is not None

    def test_wrong_units_total_is_clean(self):
        request = _request(UNITS_TOKEN, "req_rohbau_belgor_0005")
        extraction, quote = _ingest(REPLIES / "reply_wrong_units.txt", request, UNITS_PROPOSAL)
        assert quote.stated_total == 19803.25
        assert extraction.get("stated_total_mismatch") is None


class TestAnchorTolerance:
    """FIX-4: the live model miscounts L<n> by +/-1 on long page blocks
    (t05_live_run_report.md, 8/17 replies lost to blind line-counting). The
    resolver now re-finds the line via the citation's verbatim snippet when
    the strict count is in range but misses, and still refuses out-of-range
    or ambiguous anchors (never fabricates).
    """

    TOKEN = "Tkn4nch0rT0lerance0fby0neR3c0very0Q"
    SRC = "src_anchor_tolerance_0001"

    def _source(self, lines: list[str]) -> str:
        body = "\n".join(lines)
        return (
            "# DOCLING_EXPORT v1\n"
            f"source_document_id: {self.SRC}\n"
            "source_format: pdf\n"
            "---- page 1 ----\n"
            f"{body}\n"
        )

    def _proposal(self, clause: str, snippet: str, *, raw_line_id: str = "p1-L4") -> dict:
        return _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            lines=[
                _line(
                    raw_line_id,
                    snippet,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.97,
                    page=1,
                    clause=clause,
                    snippet=snippet,
                    source_document_id=self.SRC,
                ),
            ],
        )

    def _ingest(self, proposal: dict, text: str):
        return ingest_reply(
            text,
            lv_positions=POSITIONS,
            request=_request(self.TOKEN, "req_anchor_tolerance_0001"),
            model_call=_model_call(proposal),
        )

    def test_off_by_one_clause_recovers_via_snippet(self):
        # The Aushub line is the 4th non-blank line after the marker (L4).
        # The model miscounted to L5; the verbatim snippet must still resolve.
        lines = [
            "BELGOR BAUGESELLSCHAFT M.B.H.",
            "Angebot Nr. 2026-0188 | Datum: 30.07.2026",
            "Pos. Bezeichnung Menge EH EP Gesamt",
            "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00",
            "Summe netto 2.125,00",
        ]
        snippet = "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00"
        _extraction, quote = self._ingest(self._proposal("L5", snippet), self._source(lines))
        assert quote.status is QuoteStatus.PARSED
        assert [line.position_number for line in quote.lines] == ["01.01.03.01.01"]
        assert quote.lines[0].unit_price == 8.50

    def test_in_range_miscount_to_letterhead_still_recovers(self):
        # Off by several: priced line is L4 but model cited L9 (in range on a
        # long page). Unique snippet match still resolves - the snippet is the
        # verbatim line the value was read from.
        lines = [
            "BELGOR BAUGESELLSCHAFT M.B.H.",
            "Musterhausstrasse 45, 5020 Salzburg",
            "Angebot Nr. 2026-0188 | Datum: 30.07.2026",
            "Referenz: Xy8Zw3Vn6Qa1Lm4Ks7Rt2Ue5Fh9Gd3Wb",
            "Teilangebot wie angefragt:",
            "Pos. Bezeichnung Menge EH EP Gesamt",
            "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00",
            "01.01.07.03.01 Stahlbeton C25/30 45,500 m3 192,00 8.736,00",
            "Summe netto 10.861,00",
        ]
        snippet = "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00"
        _extraction, quote = self._ingest(self._proposal("L9", snippet), self._source(lines))
        assert quote.status is QuoteStatus.PARSED
        assert [line.position_number for line in quote.lines] == ["01.01.03.01.01"]

    def test_out_of_range_clause_still_refused(self):
        # L99 on a 1-line page cannot be a miscount - it is a fabricated
        # anchor and must stay UNGROUNDED (never fabricated through).
        lines = ["01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00"]
        snippet = "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00"
        extraction, quote = self._ingest(self._proposal("L99", snippet), self._source(lines))
        assert quote.lines == []
        assert quote.grounded_lines == []
        assert quote.status is QuoteStatus.RECEIVED
        assert all(f.citation is None for f in extraction.ungrounded())

    def test_ambiguous_snippet_refused(self):
        # The citation points at the header row (L1), which does NOT carry the
        # snippet, and the snippet "Aushub Maschinell" matches BOTH data rows - the
        # resolver must refuse, never pick one to force a grounding.
        lines = [
            "Pos. Bezeichnung Menge EH EP Gesamt",
            "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00",
            "01.01.03.01.02 Aushub Maschinell Rest 50,000 m3 8,50 425,00",
        ]
        ambiguous = "Aushub Maschinell"  # present on BOTH data rows
        extraction, quote = self._ingest(self._proposal("L1", ambiguous), self._source(lines))
        assert quote.lines == []
        assert quote.grounded_lines == []
        assert all(f.citation is None for f in extraction.ungrounded())

    def test_wrong_page_never_resolves(self):
        # Snippet exists only on page 2; citation points at page 1. The
        # resolver must not hop pages.
        text = (
            "# DOCLING_EXPORT v1\n"
            f"source_document_id: {self.SRC}\n"
            "source_format: pdf\n"
            "---- page 1 ----\n"
            "BELGOR BAUGESELLSCHAFT M.B.H.\n"
            "---- page 2 ----\n"
            "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00\n"
        )
        snippet = "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00"
        extraction, quote = self._ingest(self._proposal("L2", snippet), text)
        assert quote.lines == []
        assert quote.grounded_lines == []
        assert all(f.citation is None for f in extraction.ungrounded())

    def test_exact_clause_still_strict(self):
        # The strict path is unchanged: a correct L<n> + matching snippet
        # grounds exactly as before the tolerance was added.
        lines = [
            "BELGOR BAUGESELLSCHAFT M.B.H.",
            "Angebot Nr. 2026-0188 | Datum: 30.07.2026",
            "Pos. Bezeichnung Menge EH EP Gesamt",
            "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00",
            "Summe netto 2.125,00",
        ]
        snippet = "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00"
        _extraction, quote = self._ingest(self._proposal("L4", snippet), self._source(lines))
        assert quote.status is QuoteStatus.PARSED
        assert [line.position_number for line in quote.lines] == ["01.01.03.01.01"]

    def test_multi_block_line_source_traverses_blocks(self):
        # FIX-4: a ---- line N ---- source may have blocks at disjoint absolute
        # line numbers (e.g. lines 1-2 and lines 20-21). An L20 citation must
        # traverse past the first block (out of range) and resolve in the
        # second - the original code returned None inside the loop, which would
        # have wrongly refused this.
        text = (
            "# DOCLING_EXPORT v1\n"
            f"source_document_id: {self.SRC}\n"
            "source_format: csv\n"
            "---- line 1 ----\n"
            "BELGOR BAUGESELLSCHAFT M.B.H.\n"
            "Angebot Nr. 2026-0188 | Datum: 30.07.2026\n"
            "---- line 20 ----\n"
            "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00\n"
            "Summe netto 2.125,00\n"
        )
        snippet = "01.01.03.01.01 Aushub Maschinell 250,000 m3 8,50 2.125,00"
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "csv",
            lines=[
                _line(
                    "p1-L4",
                    snippet,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.97,
                    page=None,
                    clause="L20",
                    snippet=snippet,
                    source_document_id=self.SRC,
                ),
            ],
        )
        _extraction, quote = self._ingest(proposal, text)
        assert quote.status is QuoteStatus.PARSED
        assert [line.position_number for line in quote.lines] == ["01.01.03.01.01"]

    def test_sheet_cell_off_by_one_recovers_via_snippet(self):
        # Excel dump: the model addresses sheet1!E3 (the Summe row) but the
        # value row is E2. Strict is in range but does not carry the snippet,
        # so the unique-match tolerance re-finds row E2.
        text = (
            "# DOCLING_EXPORT v1\n"
            f"source_document_id: {self.SRC}\n"
            "source_format: excel\n"
            "---- sheet1!A1:E4 ----\n"
            "Pos;Bezeichnung;Menge;EH;EP\n"
            "01.01.03.01.01;Aushub Maschinell;250,000;m3;8,50\n"
            "Summe;2.125,00\n"
        )
        snippet = "01.01.03.01.01;Aushub Maschinell;250,000;m3;8,50"
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "excel",
            lines=[
                _line(
                    "sheet1!E2",
                    snippet,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.97,
                    page=None,
                    clause="sheet1!E3",
                    snippet=snippet,
                    source_document_id=self.SRC,
                ),
            ],
        )
        _extraction, quote = self._ingest(proposal, text)
        assert quote.status is QuoteStatus.PARSED
        assert [line.position_number for line in quote.lines] == ["01.01.03.01.01"]

    def test_sheet_cell_out_of_range_still_refused(self):
        # sheet1!E9 does not exist in a 3-row block - must stay UNGROUNDED,
        # never invented through.
        text = (
            "# DOCLING_EXPORT v1\n"
            f"source_document_id: {self.SRC}\n"
            "source_format: excel\n"
            "---- sheet1!A1:E4 ----\n"
            "Pos;Bezeichnung;Menge;EH;EP\n"
            "01.01.03.01.01;Aushub Maschinell;250,000;m3;8,50\n"
            "Summe;2.125,00\n"
        )
        snippet = "01.01.03.01.01;Aushub Maschinell;250,000;m3;8,50"
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "excel",
            lines=[
                _line(
                    "sheet1!E2",
                    snippet,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.97,
                    page=None,
                    clause="sheet1!E9",
                    snippet=snippet,
                    source_document_id=self.SRC,
                ),
            ],
        )
        extraction, quote = self._ingest(proposal, text)
        assert quote.lines == []
        assert quote.grounded_lines == []
        assert all(f.citation is None for f in extraction.ungrounded())


class TestPromptEmbedsGroundingContract:
    """FIX-4: the shipped prompts.py (not an external harness) must carry the
    literal output JSON Schema and the L<n> counting convention, otherwise a
    live model produces schema-invalid JSON and unresolvable free-text
    citations (t05_live_run_report.md).
    """

    def test_system_prompt_embeds_schema_and_howto(self):
        from domains.construction.response_ingest.prompts import SYSTEM_PROMPT

        assert '"properties"' in SYSTEM_PROMPT  # literal JSON Schema present
        assert "L<n>" in SYSTEM_PROMPT  # counting convention present
        assert "OUTPUT JSON SCHEMA" in SYSTEM_PROMPT
        assert "1-based count" in SYSTEM_PROMPT

    def test_rule7_distinguishes_decline_from_non_answer(self):
        from domains.construction.response_ingest.prompts import SYSTEM_PROMPT

        # FIX-4 live learning #4: a soft "no completed offer, will follow up"
        # must be RECEIVED, not DECLINED.
        assert "temporary non-answer is NOT a decline" in SYSTEM_PROMPT
        assert "follow up later" in SYSTEM_PROMPT

    def test_excel_citation_must_be_single_cell_not_range(self):
        from domains.construction.response_ingest.prompts import SYSTEM_PROMPT

        # Excel-anchor-fix: DeepSeek wrote range clauses ("Angebot!A2:G2")
        # copied from the block marker, which the strict resolver rejects,
        # demoting correct values to UNGROUNDED. The prompt must demand a
        # SINGLE cell and forbid ranges explicitly.
        assert '"Angebot!E2"' in SYSTEM_PROMPT  # concrete single-cell example
        assert "ONE SINGLE" in SYSTEM_PROMPT and "CELL" in SYSTEM_PROMPT
        assert "A2:G2" in SYSTEM_PROMPT  # the forbidden range is named
        assert "NEVER copy the marker's range" in SYSTEM_PROMPT
        assert "UNGROUNDED even if correct" in SYSTEM_PROMPT

    def test_rule5_demands_verbatim_unit_echo_never_invented(self):
        from domains.construction.response_ingest.prompts import SYSTEM_PROMPT

        # Unit-correctness chain: the model must echo the supplier's unit
        # exactly as stated and set unit=null when the reply states no unit —
        # never guess or invent one (prompt rule 5).
        assert "Echo the unit the SUPPLIER wrote" in SYSTEM_PROMPT
        assert "keep superscripts like" in SYSTEM_PROMPT  # m² stays m²
        assert "`unit` to null" in SYSTEM_PROMPT
        assert "NEVER guess" in SYSTEM_PROMPT and "or invent" in SYSTEM_PROMPT


class TestUnitMismatch:
    def test_supplier_unit_kept_and_flagged(self):
        request = _request(UNITS_TOKEN, "req_rohbau_belgor_0005")
        _extraction, quote = _ingest(REPLIES / "reply_wrong_units.txt", request, UNITS_PROPOSAL)
        by_pos = {line.position_number: line for line in quote.lines}
        # Supplier wrote m3 where LV says m2 -> kept verbatim + remark
        assert by_pos["01.01.03.01.02"].unit == "m3"
        assert by_pos["01.01.03.01.02"].remark == "Einheit weicht vom LV ab (LV: m2)"
        # Supplier wrote STK where LV says m3 -> kept verbatim + remark
        assert by_pos["01.01.07.03.02"].unit == "STK"
        assert by_pos["01.01.07.03.02"].remark == "Einheit weicht vom LV ab (LV: m3)"
        # Matching units carry no remark
        assert by_pos["01.01.03.01.01"].remark is None

    def test_pdf_clean_units_no_remarks(self):
        request = _request(PDF_TOKEN, "req_rohbau_belgor_0001")
        _extraction, quote = _ingest(REPLIES / "reply_pdf_dump.txt", request, PDF_PROPOSAL)
        assert all(line.remark is None for line in quote.lines)


class TestUnitFidelity:
    """Unit-correctness chain (T05 side): the supplier's unit is echoed
    verbatim; a reply that states no unit keeps unit=null — the extractor
    never guesses or invents one (prompt rule 5)."""

    TOKEN = "U9n1tF2d3l4t5y6C7h8a9i0n1X2y3Zq4W"
    SRC = "src_unit_fidelity_0001"

    SOURCE = (
        "# DOCLING_EXPORT v1\n"
        f"source_document_id: {SRC}\n"
        "source_format: pdf\n"
        "---- page 1 ----\n"
        "Pos.           EP\n"
        "01.01.03.01.01   8,50\n"
    )

    def _ingest(self, proposal: dict):
        return ingest_reply(
            self.SOURCE,
            lv_positions=POSITIONS,
            request=_request(self.TOKEN, "req_rohbau_belgor_0007"),
            model_call=_model_call(proposal),
        )

    def test_reply_without_unit_stays_null_never_invented(self):
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            stated_total="2125.00",
            lines=[
                _line(
                    "p1-L2",
                    "01.01.03.01.01   8,50",
                    "01.01.03.01.01",
                    "8.50",
                    unit=None,  # rule 5: the reply states no unit -> null, never guessed
                    confidence=0.9,
                    page=1,
                    clause="L2",
                    source_document_id=self.SRC,
                )
            ],
        )
        _extraction, quote = self._ingest(proposal)
        assert len(quote.lines) == 1
        assert quote.lines[0].unit is None
        assert quote.lines[0].unit_price == Decimal("8.50")

    def test_stated_unit_echoed_verbatim(self):
        source = (
            "# DOCLING_EXPORT v1\n"
            f"source_document_id: {self.SRC}\n"
            "source_format: pdf\n"
            "---- page 1 ----\n"
            "Pos.           EH    EP\n"
            "01.01.03.01.01  qm    8,50\n"
        )
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            stated_total="2125.00",
            lines=[
                _line(
                    "p1-L2",
                    "01.01.03.01.01  qm    8,50",
                    "01.01.03.01.01",
                    "8.50",
                    unit="qm",  # echo verbatim — never "corrected" to the LV unit
                    confidence=0.9,
                    page=1,
                    clause="L2",
                    source_document_id=self.SRC,
                )
            ],
        )
        _extraction, quote = ingest_reply(
            source,
            lv_positions=POSITIONS,
            request=_request(self.TOKEN, "req_rohbau_belgor_0008"),
            model_call=_model_call(proposal),
        )
        assert len(quote.lines) == 1
        assert quote.lines[0].unit == "qm"


class TestDescriptionOnlyPolicy:
    """Orchestrator Task B: a line matched to an LV position purely by its
    description (the source line carries NO position number) is still
    GROUNDED, but its confidence is capped below the Preisspiegel auto-select
    threshold (0.75) and it is flagged for MANDATORY human confirmation - it
    must never be auto-selected as the winning price. An explicit
    position-number match keeps full confidence.
    """

    TOKEN = "TknD3scr1pt10n0nlyP0l1cyC4p0f0f0Q"
    SRC = "src_description_only_0001"

    def _source(self, lines: list[str]) -> str:
        body = "\n".join(lines)
        return (
            "# DOCLING_EXPORT v1\n"
            f"source_document_id: {self.SRC}\n"
            "source_format: pdf\n"
            "---- page 1 ----\n"
            f"{body}\n"
        )

    def _ingest(self, proposal: dict, text: str):
        return ingest_reply(
            text,
            lv_positions=POSITIONS,
            request=_request(self.TOKEN, "req_description_only_0001"),
            model_call=_model_call(proposal),
        )

    def test_description_only_match_is_grounded_but_capped_and_flagged(self):
        # The source line carries NO position number - only a description.
        # The model maps it to 01.01.03.01.01 by description alone.
        line_text = "                 Aushub Maschinell                      250,000  m3        8,50     2.125,00"
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            stated_total="2125.00",
            lines=[
                _line(
                    "p1-L3",
                    line_text,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.97,
                    page=1,
                    clause="L3",
                    source_document_id=self.SRC,
                ),
            ],
        )
        text = self._source(
            [
                "BELGOR BAUGESELLSCHAFT M.B.H.",
                "Angebot Nr. 2026-0333 | Datum: 09.08.2026",
                line_text,
            ]
        )
        extraction, quote = self._ingest(proposal, text)
        assert quote.status is QuoteStatus.PARSED
        assert len(quote.lines) == 1
        line = quote.lines[0]
        assert line.citation is not None  # still grounded
        # confidence capped below the auto-select threshold (0.75)
        assert line.confidence == 0.6
        assert "menschliche Bestaetigung erforderlich" in (line.remark or "")
        # the flag is visible on the extracted fields too
        assert any(
            (f.notes or "").find("menschliche Bestaetigung erforderlich") >= 0
            for f in extraction.fields
        )

    def test_explicit_number_match_keeps_full_confidence(self):
        line_text = "01.01.03.01.01  Aushub Maschinell  250,000 m3 8,50 2.125,00"
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            stated_total="2125.00",
            lines=[
                _line(
                    "p1-L1",
                    line_text,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.97,
                    page=1,
                    clause="L1",
                    source_document_id=self.SRC,
                ),
            ],
        )
        text = self._source([line_text])
        _extraction, quote = self._ingest(proposal, text)
        assert quote.status is QuoteStatus.PARSED
        assert len(quote.lines) == 1
        line = quote.lines[0]
        assert line.confidence == 0.97  # explicit number -> full confidence
        assert (line.remark or "").find("Bestaetigung erforderlich") < 0

    def test_z_position_bare_number_is_not_description_only(self):
        # The Z-trap: the supplier quotes the bare number 02.01.13.01.02,
        # canonical Z02.01.13.01.02. The source line CARRIES the number, so
        # this is an explicit match - no description-only cap.
        line_text = "02.01.13.01.02  Spezialpflaster Naturstein  120,000 m2 42,00 5.040,00"
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            stated_total="5040.00",
            lines=[
                _line(
                    "p1-L1",
                    line_text,
                    "Z02.01.13.01.02",
                    "42.00",
                    quantity="120.000",
                    unit="m2",
                    line_total="5040.00",
                    confidence=0.94,
                    page=1,
                    clause="L1",
                    source_document_id=self.SRC,
                ),
            ],
        )
        text = self._source([line_text])
        _extraction, quote = self._ingest(proposal, text)
        assert quote.status is QuoteStatus.PARSED
        assert [line.position_number for line in quote.lines] == ["Z02.01.13.01.02"]
        assert quote.lines[0].confidence == 0.94
        assert (quote.lines[0].remark or "").find("Bestaetigung erforderlich") < 0

    def test_ocr_garbled_number_is_not_description_only(self):
        # OCR corruption (0l for 01) still anchors the line to a number. The
        # orchestrator cap applies only to matches with NO position-shaped
        # token anywhere (reviewer finding: scanned_garbage p1-L5 would
        # otherwise be mislabeled description-only).
        line_text = "0l.0l.03.0l.0l  Aushub Maschinell  250,000 m3 8,50 2.125,00"
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            stated_total="2125.00",
            lines=[
                _line(
                    "p1-L1",
                    line_text,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.70,
                    page=1,
                    clause="L1",
                    source_document_id=self.SRC,
                ),
            ],
        )
        text = self._source([line_text])
        _extraction, quote = self._ingest(proposal, text)
        assert quote.status is QuoteStatus.PARSED
        assert len(quote.lines) == 1
        line = quote.lines[0]
        # OCR-garbled number -> NOT capped, keeps its draft confidence
        assert line.confidence == 0.70
        assert (line.remark or "").find("Bestaetigung erforderlich") < 0

    def test_separator_variant_number_is_not_description_only(self):
        # "01 01 03 01 01" (spaces instead of dots) is still the number - the
        # separator-tolerant anchor check must not demote it to description-only.
        line_text = "01 01 03 01 01  Aushub Maschinell  250,000 m3 8,50 2.125,00"
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            stated_total="2125.00",
            lines=[
                _line(
                    "p1-L1",
                    line_text,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.97,
                    page=1,
                    clause="L1",
                    source_document_id=self.SRC,
                ),
            ],
        )
        text = self._source([line_text])
        _extraction, quote = self._ingest(proposal, text)
        assert quote.status is QuoteStatus.PARSED
        assert quote.lines[0].confidence == 0.97


class TestNaiveValidUntil:
    """Regression (WS-1/e2e-deploy, discovered live against DeepSeek v4 Flash):
    a live model writes a Bindefrist ("Angebot gueltig bis 30.09.2027") as a
    JSON date WITHOUT a UTC offset (e.g. "2027-09-30T00:00:00"), which pydantic
    parses as a naive datetime. The frozen SupplierQuote contract
    (spec/contracts/supplier.py) validates ``valid_until < received_at`` and
    T07's R13 rule compares ``valid_until < now`` - both against an
    aware datetime, which previously raised
    ``TypeError: can't compare offset-naive and offset-aware datetimes`` and
    crashed the whole ingest instead of producing a clean result. This was
    invisible under every recorded fixture (all hand-written with an explicit
    "Z"/"+00:00" offset - see PDF_PROPOSAL above). The fix normalises a naive
    ``valid_until`` to UTC in the extractor, at the model-output boundary,
    without touching the frozen contract or the rulebook.
    """

    TOKEN = "TknN41veV4l1dUnt1lR3gr3ss10nTst0"
    SRC = "src_naive_valid_until_0001"
    LINE_TEXT = "01.01.03.01.01  Aushub Maschinell  250,000 m3 8,50 2.125,00"

    def _source(self) -> str:
        return (
            "# DOCLING_EXPORT v1\n"
            f"source_document_id: {self.SRC}\n"
            "source_format: pdf\n"
            "---- page 1 ----\n"
            f"{self.LINE_TEXT}\n"
        )

    def _ingest_with(self, request: PriceRequest, proposal: dict):
        return ingest_reply(
            self._source(),
            lv_positions=POSITIONS,
            request=request,
            model_call=_model_call(proposal),
        )

    def test_naive_valid_until_does_not_crash_and_normalises_to_utc(self):
        request = _request(self.TOKEN, "req_naive_valid_until_0001")
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            valid_until="2027-09-30T00:00:00",  # NO UTC offset - the live-model shape
            stated_total="2125.00",
            lines=[
                _line(
                    "p1-L1",
                    self.LINE_TEXT,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.95,
                    page=1,
                    clause="L1",
                    source_document_id=self.SRC,
                ),
            ],
        )
        _extraction, quote = self._ingest_with(request, proposal)
        assert quote.status is QuoteStatus.PARSED
        assert quote.valid_until is not None
        assert quote.valid_until.tzinfo is not None
        assert quote.valid_until == datetime(2027, 9, 30, tzinfo=UTC)

    def test_aware_valid_until_passes_through_unchanged(self):
        # An already-aware value (every recorded fixture, e.g. PDF_PROPOSAL
        # above) must NOT be altered by the new normalisation step.
        request = _request(self.TOKEN, "req_naive_valid_until_0002")
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            valid_until="2027-09-30T00:00:00+02:00",  # aware, non-UTC offset
            stated_total="2125.00",
            lines=[
                _line(
                    "p1-L1",
                    self.LINE_TEXT,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.95,
                    page=1,
                    clause="L1",
                    source_document_id=self.SRC,
                ),
            ],
        )
        _extraction, quote = self._ingest_with(request, proposal)
        assert quote.valid_until == datetime(2027, 9, 30, tzinfo=timezone(timedelta(hours=2)))
        assert quote.valid_until.utcoffset().total_seconds() == 2 * 3600

    def test_null_valid_until_stays_null(self):
        request = _request(self.TOKEN, "req_naive_valid_until_0003")
        proposal = _proposal(
            self.TOKEN,
            self.SRC,
            "pdf",
            valid_until=None,
            stated_total="2125.00",
            lines=[
                _line(
                    "p1-L1",
                    self.LINE_TEXT,
                    "01.01.03.01.01",
                    "8.50",
                    quantity="250.000",
                    unit="m3",
                    line_total="2125.00",
                    confidence=0.95,
                    page=1,
                    clause="L1",
                    source_document_id=self.SRC,
                ),
            ],
        )
        _extraction, quote = self._ingest_with(request, proposal)
        assert quote.valid_until is None
        assert (quote.lines[0].remark or "").find("Bestaetigung erforderlich") < 0
