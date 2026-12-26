"""Supplier and quote contracts.

FROZEN. ``Supplier`` is produced by T03, ``PriceRequest`` by T04,
``SupplierQuote`` by T05.

Security note encoded here: a supplier NEVER authenticates. They act through an
opaque single-purpose token bound to (supplier, package). The token is the audit
anchor for every inbound reply.
"""

from __future__ import annotations

import secrets
from datetime import datetime
from enum import Enum
from typing import Annotated, Optional

from pydantic import Field, field_validator, model_validator

from .base import (
    CertusModel,
    Citation,
    Confidence,
    CurrencyCode,
    Money,
    Quantity,
    UnitOfMeasure,
    UnitPrice,
    new_id,
    utc_now,
)
from .extraction import SourceFormat
from .packaging import Trade

#: Minimum entropy for an outreach token, in characters of urlsafe base64.
TOKEN_MIN_LEN = 32

#: Pragmatic email pattern. Deliberately NOT pydantic.EmailStr: that would pull
#: in the `email-validator` dependency, and the contract layer stays light.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$"
Email = Annotated[str, Field(pattern=EMAIL_PATTERN, max_length=254)]


def new_token() -> str:
    """Cryptographically random outreach token."""
    return secrets.token_urlsafe(32)


# --------------------------------------------------------------------------
# Supplier
# --------------------------------------------------------------------------


class SupplierSource(str, Enum):
    """Where the supplier record came from - matters for GDPR and trust."""

    UPLOADED_LIST = "uploaded_list"
    """From the GC's own uploaded supplier list. The v0 default."""

    MANUAL = "manual"
    PRIOR_PROJECT = "prior_project"


class Supplier(CertusModel):
    """A subcontractor / material supplier the GC may ask for a price."""

    supplier_id: str = Field(default_factory=lambda: new_id("sup"))
    name: str = Field(..., min_length=1, max_length=200)
    source: SupplierSource = SupplierSource.UPLOADED_LIST

    email: Optional[Email] = Field(None, description="Primary outreach address")
    contact_person: Optional[str] = Field(None, max_length=120)
    phone: Optional[str] = Field(None, max_length=40)

    uid_number: Optional[str] = Field(
        None,
        pattern=r"^ATU\d{8}$",
        description="Austrian UID (VAT) number, format ATU########",
    )
    firmenbuchnummer: Optional[str] = Field(
        None, max_length=20, description="Austrian Firmenbuch number, e.g. FN 123456a"
    )

    trades: list[Trade] = Field(
        default_factory=list, description="Gewerke this supplier can bid"
    )
    postal_code: Optional[str] = Field(None, max_length=10)
    city: Optional[str] = Field(None, max_length=120)
    country: str = Field("AT", pattern=r"^[A-Z]{2}$")
    languages: list[str] = Field(default_factory=lambda: ["de"])

    active: bool = True
    notes: Optional[str] = Field(None, max_length=4000)

    @field_validator("uid_number", mode="before")
    @classmethod
    def _upper_uid(cls, v: Optional[str]) -> Optional[str]:
        # mode="before": normalise case/spacing BEFORE the ATU######## pattern runs.
        return v.upper().replace(" ", "") if isinstance(v, str) else v

    @property
    def is_contactable(self) -> bool:
        """T04 must not dispatch to a supplier that cannot receive a request."""
        return bool(self.active and self.email)


class SupplierMatch(CertusModel):
    """A ranked supplier candidate for one package. Output of T03."""

    package_id: str = Field(..., min_length=1)
    supplier_id: str = Field(..., min_length=1)
    score: Confidence = Field(..., description="Match score in [0,1]")
    reasons: list[str] = Field(
        default_factory=list, description="Human-readable justification for the ranking"
    )


# --------------------------------------------------------------------------
# Outreach
# --------------------------------------------------------------------------


class RequestChannel(str, Enum):
    EMAIL = "email"
    PORTAL_LINK = "portal_link"
    MANUAL = "manual"


class RequestStatus(str, Enum):
    DRAFT = "draft"
    SENT = "sent"
    OPENED = "opened"
    RESPONDED = "responded"
    DECLINED = "declined"
    EXPIRED = "expired"
    FAILED = "failed"


class PriceRequest(CertusModel):
    """A tokenized price request sent to exactly one supplier for one package.

    Output of T04. The ``token`` is the only credential in the loop.
    """

    request_id: str = Field(default_factory=lambda: new_id("req"))
    tender_id: str = Field(..., min_length=1)
    package_id: str = Field(..., min_length=1)
    supplier_id: str = Field(..., min_length=1)

    token: str = Field(
        default_factory=new_token,
        min_length=TOKEN_MIN_LEN,
        description="Opaque, single-purpose, unguessable outreach token",
    )
    channel: RequestChannel = RequestChannel.EMAIL
    status: RequestStatus = RequestStatus.DRAFT

    created_at: datetime = Field(default_factory=utc_now)
    sent_at: Optional[datetime] = None
    due_at: Optional[datetime] = Field(None, description="Abgabefrist for this request")

    subject: Optional[str] = Field(None, max_length=200)
    body_preview: Optional[str] = Field(
        None, max_length=8000, description="Rendered message, retained for the audit log"
    )
    #: Positions disclosed to the supplier. Must be a subset of the package.
    disclosed_positions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_lifecycle(self) -> "PriceRequest":
        if self.status is not RequestStatus.DRAFT and self.sent_at is None:
            raise ValueError(f"status {self.status.value} requires sent_at")
        if self.sent_at and self.sent_at < self.created_at:
            raise ValueError("sent_at precedes created_at")
        if self.due_at and self.due_at < self.created_at:
            raise ValueError("due_at precedes created_at")
        if len(set(self.disclosed_positions)) != len(self.disclosed_positions):
            raise ValueError("disclosed_positions contains duplicates")
        return self

    @property
    def is_open(self) -> bool:
        return self.status in {
            RequestStatus.SENT,
            RequestStatus.OPENED,
        }


