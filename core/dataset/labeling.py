"""Labeling: attach expected_output / ground truth to an artifact.

Consent gate: labeling is only allowed after consent is granted. This is the
enforcement the brief demands - a pending artifact cannot be prepared for any
eval use.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from core.dataset.consent import assert_usable
from db.models import DatasetArtifact


async def attach_label(
    session: AsyncSession,
    artifact: DatasetArtifact,
    *,
    label_json: dict[str, Any],
    labeled_by: uuid.UUID | None = None,
) -> DatasetArtifact:
    """Attach ground-truth JSON (expected_output) to a consented artifact."""
    assert_usable(artifact, purpose="labeling (ground-truth attachment)")
    artifact.label_json = label_json
    artifact.labeled_by = str(labeled_by) if labeled_by is not None else None
    await session.flush()
    return artifact


__all__ = ["attach_label"]
