"""Extraction contracts - every extracted value carries confidence + citation.

FROZEN.

Governing rule (non-negotiable):
    A field WITHOUT a citation is *ungrounded*. Ungrounded fields are
    representable, auditable and visible to the human reviewer, but they are
    EXCLUDED from downstream use. ``ExtractionResult.grounded()`` is the only
    sanctioned way to feed extracted data into pricing, reconciliation or
    export.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Generic, Iterator, Optional, TypeVar

from pydantic import Field, model_validator

from .base import CertusModel, Citation, Confidence, new_id, utc_now

T = TypeVar("T")

#: Below this confidence a grounded field still requires human confirmation.
REVIEW_CONFIDENCE_THRESHOLD: float = 0.75


class SourceFormat(str, Enum):
    """Input artifact formats Certus must ingest."""

    ONLV = "onlv"
    PDF = "pdf"
    EXCEL = "excel"
    CSV = "csv"
    EMAIL = "email"
    IMAGE = "image"
    OTHER = "other"


class GroundingStatus(str, Enum):
    """Why a field may or may not be used downstream."""

    GROUNDED = "grounded"
    """Citation present and confidence >= review threshold - usable."""

    NEEDS_REVIEW = "needs_review"
    """Citation present but low confidence - usable only after human sign-off."""

    UNGROUNDED = "ungrounded"
    """No citation - NEVER usable downstream."""


class ExtractedField(CertusModel, Generic[T]):
    """One extracted value plus its evidence.

    ``citation is None`` => ``GroundingStatus.UNGROUNDED`` => excluded from
    downstream use. This is enforced by ``require_grounded()`` and by
    ``ExtractionResult.grounded()``.
    """

    name: str = Field(..., min_length=1, description="Logical field name")
    value: Optional[T] = Field(None, description="Extracted value; None = not found")
    confidence: Confidence = Field(..., description="Extractor confidence in [0,1]")
    citation: Optional[Citation] = Field(
        None, description="Source anchor; absence makes the field ungrounded"
    )
    extractor: Optional[str] = Field(
        None, description="Component/model that produced the value"
    )
    reviewed_by: Optional[str] = Field(
        None, description="Human who confirmed a NEEDS_REVIEW field"
    )
    notes: Optional[str] = Field(None, max_length=2000)

    @property
    def status(self) -> GroundingStatus:
        if self.citation is None:
            return GroundingStatus.UNGROUNDED
        if self.reviewed_by:
            return GroundingStatus.GROUNDED
        if self.confidence < REVIEW_CONFIDENCE_THRESHOLD:
            return GroundingStatus.NEEDS_REVIEW
        return GroundingStatus.GROUNDED

    @property
    def is_grounded(self) -> bool:
        """True only when a citation exists. Low confidence is still grounded."""
        return self.citation is not None

    @property
    def is_usable(self) -> bool:
        """Safe to feed downstream without further human action."""
        return self.status is GroundingStatus.GROUNDED

    def require_grounded(self) -> T:
        """Return the value or raise. Use this at every domain boundary."""
        if self.citation is None:
            raise ValueError(
                f"field {self.name!r} is ungrounded (no citation) and must not be "
                f"used downstream"
            )
        if self.value is None:
            raise ValueError(f"field {self.name!r} has no value")
        return self.value


class ExtractionResult(CertusModel):
    """The full extraction output for one source artifact.

    Produced by T01 (.ONLV parse) and T05 (supplier reply ingest).
    """

    extraction_id: str = Field(default_factory=lambda: new_id("ext"))
    source_document_id: str = Field(..., min_length=1)
    source_format: SourceFormat
    extracted_at: datetime = Field(default_factory=utc_now)

    fields: list[ExtractedField[Any]] = Field(default_factory=list)
    extractor: Optional[str] = Field(None, description="Pipeline/model identifier")
    model: Optional[str] = Field(None, description="LLM identifier, if one was used")

    #: Free-form typed payload (e.g. a StructuredTender dump). It must only be
    #: built from grounded fields; the producing task asserts that.
    payload: Optional[dict[str, Any]] = None

    errors: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_field_names(self) -> "ExtractionResult":
        seen: set[str] = set()
        for field in self.fields:
            if field.name in seen:
                raise ValueError(f"duplicate extracted field name {field.name!r}")
            seen.add(field.name)
        return self

    # -- access ----------------------------------------------------------

    def __iter__(self) -> Iterator[ExtractedField[Any]]:  # type: ignore[override]
        return iter(self.fields)

    def get(self, name: str) -> Optional[ExtractedField[Any]]:
        for field in self.fields:
            if field.name == name:
                return field
        return None

    def grounded(self) -> list[ExtractedField[Any]]:
        """Fields that carry a citation - the ONLY ones allowed downstream."""
        return [f for f in self.fields if f.is_grounded]

    def ungrounded(self) -> list[ExtractedField[Any]]:
        """Fields with no citation. Surface these to the reviewer; never use them."""
        return [f for f in self.fields if not f.is_grounded]

    def needs_review(self) -> list[ExtractedField[Any]]:
        return [f for f in self.fields if f.status is GroundingStatus.NEEDS_REVIEW]

    def usable_values(self) -> dict[str, Any]:
        """``{name: value}`` for grounded, high-confidence, non-null fields."""
        return {f.name: f.value for f in self.fields if f.is_usable and f.value is not None}

    @property
    def mean_confidence(self) -> float:
        if not self.fields:
            return 0.0
        return sum(f.confidence for f in self.fields) / len(self.fields)

    @property
    def is_fully_grounded(self) -> bool:
        return bool(self.fields) and not self.ungrounded()


__all__ = [
    "REVIEW_CONFIDENCE_THRESHOLD",
    "Citation",
    "ExtractedField",
    "ExtractionResult",
    "GroundingStatus",
    "SourceFormat",
]
