"""T05: supplier PDF/Excel -> ExtractionResult -> SupplierQuote.

Public API::

    from domains.construction.response_ingest import ingest_reply
    from domains.construction.response_ingest.errors import (
        T05Error, SourceParseError, UnknownTokenError, ModelOutputError,
    )

``ingest_reply`` takes the anchor-tagged Docling text export plus the LV
positions and the resolved ``PriceRequest``; the LLM is injected via
``model_call`` so tests run deterministic, recorded proposals with no ML
runtime. Design: ``DESIGN.md`` (Atlas), model output schema: ``schema.py``.
"""

from .errors import (
    ModelOutputError,
    SourceParseError,
    T05Error,
    UnknownTokenError,
    VerificationError,
)
from .extractor import DoclingSource, ingest_reply, parse_docling_export, resolve_lv_position
from .schema import (
    GroundedExtractorOutput,
    LineDraft,
    QuoteHeaderDraft,
    UnmappedDraft,
)

__all__ = [
    "DoclingSource",
    "GroundedExtractorOutput",
    "LineDraft",
    "ModelOutputError",
    "QuoteHeaderDraft",
    "SourceParseError",
    "T05Error",
    "UnknownTokenError",
    "UnmappedDraft",
    "VerificationError",
    "ingest_reply",
    "parse_docling_export",
    "resolve_lv_position",
]
