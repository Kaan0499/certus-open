"""Shared primitives for every Certus contract.

FROZEN. Do not edit outside an architect task.

This module deliberately contains *no* feature logic - only type coercion and
invariant enforcement that must hold identically in every domain module.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal, DecimalException, InvalidOperation
from typing import Annotated, Any, Optional

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
)

# --------------------------------------------------------------------------
# Base model
# --------------------------------------------------------------------------


class CertusModel(BaseModel):
    """Base for all Certus contracts.

    - ``extra="forbid"``: an unknown key is a contract breach, not a warning.
      This is what makes the contract layer actually frozen.
    - ``validate_assignment``: invariants survive mutation, not just construction.
    - ``str_strip_whitespace``: OENORM source documents are full of padding.
    """

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
        use_enum_values=False,
        populate_by_name=True,
        ser_json_timedelta="iso8601",
        # Certus legitimately owns fields named `model` and `model_tier`.
        protected_namespaces=(),
    )


def utc_now() -> datetime:
    """Timezone-aware UTC timestamp. All ledger/audit times use this."""
    return datetime.now(timezone.utc)


def new_id(prefix: str = "") -> str:
    """Opaque identifier. Prefixed for human readability in the audit log."""
    raw = uuid.uuid4().hex
    return f"{prefix}_{raw}" if prefix else raw


# --------------------------------------------------------------------------
# Numeric primitives
# --------------------------------------------------------------------------

_THOUSANDS_RE = re.compile(r"[\s'\u00a0]")


def _coerce_decimal(value: Any) -> Any:
    """Coerce AT/DE numeric notation to Decimal without float error.

    Accepts ``1.234,567`` (Austrian), ``1,234.567`` (Anglo), ``1234.567``.
    The right-most separator is treated as the decimal separator.
    """
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise ValueError("bool is not a valid numeric value")
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        # str() first: Decimal(0.1) would carry binary float noise.
        return Decimal(str(value))
    if isinstance(value, str):
        s = _THOUSANDS_RE.sub("", value)
        if not s:
            raise ValueError("empty numeric string")
        last_comma = s.rfind(",")
        last_dot = s.rfind(".")
        if last_comma >= 0 and last_dot >= 0:
            if last_comma > last_dot:  # 1.234,567
                s = s.replace(".", "").replace(",", ".")
            else:  # 1,234.567
                s = s.replace(",", "")
        elif last_comma >= 0:
            # A single comma is a decimal separator in AT/DE notation.
            s = s.replace(",", ".")
        try:
            return Decimal(s)
        except (InvalidOperation, DecimalException) as exc:
            raise ValueError(f"not a decimal number: {value!r}") from exc
    return value


def _decimal_places(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):  # NaN / Infinity sentinels
        raise ValueError("non-finite decimal is not allowed")
    return max(0, -exponent)


def _make_scale_validator(places: int, label: str):
    def _validate(value: Any) -> Any:
        value = _coerce_decimal(value)
        if not isinstance(value, Decimal):
            return value
        if not value.is_finite():
            raise ValueError(f"{label} must be a finite number")
        actual = _decimal_places(value)
        if actual > places:
            raise ValueError(
                f"{label} must have at most {places} decimal places "
                f"(OENORM A 2063); got {actual} in {value}"
            )
        # Normalise to EXACTLY `places` decimals so round-trip export is stable.
        return value.quantize(Decimal(1).scaleb(-places))

    return _validate


#: OENORM A 2063 quantity (Menge): exactly 3 decimal places.
#: Inputs with more precision are REJECTED (silent rounding would corrupt a bid).
Quantity = Annotated[
    Decimal,
    BeforeValidator(_make_scale_validator(3, "quantity")),
    Field(description="OENORM A 2063 Menge - exactly 3 decimal places"),
]

#: Monetary amount in the tender currency: exactly 2 decimal places.
Money = Annotated[
    Decimal,
    BeforeValidator(_make_scale_validator(2, "money")),
    Field(description="Monetary amount - exactly 2 decimal places"),
]

#: Unit price (Einheitspreis). OENORM permits 2 decimals on the EP.
UnitPrice = Money

#: Percentage value, e.g. a Zuschlagsposition surcharge: 2 decimal places.
Percent = Annotated[
    Decimal,
    BeforeValidator(_make_scale_validator(2, "percent")),
    Field(description="Percentage value, 2 decimal places"),
]

#: Model/extraction confidence. Hard bounded 0..1.
Confidence = Annotated[
    float,
    Field(ge=0.0, le=1.0, description="Confidence in [0,1]"),
]

#: ISO 4217 code. Certus is EUR-only in v0 but the field is explicit.
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$", default="EUR")]

#: OENORM A 2063 Einheit (unit of measure) - max 4 characters, e.g. m2, m3, PA, STK.
UnitOfMeasure = Annotated[str, Field(min_length=1, max_length=4)]

#: OENORM A 2063 Kurztext - HARD limit of 60 characters.
KURZTEXT_MAX_LEN = 60
Kurztext = Annotated[
    str,
    Field(
        min_length=1,
        max_length=KURZTEXT_MAX_LEN,
        description=f"OENORM A 2063 Kurztext - max {KURZTEXT_MAX_LEN} characters",
    ),
]

#: A two-character OENORM group/position code.
#:
#: ORCHESTRATOR-APPROVED WIDENING (correction-wave Task A): the official XSD
#: editions in datasets/onlv_samples/public define hgnr/ognr/lgnr/ulgnr/gtnr
#: as length-2 ``keystring`` with pattern ``[A-Z0-9]*`` (ontypdef.xsd), and
#: every real A2063 sample carries alphanumeric ULG codes ("TA", "B1",
#: "K1"...). The frozen numeric-only pattern rejected those real files. The
#: widening accepts strictly more (breaks nothing) and matches the XSD
#: exactly. Real codes still never get coerced: anything the XSD itself
#: would reject keeps escalating in the parser.
OenormCode = Annotated[str, Field(pattern=r"^[A-Z0-9]{2}$")]

#: Optional single-letter position index (Positionsindex), e.g. "A".
OenormIndex = Annotated[str, Field(pattern=r"^[A-Z]$")]


# --------------------------------------------------------------------------
# Grounding primitive
# --------------------------------------------------------------------------


class Citation(CertusModel):
    """Where a value came from. No citation => the value is ungrounded.

    Used by ``extraction.ExtractedField`` and by every priced/derived value
    that must be defensible in front of a human reviewer or an auditor.
    """

    source_document_id: str = Field(
        ..., min_length=1, description="ID of the uploaded source artifact"
    )
    page: Optional[int] = Field(
        None, ge=1, description="1-based page number (PDF/scan sources)"
    )
    clause: Optional[str] = Field(
        None,
        description="Structural anchor: OENORM clause, XML XPath, sheet!cell, LG/ULG code",
    )
    snippet: Optional[str] = Field(
        None, max_length=2000, description="Verbatim source text supporting the value"
    )
    bbox: Optional[tuple[float, float, float, float]] = Field(
        None, description="(x0, y0, x1, y1) on `page`, for reviewer highlighting"
    )

    @field_validator("clause", "snippet")
    @classmethod
    def _no_blank_strings(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            return None
        return v

    def locator(self) -> str:
        """Short human-readable pointer for the audit log."""
        parts = [self.source_document_id]
        if self.page is not None:
            parts.append(f"p.{self.page}")
        if self.clause:
            parts.append(self.clause)
        return ":".join(parts)


__all__ = [
    "CertusModel",
    "Citation",
    "Confidence",
    "CurrencyCode",
    "KURZTEXT_MAX_LEN",
    "Kurztext",
    "Money",
    "OenormCode",
    "OenormIndex",
    "Percent",
    "Quantity",
    "UnitOfMeasure",
    "UnitPrice",
    "new_id",
    "utc_now",
]
