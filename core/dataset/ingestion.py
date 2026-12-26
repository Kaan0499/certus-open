"""Dataset ingestion: upload -> validate -> store -> dataset_artifact.

The file is stored append-only on disk at a versioned path; every upload
(initial or re-upload of identical content) appends an audit_log entry, so
the version history is queryable and old file versions are never deleted.
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from core.dataset.errors import DatasetValidationError
from core.persistence.audit_store import append_audit_entry
from db.models import DatasetArtifact
from db.models.enums import ArtifactType, ConsentStatus
from db.repository import Repository
from spec.contracts.ledger import Event, LedgerEntry, Role

#: task_id prefix used for dataset audit entries (queryable version history).
DATASET_TASK_PREFIX = "dataset:"


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def storage_path(
    dataset_root: Path,
    org_id: uuid.UUID,
    file_sha: str,
    version: int,
    source_document_id: str,
) -> Path:
    """Append-only on-disk location: root/org/sha/sha/v{version}/name.

    ``version`` in the path guarantees an old file is never overwritten by a
    re-upload of the same content - old versions remain on disk forever.
    """
    return (
        dataset_root
        / str(org_id)
        / file_sha[:2]
        / file_sha
        / f"v{version}"
        / Path(source_document_id).name
    )


async def ingest_artifact(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    artifact_type: ArtifactType,
    content: bytes,
    source_document_id: str,
    dataset_root: Path,
    agent_id: str = "api",
    model: str = "certus-api",
) -> tuple[DatasetArtifact, bool]:
    """Register a real file as a consent-pending dataset artifact.

    Returns ``(artifact, created)`` where ``created`` is False when the exact
    same content (same sha) was already uploaded for this org - in that case
    the existing artifact's version is incremented (append-only history).
    """
    if not content:
        raise DatasetValidationError("empty upload")
    if not source_document_id or not Path(source_document_id).name:
        raise DatasetValidationError("source_document_id is required")

    file_sha = _sha256(content)

    repo = Repository(DatasetArtifact, session)
    existing = await repo.get_by(org_id, key="file_sha", value=file_sha)

    if existing is not None:
        # Identical re-upload: bump the version, never delete the old file.
        version = existing.version + 1
        path = storage_path(dataset_root, org_id, file_sha, version, source_document_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        existing.version = version
        existing.file_path = str(path)
        artifact = existing
        created = False
    else:
        version = 1
        path = storage_path(dataset_root, org_id, file_sha, version, source_document_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        artifact = DatasetArtifact(
            org_id=org_id,
            artifact_type=artifact_type,
            file_sha=file_sha,
            file_path=str(path),
            consent_status=ConsentStatus.PENDING,
            version=1,
        )
        session.add(artifact)
        created = True

    await session.flush()

    # Append-only audit entry: the queryable version history ledger.
    await append_audit_entry(
        session,
        org_id=org_id,
        entry=LedgerEntry(
            task_id=f"{DATASET_TASK_PREFIX}{artifact.id}",
            agent_id=agent_id,
            model=model,
            role=Role.WORKER,
            event=Event.PROGRESS,
            summary=(
                f"dataset artifact {artifact_type.value} uploaded v{version} "
                f"(sha {file_sha[:12]}…, consent pending)"
            ),
            decisions=[f"version {version}", f"sha {file_sha[:12]}"],
            artifacts=[str(artifact.id), path.as_posix()],
        ),
    )
    return artifact, created


async def get_artifact(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    artifact_id: uuid.UUID,
) -> DatasetArtifact | None:
    """Fetch one org-scoped artifact (None when it belongs to another org)."""
    return await Repository(DatasetArtifact, session).get(artifact_id, org_id=org_id)


__all__ = [
    "DATASET_TASK_PREFIX",
    "get_artifact",
    "ingest_artifact",
    "storage_path",
]
