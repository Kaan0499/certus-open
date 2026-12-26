"""DATEV EXTF "Buchungsstapel" connector (domain-owned, WS-3, M4).

Lives in the DOMAIN layer, not ``core/integrations``: the enforced architecture
contract (``.importlinter`` - "Domains never import core") forbids domains from
importing core, and this codec's only consumer is the DATEV export connector
here. The stale ``core/integrations/__pycache__/datev.*.pyc`` artifact from the
pre-contract relocation was removed.

Format: the documented core of the classic DATEV fixed-record ASCII exchange.
- Header record: ``EXTF`` magic + ``DATEV`` tag + file version 700 + format id
  16 (Buchungsstapel) + format version + DDMMYYYYHHMM generation timestamp.
- Data records: Betrag (German decimal comma, right-aligned), Soll/Haben-Kz,
  9-stellig Konto / Gegenkonto (``0`` = none), Belegfeld 1 (document
  reference), Buchungstext, Belegdatum (DDMMYY), Kostenstelle.
- Every record is exactly 256 bytes, space-padded, cp1252-encoded.

Honesty note (see also docs/DATEV_INTEGRATION.md):
- The core layout above follows DATEV's *publicly documented* conventions.
  Offsets for fields beyond that core (Belegdatum/Kostenstelle placement, the
  header info block) are MARKED-CERTUS-NORMALIZED: they follow the documented
  field ordering but must be confirmed in a real DATEV import before any
  certification claim.
- Accounts are never invented: a configurable chart (LV position class ->
  DATEV account; default = a documented SKR04-style sample) resolves every
  booking. Classes without a chart entry are booked to the designated default
  revenue account and reported in the result's ``unmapped`` list.
- What still needs the client: their real SKR03/SKR04 chart and one successful
  import into their DATEV Unternehmen Online.
- Tender *import* stays in the AVA family (ONLV/GAEB): an EXTF file offered as
  a tender escalates typed rather than being force-fitted into frozen
  contracts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from spec.contracts.priced import PricedLV

__all__ = [
    "ACCOUNT_WIDTH",
    "AMOUNT_WIDTH",
    "CHARSET",
    "DATEV_TAG",
    "DEFAULT_CHART",
    "DEFAULT_DEBTOR_ACCOUNT",
    "DEFAULT_REVENUE_ACCOUNT",
    "EXTF_FILE_VERSION",
    "EXTF_MAGIC",
    "FORMAT_NAME",
    "FORMAT_NUMBER",
    "FORMAT_VERSION",
    "RECORD_LENGTH",
    "TIMESTAMP_FMT",
    "BookingLine",
    "DatevBatchResult",
    "DatevError",
    "DatevHeader",
    "booking_batch_from_priced",
    "booking_batch_result_from_priced",
    "extf_escape",
    "format_amount",
    "parse_extf",
    "render_batch",
]

# ---------------------------------------------------------------------------
# Format constants (documented EXTF core facts)
# ---------------------------------------------------------------------------
EXTF_MAGIC = "EXTF"
DATEV_TAG = "DATEV"
EXTF_FILE_VERSION = "700"  # documented EXTF file version
FORMAT_NAME = "Buchungsstapel"
FORMAT_NUMBER = "16"  # documented DATEV format id for Buchungsstapel
FORMAT_VERSION = "11"
TIMESTAMP_FMT = "%d%m%Y%H%M"  # documented DDMMYYYYHHMM
RECORD_LENGTH = 256
CHARSET = "cp1252"  # DATEV ANSI; latin-1 is the 1:1 fallback

AMOUNT_WIDTH = 10  # Betrag, right-aligned, German decimal comma
ACCOUNT_WIDTH = 9  # Konto/Gegenkonto, 9-stellig (documented)
BELEGFELD1_WIDTH = 60
TEXT_WIDTH = 60  # documented Buchungstext limit
DATE_WIDTH = 6  # DDMMYY
COST_CENTER_WIDTH = 5

_CENT = Decimal("0.01")


class DatevError(Exception):
    """Typed DATEV conformance failure."""


# ---------------------------------------------------------------------------
# Chart of accounts - accounts are never invented
# ---------------------------------------------------------------------------
#: Documented SKR04-style SAMPLE mapping (LV position class -> revenue
#: account). SKR04 8400 = "Erlöse 19 % Vorsteuerabzug"; Debitoren in SKR03
#: and SKR04 both start at 10000. A client's REAL chart replaces this via the
#: ``chart`` parameter - these are documented sample defaults, not truth.
DEFAULT_CHART: dict[str, str] = {
    "Grundposition": "8400",
    "Pauschalposition": "8400",
    "Zuschlagsposition": "8400",
    "Eventualposition": "8400",
}
DEFAULT_DEBTOR_ACCOUNT = "10000"
DEFAULT_REVENUE_ACCOUNT = "8400"  # designated fallback when the chart misses


def extf_escape(value: str) -> str:
    """EXTF CSV-variant quoting: wrap in double quotes, double embedded quotes.

    Belongs to the variable-length EXTF CSV variant; kept for callers and the
    conformance tests. The fixed-record writer below needs no quoting.
    """
    return '"' + str(value).replace('"', '""') + '"'


def format_amount(value: Decimal, width: int = AMOUNT_WIDTH) -> str:
    """German decimal-comma amount, HALF_UP to 2dp, right-aligned to ``width``.

    No thousands separators (documented DATEV convention). Raises instead of
    truncating: a silent loss of cents would corrupt the batch.
    """
    quantized = Decimal(value).quantize(_CENT, rounding=ROUND_HALF_UP)
    rendered = f"{quantized:.2f}".replace(".", ",")
    if len(rendered) > width:
        raise DatevError(f"amount_overflow:{rendered}>{width}chars")
    return rendered.rjust(width)


@dataclass(frozen=True)
class DatevHeader:
    """The 256-byte EXTF header record."""

    format_name: str = FORMAT_NAME
    format_number: str = FORMAT_NUMBER
    exported_by: str = "CERTUS"
    application_info: str = "certus-integration"
    generated_at: str | None = None  # defaults to now (UTC); DDMMYYYYHHMM
    format_version: str = FORMAT_VERSION

    def render(self) -> str:
        ts = self.generated_at or datetime.now(UTC).strftime(TIMESTAMP_FMT)
        try:
            datetime.strptime(ts, TIMESTAMP_FMT)  # noqa: DTZ007 - header timestamp is DATEV export-local; parsed for validation only, never used as an instant
        except ValueError as exc:
            raise DatevError(f"bad_header_timestamp:{ts!r}") from exc
        header = "".join(
            [
                _field(EXTF_MAGIC, 4, name="magic"),
                _field(DATEV_TAG, 5, name="datev_tag"),
                _field(EXTF_FILE_VERSION, 3, name="file_version"),
                _field(self.format_number, 2, name="format_number"),
                _field(self.format_version, 2, name="format_version"),
                _field(ts, 12, name="generated_at"),  # DDMMYYYYHHMM = 12 chars
                _field(self.format_name[:60], 60, name="format_name"),
                _field(self.exported_by[:60], 60, name="exported_by"),
                _field(self.application_info[:60], 60, name="application_info"),
            ]
        )
        return header.ljust(RECORD_LENGTH)


@dataclass(frozen=True)
class BookingLine:
    """One fixed-width booking record.

    ``amount`` is booked via ``debit_credit`` ("S" = Konto is the debit side,
    "H" = credit side), mirroring the documented Umsatz + Soll/Haben-Kz pair.
    ``contra_account`` "0" = none (documented placeholder).
    """

    amount: Decimal
    debit_credit: str = "S"
    account: str = DEFAULT_DEBTOR_ACCOUNT
    contra_account: str = "0"
    document_ref: str = ""  # Belegfeld 1
    text: str = ""  # Buchungstext
    belegdatum: str = ""  # DDMMYY
    kostenstelle: str = ""


@dataclass(frozen=True)
class DatevBatchResult:
    """Batch bytes plus the honest bookkeeping around them."""

    content: bytes
    line_count: int
    total: Decimal
    unmapped: list[str]  # LV position classes with no chart entry (never silent)


def _field(value: str, width: int, *, align: str = "left", name: str = "field") -> str:
    if len(value) > width:
        raise DatevError(f"field_overflow:{name}:{value!r}>{width}chars")
    return value.ljust(width) if align == "left" else value.rjust(width)


def _numeric_field(value: str, width: int, name: str) -> str:
    if value and not value.isdigit():
        raise DatevError(f"bad_numeric_field:{name}:{value!r}")
    return _field(value, width, align="right", name=name)


def render_batch(header: DatevHeader, lines: Sequence[BookingLine]) -> bytes:
    """Render header + booking lines as fixed-width 256-byte records."""
    records = [header.render(), *(_render_booking_line(line) for line in lines)]
    return ("\r\n".join(records) + "\r\n").encode(CHARSET)


def _render_booking_line(line: BookingLine) -> str:
    if line.debit_credit not in {"S", "H"}:
        raise DatevError(f"bad_debit_credit:{line.debit_credit!r}")
    if line.belegdatum and not (line.belegdatum.isdigit() and len(line.belegdatum) <= DATE_WIDTH):
        raise DatevError(f"bad_belegdatum:{line.belegdatum!r}")
    record = "".join(
        [
            format_amount(line.amount),  # right-aligned, German comma
            _field(line.debit_credit, 1, name="debit_credit"),
            _numeric_field(line.account, ACCOUNT_WIDTH, "konto"),
            _numeric_field(line.contra_account or "0", ACCOUNT_WIDTH, "gegenkonto"),
            _field(line.document_ref[:BELEGFELD1_WIDTH], BELEGFELD1_WIDTH, name="belegfeld1"),
            _field(line.text[:TEXT_WIDTH], TEXT_WIDTH, name="buchungstext"),
            _field(line.belegdatum, DATE_WIDTH, name="belegdatum"),
            _numeric_field(line.kostenstelle, COST_CENTER_WIDTH, "kostenstelle"),
        ]
    )
    return record.ljust(RECORD_LENGTH)


# ---------------------------------------------------------------------------
# Parser - round-trips everything the writer produces
# ---------------------------------------------------------------------------
BOOKING_FIELDS = (
    "Umsatz",
    "Soll/Haben-Kz",
    "Konto",
    "Gegenkonto",
    "Belegfeld 1",
    "Buchungstext",
    "Belegdatum",
    "Kostenstelle",
)


def parse_extf(data: bytes) -> dict[str, Any]:
    """Parse + structurally validate a fixed-record EXTF file.

    Returns ``{"header": {...}, "columns": [...], "rows": [{...}]}``; each row
    carries its Betrag both raw (German comma) and as ``amount: float``.
    """
    try:
        text = data.decode(CHARSET)
    except UnicodeDecodeError as exc:
        raise DatevError("bad_charset") from exc
    records = [line for line in text.replace("\r\n", "\n").split("\n") if line]
    if len(records) < 2:
        raise DatevError("extf_too_short")
    for index, record in enumerate(records):
        if len(record) != RECORD_LENGTH:
            raise DatevError(f"record_length:{index}:{len(record)}!={RECORD_LENGTH}")
    header = records[0]
    if header[: len(EXTF_MAGIC)] != EXTF_MAGIC:
        raise DatevError("missing_extf_magic")
    if header[4 : 4 + len(DATEV_TAG)] != DATEV_TAG:
        raise DatevError("missing_datev_tag")
    file_version = header[9:12].strip()
    if file_version != EXTF_FILE_VERSION:
        raise DatevError(f"unsupported_file_version:{file_version}")
    ts_raw = header[16:28]
    try:
        datetime.strptime(ts_raw, TIMESTAMP_FMT)  # noqa: DTZ007 - header timestamp is DATEV export-local; parsed for validation only, never used as an instant
    except ValueError as exc:
        raise DatevError(f"bad_header_timestamp:{ts_raw!r}") from exc
    rows = [_parse_booking_record(record) for record in records[1:]]
    return {
        "header": {
            "magic": EXTF_MAGIC,
            "datev_tag": DATEV_TAG,
            "file_version": file_version,
            "format_number": header[12:14].strip(),
            "format_version": header[14:16].strip(),
            "generated_at": ts_raw,
            "format_name": header[28:88].strip(),
            "exported_by": header[88:148].strip(),
            "application_info": header[148:208].strip(),
        },
        "columns": list(BOOKING_FIELDS),
        "rows": rows,
    }


def _parse_booking_record(record: str) -> dict[str, Any]:
    amount_raw = record[:AMOUNT_WIDTH].strip()
    try:
        amount = float(amount_raw.replace(",", "."))
    except ValueError as exc:
        raise DatevError(f"bad_amount:{amount_raw!r}") from exc
    return {
        "amount": amount,
        "amount_raw": amount_raw,
        "debit_credit": record[10:11].strip(),
        "account": record[11:20].strip(),
        "contra_account": record[20:29].strip(),
        "document_ref": record[29:89].strip(),
        "text": record[89:149].strip(),
        "belegdatum": record[149:155].strip(),
        "kostenstelle": record[155:160].strip(),
    }


# ---------------------------------------------------------------------------
# Award -> Buchungsstapel projection (the domain's construction mapping)
# ---------------------------------------------------------------------------
def booking_batch_result_from_priced(
    priced_lv: PricedLV,
    *,
    chart: Mapping[str, str] | None = None,
    debtor_account: str = DEFAULT_DEBTOR_ACCOUNT,
    default_revenue_account: str = DEFAULT_REVENUE_ACCOUNT,
    generated_at: str | None = None,
) -> DatevBatchResult:
    """Project awarded positions into an EXTF booking batch.

    Each priced position becomes one booking line: the line total (the single
    sanctioned ``total_price`` rounding) as Umsatz, the debtor account as
    Konto, the chart-resolved revenue account as Gegenkonto and the position
    number as Belegfeld 1. Revenue accounts resolve from ``chart`` by LV
    position class (``item_type``); a class without an entry falls back to
    ``default_revenue_account`` and is reported in ``unmapped`` - never
    silently invented. Amounts are booked "S" (debtor side), the standard
    award->invoice direction.
    """
    resolved = dict(DEFAULT_CHART if chart is None else chart)
    lines: list[BookingLine] = []
    unmapped: list[str] = []
    total = Decimal("0.00")
    for pos in priced_lv.positions:
        position_class = pos.item_type.value
        revenue_account = resolved.get(position_class)
        if revenue_account is None:
            unmapped.append(position_class)
            revenue_account = default_revenue_account
        amount = pos.total_price
        total += amount
        lines.append(
            BookingLine(
                amount=amount,
                debit_credit="S",
                account=debtor_account,
                contra_account=revenue_account,
                document_ref=pos.position_number,
                text=pos.kurztext,
            )
        )
    content = render_batch(DatevHeader(generated_at=generated_at), lines)
    return DatevBatchResult(
        content=content,
        line_count=len(lines),
        total=total.quantize(_CENT, rounding=ROUND_HALF_UP),
        unmapped=sorted(set(unmapped)),
    )


def booking_batch_from_priced(
    priced_lv: PricedLV,
    *,
    debtor_account: str = DEFAULT_DEBTOR_ACCOUNT,
    revenue_account: str = DEFAULT_REVENUE_ACCOUNT,
    generated_at: str | None = None,
    chart: Mapping[str, str] | None = None,
) -> bytes:
    """Compat wrapper returning only the batch bytes (see the result variant)."""
    return booking_batch_result_from_priced(
        priced_lv,
        chart=chart,
        debtor_account=debtor_account,
        default_revenue_account=revenue_account,
        generated_at=generated_at,
    ).content
