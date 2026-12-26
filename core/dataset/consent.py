"""Consent tracking: status, scope, obtained_at, and the usage gate.

GDPR/DSGVO requirement: a file may only be used beyond the owner's own
pipeline run after the user explicitly grants consent. ``assert_usable`` is
the single gate every downstream consumer (labeling, splits, future eval
pipelines) must call before touching an artifact.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from core.dataset.errors import DatasetConsentError, DatasetValidationError
from db.models import DatasetArtifact
from db.models.enums import ConsentStatus
from spec.contracts.base import utc_now


def assert_usable(artifact: DatasetArtifact, *, purpose: str) -> None:
    """Consent gate: refuse when consent is not granted.

    Raises ``DatasetConsentError`` for ``pending`` (never granted) and
    ``revoked`` artifacts. This is the enforcement point the brief demands:
    a pending artifact cannot be fed into any eval pipeline, labeling, or
    split assignment.
    """
    if artifact.consent_status is not ConsentStatus.GRANTED:
        raise DatasetConsentError(
            f"artifact {artifact.id} consent_status="
            f"{artifact.consent_status.value}; consent must be granted before "
            f"{purpose} (DSGVO/consent gate)"
        )


async def grant_consent(
    session: AsyncSession,
    artifact: DatasetArtifact,
    *,
    scope: str,
    granted_by: uuid.UUID | None = None,
) -> DatasetArtifact:
    """Grant explicit consent with a recorded scope.

    ``scope`` is e.g. "use for product improvement", "use for model
    evaluation", "use for anonymized statistics".
    """
    if not scope or not scope.strip():
        raise DatasetValidationError("consent scope is required")
    artifact.consent_status = ConsentStatus.GRANTED
    artifact.consent_obtained_at = utc_now()
    artifact.consent_scope = scope.strip()
    await session.flush()
    return artifact


async def revoke_consent(
    session: AsyncSession,
    artifact: DatasetArtifact,
) -> DatasetArtifact:
    """Revoke consent: the artifact is immediately unusable downstream."""
    artifact.consent_status = ConsentStatus.REVOKED
    artifact.consent_obtained_at = None
    artifact.consent_scope = None
    await session.flush()
    return artifact


__all__ = ["assert_usable", "grant_consent", "revoke_consent"]
