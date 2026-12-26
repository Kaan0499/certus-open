"""T05: typed errors for the GroundedExtractor.

Nothing is silently coerced. Every failure mode the extractor can hit raises
one of these, per AGENTS.md §4 (fail loudly) and DESIGN.md §5.5.
"""

from __future__ import annotations


class T05Error(Exception):
    """Base class for all reply-ingest failures."""


class SourceParseError(T05Error):
    """The Docling text export could not be parsed or is inconsistent."""


class UnknownTokenError(T05Error):
    """The model output's token matches no known PriceRequest - never guessed."""


class ModelOutputError(T05Error):
    """The model returned invalid JSON or a schema-invalid proposal."""


class VerificationError(T05Error):
    """A deterministic verification step failed irrecoverably."""


__all__ = [
    "ModelOutputError",
    "SourceParseError",
    "T05Error",
    "UnknownTokenError",
    "VerificationError",
]
