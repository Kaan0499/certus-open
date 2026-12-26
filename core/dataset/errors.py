"""Dataset harness errors (Phase 3): typed, one per failure mode.

Mirrors the orchestrator's ``core/orchestration/errors.py`` convention:
every gate that can refuse an action has a dedicated exception the API layer
maps to a clear HTTP status.
"""

from __future__ import annotations


class DatasetError(Exception):
    """Base class for all dataset-harness errors."""


class DatasetValidationError(DatasetError):
    """Upload failed validation (empty file, bad artifact_type, etc.)."""


class DatasetConsentError(DatasetError):
    """Consent gate refused: artifact is not usable for the requested purpose.

    ``consent_status`` must be ``granted`` before an artifact may be used
    beyond the owner's own pipeline run (labeling, eval splits, training).
    """


class DatasetSplitError(DatasetError):
    """Split assignment refused.

    Only ``eval`` / ``holdout`` are assignable today; ``train`` is reserved
    for when a real model-training loop exists (future-proofing, per brief).
    """


class DatasetVersionError(DatasetError):
    """Versioning refused (e.g. re-upload of content that already exists)."""


__all__ = [
    "DatasetConsentError",
    "DatasetError",
    "DatasetSplitError",
    "DatasetValidationError",
    "DatasetVersionError",
]
