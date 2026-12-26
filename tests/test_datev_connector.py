"""M4 unit tests: DATEV EXTF Buchungsstapel connector (fixed-width, no DB).

Hermetic by construction: pure bytes in, pure bytes out - no network, no
database, no proprietary DATEV material.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from domains.construction.connectors.datev_format import (
    CHARSET,
    DEFAULT_REVENUE_ACCOUNT,
    RECORD_LENGTH,
    BookingLine,
    DatevBatchResult,
    DatevError,
    DatevHeader,
    booking_batch_from_priced,
    booking_batch_result_from_priced,
    format_amount,
    parse_extf,
    render_batch,
)


def _make_priced_lv(*, first_text: str = "Erdarbeiten für Baugrube"):
    from spec.contracts.priced import Citation, PricedLV, PricedPosition

    def pos(number: str, text: str, qty: str, price: str):
        return PricedPosition(
            position_number=number,
            kurztext=text,
            quantity=Decimal(qty),
            unit="m3",
            unit_price=Decimal(price),
            item_type="Grundposition",
            citation=Citation(source_document_id="doc", clause=f"LG03/UG01/Pos{number}"),
            source_quote_id="quote_test",
        )

    return PricedLV(
        priced_lv_id="plv_test",
        tender_id="tnd_test",
        source_document_id="doc",
        positions=[
            pos("01", first_text, "10.000", "25.5"),
            pos("02", "Beton C25/30", "2.000", "100"),
        ],
    )


def _batch(priced_lv=None, **kwargs) -> DatevBatchResult:
    return booking_batch_result_from_priced(priced_lv or _make_priced_lv(), **kwargs)


def _records(content: bytes) -> list[str]:
    lines = content.decode(CHARSET).replace("\r\n", "\n").split("\n")
    return [line for line in lines if line]


# ---------------------------------------------------------------------------
# Header + record layout
# ---------------------------------------------------------------------------
def test_output_starts_with_extf_datev_header():
    content = _batch().content
    assert content[:4] == b"EXTF"
    assert content[4:9] == b"DATEV"
    assert content[9:12] == b"700"  # documented EXTF file version
    assert content[12:14] == b"16"  # documented Buchungsstapel format id


def test_every_record_is_exactly_256_bytes():
    records = _records(_batch().content)
    assert len(records) == 3  # header + 2 priced positions
    assert all(len(record) == RECORD_LENGTH for record in records)


def test_records_decode_as_cp1252_with_umlauts():
    lv = _make_priced_lv(first_text="Aushub und Erdarbeiten für Gebäude")
    doc = parse_extf(_batch(lv).content)
    assert "für" in doc["rows"][0]["text"]


# ---------------------------------------------------------------------------
# Amounts (German decimal comma) round-trip
# ---------------------------------------------------------------------------
def test_betrag_fields_parse_back_to_input_amounts():
    doc = parse_extf(_batch().content)
    amounts = {row["document_ref"]: row["amount"] for row in doc["rows"]}
    assert amounts["01"] == pytest.approx(255.0)  # 10.000 * 25.5
    assert amounts["02"] == pytest.approx(200.0)  # 2.000 * 100


def test_betrag_is_german_comma_right_aligned():
    records = _records(_batch().content)
    betrag = records[1][:10]  # first data record, Betrag field
    assert betrag == "    255,00".rjust(10)
    assert betrag.strip() == "255,00"
    assert betrag.endswith(",00")


def test_parse_extf_round_trips_writer_output():
    header = DatevHeader(generated_at="150920260800")
    line = BookingLine(
        amount=Decimal("-1234.56"),
        debit_credit="H",
        account="12000",
        contra_account="8400",
        document_ref="07",
        text="Nachlass auf RN",
        belegdatum="150926",
        kostenstelle="100",
    )
    doc = parse_extf(render_batch(header, [line]))
    row = doc["rows"][0]
    assert row["amount"] == pytest.approx(-1234.56)
    assert row["debit_credit"] == "H"
    assert row["account"] == "12000"
    assert row["contra_account"] == "8400"
    assert row["document_ref"] == "07"
    assert row["text"] == "Nachlass auf RN"
    assert row["belegdatum"] == "150926"
    assert row["kostenstelle"] == "100"


def test_parse_extf_round_trips_full_priced_batch():
    lv = _make_priced_lv()
    doc = parse_extf(_batch(lv).content)
    assert [row["amount"] for row in doc["rows"]] == pytest.approx([255.0, 200.0])
    assert doc["header"]["format_name"] == "Buchungsstapel"


def test_format_amount_german_comma_and_overflow():
    assert format_amount(Decimal(255)) == "    255,00"
    assert format_amount(Decimal("-50.25")) == "    -50,25"
    with pytest.raises(DatevError, match="amount_overflow"):
        format_amount(Decimal("99999999.99"))  # 11 chars > 10-wide field


# ---------------------------------------------------------------------------
# Chart of accounts (configurable, never invented)
# ---------------------------------------------------------------------------
def test_account_numbers_match_provided_chart():
    chart = {"Grundposition": "6200", "Eventualposition": "6300"}
    doc = parse_extf(_batch(chart=chart).content)
    assert {row["contra_account"] for row in doc["rows"]} == {"6200"}
    assert {row["account"] for row in doc["rows"]} == {"10000"}  # debtor default


def test_custom_chart_override_changes_accounts():
    default_doc = parse_extf(_batch().content)
    assert {row["contra_account"] for row in default_doc["rows"]} == {"8400"}
    custom_doc = parse_extf(_batch(chart={"Grundposition": "7300"}).content)
    assert {row["contra_account"] for row in custom_doc["rows"]} == {"7300"}


def test_missing_mapping_falls_back_to_default_and_is_reported():
    result = _batch(
        chart={"Eventualposition": "8400"},
        default_revenue_account="6500",
    )
    doc = parse_extf(result.content)
    # every position is Grundposition -> no chart entry -> designated default
    assert {row["contra_account"] for row in doc["rows"]} == {"6500"}
    assert result.unmapped == ["Grundposition"]


def test_default_sample_chart_is_skr04_style_and_reports_nothing():
    result = _batch()
    assert result.unmapped == []  # sample chart covers all four classes
    assert {row["contra_account"] for row in parse_extf(result.content)["rows"]} == {
        DEFAULT_REVENUE_ACCOUNT
    }


def test_batch_result_summary():
    result = _batch()
    assert result.line_count == 2
    assert result.total == Decimal("455.00")  # 255 + 200, HALF_UP 2dp
    assert result.unmapped == []


def test_compat_wrapper_returns_bytes_only():
    content = booking_batch_from_priced(_make_priced_lv())
    assert isinstance(content, bytes)
    assert content.startswith(b"EXTF")


def test_bad_account_is_typed_error_not_garbage():
    with pytest.raises(DatevError, match="konto"):
        render_batch(
            DatevHeader(generated_at="150920260800"),
            [BookingLine(amount=Decimal(1), account="12A00")],
        )


def test_bad_header_timestamp_is_typed_error():
    with pytest.raises(DatevError, match="timestamp"):
        DatevHeader(generated_at="NOTATIME").render()
