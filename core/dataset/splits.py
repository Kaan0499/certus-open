"""Splits: assign artifacts to eval/holdout (never train yet).

Consent gate applies: splitting an artifact for eval use requires consent.
``train`` is reserved - there is no model-training loop yet, so nothing may
be assigned to it (future-proofing per brief).
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from core.dataset.consent import assert_usable
from core.dataset.errors import DatasetSplitError
from db.models import DatasetArtifact
from db.models.enums import Split


async def assign_split(
    session: AsyncSession,
    artifact: DatasetArtifact,
    *,
    split: Split,
) -> DatasetArtifact:
    """Assign an artifact to eval/holdout; refuse ``train``."""
    if split is Split.TRAIN:
        raise DatasetSplitError("train split is reserved: no model-training loop exists yet")
    assert_usable(artifact, purpose=f"assignment to split {split.value}")
    artifact.split = split
    await session.flush()
    return artifact


__all__ = ["assign_split"]
