"""Priced LV contracts - the Preisspiegel and the export payload.

FROZEN. ``Preisspiegel`` is produced by T06 (reconcile); ``PricedLV`` is the
validated artifact T07 checks and T08 exports.

Money rules encoded here
------------------------
- Einheitspreis and every total: exactly 2 decimal places.
- Positionspreis = quantity (3dp) x Einheitspreis (2dp), rounded HALF_UP to 2dp.
- Eventualpositionen are priced but EXCLUDED from the Angebotssumme.
- No price may enter a PricedPosition without a source quote and a citation.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Optional

from pydantic import Field, model_validator

from .base import (
    CertusModel,
    Citation,
    Confidence,
    CurrencyCode,
    Money,
    Percent,
    Quantity,
    UnitOfMeasure,
    UnitPrice,
    new_id,
    utc_now,
)
from .tender import ItemType

_CENT = Decimal("0.01")


def line_total(quantity: Decimal, unit_price: Decimal) -> Decimal:
    """Positionspreis = Menge x EP, rounded HALF_UP to 2 decimals.

    The single sanctioned rounding rule in Certus. Do not reimplement it.
    """
    return (Decimal(quantity) * Decimal(unit_price)).quantize(
        _CENT, rounding=ROUND_HALF_UP
    )


class PriceOrigin(str, Enum):
    """Where a unit price came from. Drives reviewer trust and audit defence."""

    SUPPLIER_QUOTE = "supplier_quote"
    """Directly from an ingested, grounded supplier line. The only origin the
    walking skeleton uses."""

    HISTORICAL = "historical"
    """From a prior project. Requires human confirmation."""

    ESTIMATE = "estimate"
    """Internally estimated. Requires human confirmation."""

    MANUAL = "manual"
    """Typed in by the reviewer. Always trusted, always logged."""


class PriceComponents(CertusModel):
    """OENORM Preisanteile split of an Einheitspreis.

    Optional in v0, but modelled now because the export schema carries it and
    Austrian public clients ask for the Lohnanteil.
    """

    lohnanteil: Optional[Money] = Field(None, description="Labour share of the EP")
    sonstiges: Optional[Money] = Field(None, description="Material/other share of the EP")

    @model_validator(mode="after")
    def _non_negative(self) -> "PriceComponents":
        for name in ("lohnanteil", "sonstiges"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"{name} must not be negative")
        return self

    def sum(self) -> Optional[Decimal]:
        if self.lohnanteil is None and self.sonstiges is None:
            return None
        return (self.lohnanteil or Decimal("0.00")) + (self.sonstiges or Decimal("0.00"))


class PricedPosition(CertusModel):
    """One LV position with an accepted price and its provenance."""

    position_number: str = Field(..., min_length=1)
    kurztext: str = Field(..., max_length=60, description="Copied from the Position")
    quantity: Quantity
    unit: UnitOfMeasure
    item_type: ItemType = ItemType.GRUNDPOSITION

    unit_price: UnitPrice = Field(..., description="Accepted Einheitspreis")
    components: Optional[PriceComponents] = None

    origin: PriceOrigin = PriceOrigin.SUPPLIER_QUOTE
    source_quote_id: Optional[str] = Field(
        None, description="SupplierQuote the price came from"
    )
    source_supplier_id: Optional[str] = Field(None)
    citation: Optional[Citation] = Field(
        None, description="Anchor in the supplier document; required for quoted prices"
    )
    confidence: Confidence = 1.0
    reviewed_by: Optional[str] = Field(
        None, description="Human who accepted this price"
    )
    notes: Optional[str] = Field(None, max_length=2000)

    @model_validator(mode="after")
    def _check_price(self) -> "PricedPosition":
        if self.unit_price < 0:
            raise ValueError("unit_price must not be negative")
        if self.origin is PriceOrigin.SUPPLIER_QUOTE:
            if not self.source_quote_id:
                raise ValueError(
                    "a SUPPLIER_QUOTE price requires source_quote_id (provenance)"
                )
            if self.citation is None:
                raise ValueError(
                    "a SUPPLIER_QUOTE price requires a citation; ungrounded prices "
                    "must not enter the PricedLV"
                )
        if self.origin in {PriceOrigin.HISTORICAL, PriceOrigin.ESTIMATE} and not self.reviewed_by:
            raise ValueError(
                f"a {self.origin.value} price requires reviewed_by before it may be exported"
            )
        if self.components is not None:
            total = self.components.sum()
            if total is not None and total != self.unit_price:
                raise ValueError(
                    f"Preisanteile {total} do not sum to the Einheitspreis {self.unit_price}"
                )
        return self

    @property
    def total_price(self) -> Decimal:
        """Positionspreis, HALF_UP to 2dp."""
        return line_total(self.quantity, self.unit_price)

    @property
    def counts_toward_total(self) -> bool:
        return self.item_type is not ItemType.EVENTUALPOSITION


# --------------------------------------------------------------------------
# Preisspiegel
# --------------------------------------------------------------------------


class PreisspiegelCell(CertusModel):
    """One supplier's price for one position in the comparison grid."""

    supplier_id: str = Field(..., min_length=1)
    quote_id: str = Field(..., min_length=1)
    unit_price: Optional[UnitPrice] = Field(None, description="None = not quoted")
    confidence: Confidence = 1.0
    citation: Optional[Citation] = None
    is_outlier: bool = Field(
        False, description="Flagged as implausible against the peer spread"
    )
    remark: Optional[str] = Field(None, max_length=1000)


