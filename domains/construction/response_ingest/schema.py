"""T05: model output schema for the GroundedExtractor.

This module is the *untrusted model output* contract: the single JSON object the
reply-ingest LLM must return. It composes types imported from the FROZEN contract
layer (``spec.contracts``) and adds envelope-level invariants that shape raw model
output before it is mapped onto ``ExtractionResult`` / ``SupplierQuote``.

Nothing here redefines a contract type. Redefining would be a contract breach
(``spec/agents/AGENTS.md`` §2).

Grounding rule encoded here and enforced downstream:
    ``citation=None`` => UNGROUNDED => excluded from the bid.
    A citation without ``page`` AND without ``clause`` has no usable anchor, so the
    envelope rejects it; the value must then be re-emitted with ``citation=null``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation

from pydantic import Field, field_validator, model_validator

from spec.contracts.base import (
    CertusModel,
    Citation,
    Confidence,
    CurrencyCode,
    Money,
    Quantity,
    UnitOfMeasure,
    UnitPrice,
)
from spec.contracts.extraction import SourceFormat
from spec.contracts.supplier import TOKEN_MIN_LEN, QuoteStatus


def _guard_decimal_places(value: object, places: int) -> object:
    """FINDING D (fixed): never leak a raw ``decimal.InvalidOperation``.

    The FROZEN contract's ``quantize()`` (spec/contracts/base.py) overflows
    the default decimal context for astronomically large finite numbers
    (e.g. ``1e26``), raising an untyped ``InvalidOperation`` that pydantic
    does not wrap into ``ValidationError``. This before-validator performs
    the same quantize defensively and re-raises as ``ValueError`` (which
    pydantic wraps), so the schema boundary is exception-type-safe.

    Non-numeric strings (e.g. "8,50") are left untouched here — the
    contract's own ``_coerce_decimal`` handles Austrian comma notation, and
    its error is already a proper ``ValueError``.
    """
    if value is None or isinstance(value, bool):
        return value
    if not isinstance(value, (str, int, float, Decimal)):
        return value
    try:
        d = value if isinstance(value, Decimal) else Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        return value  # let the contract's own coercion produce its error
    if not d.is_finite():
        return value
    try:
        d.quantize(Decimal(1).scaleb(-places))
    except InvalidOperation as exc:
        raise ValueError(
            f"value {value!r} is too large to represent as a {places}-decimal-place number"
        ) from exc
    return value


__all__ = [
    "GroundedExtractorOutput",
    "LineDraft",
    "QuoteHeaderDraft",
    "UnmappedDraft",
]


class LineDraft(CertusModel):
    """One priced line of the supplier reply, as read by the model.

    ``position_number`` is the model's PROPOSAL only. Deterministic code verifies
    it against the LV / ``disclosed_positions`` before it may become a
    ``QuoteLine``. ``citation=None`` marks the line UNGROUNDED.
    """

    raw_line_id: str = Field(
        ..., min_length=1, description="Stable source anchor, e.g. 'p1-L4' or 'row5'"
    )
    source_text: str = Field(..., min_length=1, description="Verbatim text of the source line")
    position_number: str | None = Field(
        None, description="Proposed dotted LV position number; None = not mapped"
    )
    unit_price: UnitPrice = Field(..., description="Supplier Einheitspreis, as written")
    quantity: Quantity | None = Field(None, description="Quantity the supplier priced, if restated")
    unit: UnitOfMeasure | None = Field(
        None, description="Unit the supplier wrote - never 'corrected'"
    )
    line_total: Money | None = Field(None, description="Supplier-stated line total, as written")
    lead_time_days: int | None = Field(None, ge=0)
    alternative: bool = Field(
        False, description="Supplier offered an Alternativangebot for this line"
    )
    confidence: Confidence = Field(
        ..., description="Extractor confidence that the value + mapping are right"
    )
    citation: Citation | None = Field(
        None,
        description="Exact source anchor; None = UNGROUNDED and never usable downstream",
    )
    notes: str | None = Field(None, max_length=2000)

    # FINDING D (fixed): pre-flight the frozen quantize() so an astronomically
    # large finite number (e.g. 1e26) becomes a pydantic ValidationError, never
    # a leaked raw decimal.InvalidOperation.
    @field_validator("unit_price", "line_total", mode="before")
    @classmethod
    def _guard_2dp(cls, value: object) -> object:
        return _guard_decimal_places(value, 2)

    @field_validator("quantity", mode="before")
    @classmethod
    def _guard_3dp(cls, value: object) -> object:
        return _guard_decimal_places(value, 3)

    @model_validator(mode="after")
    def _citation_anchor(self) -> LineDraft:
        if self.citation is not None and self.citation.page is None and not self.citation.clause:
            raise ValueError(
                f"line {self.raw_line_id!r}: a citation must carry a page or a "
                f"clause (sheet!cell / line anchor); set citation=null instead"
            )
        return self


class UnmappedDraft(CertusModel):
    """A priced/suspicious line the model could not tie to an LV position.

    Never dropped: it is emitted as an ``ExtractedField`` and stays visible to the
    human reviewer. ``citation=None`` makes it UNGROUNDED.
    """

    raw_line_id: str = Field(..., min_length=1)
    source_text: str = Field(..., min_length=1)
    confidence: Confidence
    citation: Citation | None = None
    notes: str | None = Field(None, max_length=2000)


class QuoteHeaderDraft(CertusModel):
    """Quote-level fields the supplier actually stated. Metadata (request_id,
    tender_id, package_id, supplier_id, token) is resolved by code from the
    PriceRequest registry - never taken from the model.
    """

    status: QuoteStatus = QuoteStatus.RECEIVED
    valid_until: datetime | None = Field(None, description="Bindefrist as stated")
    currency: CurrencyCode = "EUR"
    nachlass_percent: Quantity | None = Field(
        None, description="Blanket discount (Nachlass) the supplier applied, in %"
    )
    stated_total: Money | None = Field(None, description="Supplier-stated grand total, as written")
    conditions: list[str] = Field(
        default_factory=list, description="Vorbehalte / conditions, verbatim"
    )
    decline_reason: str | None = Field(
        None, max_length=2000, description="Free text if the supplier declined"
    )

    # FINDING D (fixed): same boundary hardening as LineDraft.
    @field_validator("stated_total", mode="before")
    @classmethod
    def _guard_2dp(cls, value: object) -> object:
        return _guard_decimal_places(value, 2)

    @field_validator("nachlass_percent", mode="before")
    @classmethod
    def _guard_3dp(cls, value: object) -> object:
        return _guard_decimal_places(value, 3)

    @model_validator(mode="after")
    def _decline_shape(self) -> QuoteHeaderDraft:
        if self.status is QuoteStatus.DECLINED and self.stated_total is not None:
            raise ValueError("a declined quote must not carry a stated_total")
        return self


class GroundedExtractorOutput(CertusModel):
    """The single JSON object the reply-ingest model must return.

    Maps onto ``ExtractionResult`` + ``SupplierQuote`` (see DESIGN.md §5-6).
    """

    schema_version: str = "1.0"
    token: str = Field(
        ...,
        min_length=TOKEN_MIN_LEN,
        description="Request token from the metadata, verbatim; the audit anchor",
    )
    source_document_id: str = Field(..., min_length=1)
    source_format: SourceFormat

    quote: QuoteHeaderDraft
    lines: list[LineDraft] = Field(default_factory=list)
    unmapped: list[UnmappedDraft] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_line_ids(self) -> GroundedExtractorOutput:
        seen: set[str] = set()
        lines_and_unmapped: list[LineDraft | UnmappedDraft] = [*self.lines, *self.unmapped]
        for line in lines_and_unmapped:
            if line.raw_line_id in seen:
                raise ValueError(f"duplicate raw_line_id {line.raw_line_id!r}")
            seen.add(line.raw_line_id)
        return self

    @model_validator(mode="after")
    def _declined_is_empty(self) -> GroundedExtractorOutput:
        if self.quote.status is QuoteStatus.DECLINED and (self.lines or self.unmapped):
            raise ValueError("a declined quote must carry zero lines and zero unmapped entries")
        return self
