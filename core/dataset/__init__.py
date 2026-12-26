"""Consent-tracked dataset ingestion harness (Phase 3).

Every real .ONLV / supplier reply that arrives (via customer conversations) is
registered the moment it is uploaded:

- the file is stored append-only on disk (versioned paths - old versions are
  never deleted),
- a ``dataset_artifacts`` row is created with ``consent_status=pending``,
- nothing may use the file beyond the owner's own pipeline run until a human
  explicitly grants consent (consent.py enforces this gate),
- ground truth can be attached (labeling.py) once consent is granted,
- artifacts can be assigned to eval/holdout splits (splits.py); ``train`` is
  reserved for a future real training loop,
- every mutation is appended to the audit_log (the queryable, append-only
  version-history ledger).

Modules mirror the brief: ``ingestion``, ``consent``, ``labeling``,
``versioning``, ``splits``.
"""

from __future__ import annotations

from core.dataset.errors import (
    DatasetConsentError,
    DatasetError,
    DatasetSplitError,
    DatasetValidationError,
    DatasetVersionError,
)

__all__ = [
    "DatasetConsentError",
    "DatasetError",
    "DatasetSplitError",
    "DatasetValidationError",
    "DatasetVersionError",
]