# --------------------------------------------------------------------------
# Quote
# --------------------------------------------------------------------------


class QuoteLine(CertusModel):
    """One priced line of a supplier reply, mapped back to an LV position.

    ``unit_price`` is the Einheitspreis. ``total_price`` is redundant on purpose:
    suppliers state it, and a mismatch against quantity x EP is a WARNING the
    reconciler must surface rather than silently overwrite.
    """

    position_number: str = Field(..., min_length=1)
    unit_price: UnitPrice
    quantity: Optional[Quantity] = Field(
        None, description="Quantity the supplier priced, if they restated it"
    )
    unit: Optional[UnitOfMeasure] = Field(
        None, description="Unit the supplier used, for unit-mismatch detection"
    )
    total_price: Optional[Money] = Field(
        None, description="Supplier-stated line total, as written"
    )
    lead_time_days: Optional[int] = Field(None, ge=0)

    confidence: Confidence = Field(
        ..., description="Confidence that this line maps to this LV position"
    )
    citation: Optional[Citation] = Field(
        None, description="Anchor in the supplier's PDF/Excel; None = ungrounded"
    )
    alternative: bool = Field(
        False, description="Supplier offered an Alternativangebot for this position"
    )
    remark: Optional[str] = Field(None, max_length=2000)

    @field_validator("unit_price", "total_price")
    @classmethod
    def _non_negative(cls, v):
        if v is not None and v < 0:
            raise ValueError("prices must not be negative")
        return v

    @property
    def is_grounded(self) -> bool:
        """No citation => must not enter the Preisspiegel."""
        return self.citation is not None


class QuoteStatus(str, Enum):
    RECEIVED = "received"
    """Ingested, not yet validated."""

    PARSED = "parsed"
    """Lines mapped to LV positions."""

    ACCEPTED = "accepted"
    """Human-approved for reconciliation."""

    REJECTED = "rejected"
    DECLINED = "declined"
    """Supplier explicitly declined to bid."""


class SupplierQuote(CertusModel):
    """A supplier's reply, normalised from unstructured PDF/Excel. Output of T05."""

    quote_id: str = Field(default_factory=lambda: new_id("qte"))
    request_id: str = Field(..., min_length=1)
    token: str = Field(
        ...,
        min_length=TOKEN_MIN_LEN,
        description="Token from the originating PriceRequest - the audit anchor",
    )
    tender_id: str = Field(..., min_length=1)
    package_id: str = Field(..., min_length=1)
    supplier_id: str = Field(..., min_length=1)

    status: QuoteStatus = QuoteStatus.RECEIVED
    received_at: datetime = Field(default_factory=utc_now)
    valid_until: Optional[datetime] = Field(None, description="Bindefrist / Zuschlagsfrist")

    currency: CurrencyCode = "EUR"
    lines: list[QuoteLine] = Field(default_factory=list)

    nachlass_percent: Optional[Quantity] = Field(
        None, description="Blanket discount (Nachlass) the supplier applied"
    )
    stated_total: Optional[Money] = Field(
        None, description="Supplier-stated grand total, as written"
    )

    source_document_id: str = Field(
        ..., min_length=1, description="ID of the ingested reply artifact"
    )
    source_format: SourceFormat = SourceFormat.PDF
    extraction_id: Optional[str] = Field(
        None, description="ExtractionResult that produced these lines"
    )
    conditions: list[str] = Field(
        default_factory=list, description="Vorbehalte / conditions stated by the supplier"
    )

    @model_validator(mode="after")
    def _check_quote(self) -> "SupplierQuote":
        seen: set[str] = set()
        for line in self.lines:
            if line.position_number in seen:
                raise ValueError(
                    f"position {line.position_number} priced twice in quote {self.quote_id}"
                )
            seen.add(line.position_number)
        if self.status is QuoteStatus.DECLINED and self.lines:
            raise ValueError("a declined quote must not carry priced lines")
        if self.status in {QuoteStatus.PARSED, QuoteStatus.ACCEPTED} and not self.lines:
            raise ValueError(f"status {self.status.value} requires at least one line")
        if self.valid_until and self.valid_until < self.received_at:
            raise ValueError("valid_until precedes received_at")
        return self

    @property
    def grounded_lines(self) -> list[QuoteLine]:
        """Only these may enter the Preisspiegel."""
        return [line for line in self.lines if line.is_grounded]

    @property
    def priced_position_numbers(self) -> list[str]:
        return [line.position_number for line in self.lines]


__all__ = [
    "EMAIL_PATTERN",
    "TOKEN_MIN_LEN",
    "Email",
    "PriceRequest",
    "QuoteLine",
    "QuoteStatus",
    "RequestChannel",
    "RequestStatus",
    "Supplier",
    "SupplierMatch",
    "SupplierQuote",
    "SupplierSource",
    "new_token",
]