class PreisspiegelRow(CertusModel):
    """All supplier prices for one LV position, plus the selection."""

    position_number: str = Field(..., min_length=1)
    quantity: Quantity
    unit: UnitOfMeasure
    cells: list[PreisspiegelCell] = Field(default_factory=list)
    selected_supplier_id: Optional[str] = Field(
        None, description="Supplier whose price is carried into the PricedLV"
    )
    selection_rationale: Optional[str] = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _check_row(self) -> "PreisspiegelRow":
        seen: set[str] = set()
        for cell in self.cells:
            if cell.supplier_id in seen:
                raise ValueError(
                    f"supplier {cell.supplier_id} appears twice for position "
                    f"{self.position_number}"
                )
            seen.add(cell.supplier_id)
        if self.selected_supplier_id and self.selected_supplier_id not in seen:
            raise ValueError(
                f"selected supplier {self.selected_supplier_id} has no cell in "
                f"position {self.position_number}"
            )
        return self

    @property
    def quoted_prices(self) -> list[Decimal]:
        return [c.unit_price for c in self.cells if c.unit_price is not None]

    @property
    def cheapest(self) -> Optional[PreisspiegelCell]:
        priced = [c for c in self.cells if c.unit_price is not None]
        return min(priced, key=lambda c: c.unit_price) if priced else None


class Preisspiegel(CertusModel):
    """Position x supplier price comparison. Output of T06, reviewed by T09."""

    preisspiegel_id: str = Field(default_factory=lambda: new_id("pss"))
    tender_id: str = Field(..., min_length=1)
    package_ids: list[str] = Field(default_factory=list)
    supplier_ids: list[str] = Field(default_factory=list)
    currency: CurrencyCode = "EUR"
    generated_at: datetime = Field(default_factory=utc_now)
    rows: list[PreisspiegelRow] = Field(default_factory=list)
    gaps: list[str] = Field(
        default_factory=list,
        description="Position numbers with no usable quote; block a complete export",
    )

    @model_validator(mode="after")
    def _unique_rows(self) -> "Preisspiegel":
        seen: set[str] = set()
        for row in self.rows:
            if row.position_number in seen:
                raise ValueError(f"duplicate Preisspiegel row {row.position_number}")
            seen.add(row.position_number)
        return self

    @property
    def coverage(self) -> float:
        """Share of rows with a selected price, in [0,1]."""
        if not self.rows:
            return 0.0
        chosen = sum(1 for r in self.rows if r.selected_supplier_id)
        return chosen / len(self.rows)


# --------------------------------------------------------------------------
# Priced LV
# --------------------------------------------------------------------------


class PricedLV(CertusModel):
    """The fully priced Leistungsverzeichnis, ready for compliance + export."""

    priced_lv_id: str = Field(default_factory=lambda: new_id("plv"))
    tender_id: str = Field(..., min_length=1)
    source_document_id: str = Field(
        ..., min_length=1, description="The original .ONLV this must round-trip against"
    )
    currency: CurrencyCode = "EUR"
    created_at: datetime = Field(default_factory=utc_now)

    positions: list[PricedPosition] = Field(..., min_length=1)
    preisspiegel_id: Optional[str] = None
    umsatzsteuer_percent: Percent = Field(default=Decimal("20.00"))

    nachlass_percent: Optional[Percent] = Field(
        None, description="Blanket Nachlass applied to the Angebotssumme"
    )
    approved_by: Optional[str] = Field(
        None, description="Human who released this LV; required before export"
    )
    approved_at: Optional[datetime] = None

    @model_validator(mode="after")
    def _check_lv(self) -> "PricedLV":
        seen: set[str] = set()
        for pos in self.positions:
            if pos.position_number in seen:
                raise ValueError(f"duplicate priced position {pos.position_number}")
            seen.add(pos.position_number)
        if self.approved_at and not self.approved_by:
            raise ValueError("approved_at without approved_by")
        return self

    # -- sums ------------------------------------------------------------

    @property
    def nettosumme(self) -> Decimal:
        """Angebotssumme netto. Eventualpositionen are EXCLUDED."""
        total = sum(
            (p.total_price for p in self.positions if p.counts_toward_total),
            Decimal("0.00"),
        )
        return total.quantize(_CENT, rounding=ROUND_HALF_UP)

    @property
    def eventual_summe(self) -> Decimal:
        """Sum of Eventualpositionen, reported separately per OENORM practice."""
        total = sum(
            (p.total_price for p in self.positions if not p.counts_toward_total),
            Decimal("0.00"),
        )
        return total.quantize(_CENT, rounding=ROUND_HALF_UP)

    @property
    def nettosumme_nach_nachlass(self) -> Decimal:
        if self.nachlass_percent is None:
            return self.nettosumme
        factor = (Decimal("100.00") - self.nachlass_percent) / Decimal("100")
        return (self.nettosumme * factor).quantize(_CENT, rounding=ROUND_HALF_UP)

    @property
    def umsatzsteuer(self) -> Decimal:
        base = self.nettosumme_nach_nachlass
        return (base * self.umsatzsteuer_percent / Decimal("100")).quantize(
            _CENT, rounding=ROUND_HALF_UP
        )

    @property
    def bruttosumme(self) -> Decimal:
        return self.nettosumme_nach_nachlass + self.umsatzsteuer

    @property
    def is_approved(self) -> bool:
        return bool(self.approved_by)


__all__ = [
    "PriceComponents",
    "PriceOrigin",
    "PricedLV",
    "PricedPosition",
    "Preisspiegel",
    "PreisspiegelCell",
    "PreisspiegelRow",
    "line_total",
]
