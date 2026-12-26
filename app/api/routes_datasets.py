"""Org-scoped dataset ingestion API (Phase 3, additive).

Consent-tracked real-file intake. Every route enforces the tenant boundary
(401 unauthenticated / 403 cross-org) and every mutation is appended to the
audit_log (version history is the append-only ledger).

Endpoints:

    POST /api/v1/orgs/{org_id}/datasets/upload     multipart file -> artifact (consent pending)
    GET  /api/v1/orgs/{org_id}/datasets            list artifacts
    POST /api/v1/orgs/{org_id}/datasets/{id}/consent  grant/revoke consent (scope required on grant)
    POST /api/v1/orgs/{org_id}/datasets/{id}/label    attach ground truth (requires consent)
    GET  /api/v1/orgs/{org_id}/datasets/{id}/versions  append-only version history
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.auth_store import AuthStore
from core.dataset.consent import grant_consent, revoke_consent
from core.dataset.errors import (
    DatasetConsentError,
    DatasetError,
    DatasetSplitError,
    DatasetValidationError,
)
from core.dataset.ingestion import get_artifact, ingest_artifact
from core.dataset.labeling import attach_label
from core.dataset.splits import assign_split
from core.dataset.versioning import list_versions
from db.models import DatasetArtifact
from db.models.enums import ArtifactType, Split


class DatasetOut(BaseModel):
    id: str
    artifact_type: str
    file_sha: str
    consent_status: str
    consent_scope: str | None = None
    version: int
    split: str | None = None
    labeled: bool
    created_at: str


class UploadResponse(BaseModel):
    artifact: DatasetOut
    created: bool
    message: str


class ConsentBody(BaseModel):
    status: Literal["granted", "revoked"]
    scope: str | None = Field(None, max_length=1000)


class LabelBody(BaseModel):
    label_json: dict[str, Any] = Field(..., description="expected_output ground truth")


def _to_out(row: DatasetArtifact) -> DatasetOut:
    return DatasetOut(
        id=str(row.id),
        artifact_type=row.artifact_type.value,
        file_sha=row.file_sha,
        consent_status=row.consent_status.value,
        consent_scope=row.consent_scope,
        version=row.version,
        split=row.split.value if row.split else None,
        labeled=row.label_json is not None,
        created_at=row.created_at.isoformat(),
    )


def _map_errors(exc: Exception) -> HTTPException:
    """Map dataset errors to clear HTTP statuses."""
    if isinstance(exc, DatasetConsentError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, DatasetSplitError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, DatasetValidationError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, DatasetError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


def create_datasets_router(
    store: AuthStore,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    dataset_root: Path | None = None,
) -> APIRouter:
    router = APIRouter()

    def _db() -> AsyncSession:
        if session_factory is None:
            raise HTTPException(
                status_code=503,
                detail="persistence layer is not configured (session_factory)",
            )
        return session_factory()

    def _require_org(request: Request, org_id: uuid.UUID | str) -> None:
        token = request.cookies.get("certus_session")
        if not token or store.user_for_token(token) is None:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")
        user_org = store.org_id_for_token(token)
        if not user_org or str(user_org) != str(org_id):
            raise HTTPException(
                status_code=403,
                detail=f"Zugriff auf Organisation {org_id} verweigert.",
            )

    @router.post(
        "/api/v1/orgs/{org_id}/datasets/upload",
        response_model=UploadResponse,
        status_code=201,
    )
    async def upload_dataset(
        request: Request,
        org_id: uuid.UUID,
        file: UploadFile = File(...),
        artifact_type: str = Form(...),
        source_document_id: str = Form(...),
    ) -> UploadResponse:
        """Register a real file as a consent-pending dataset artifact."""
        _require_org(request, org_id)
        session = _db()
        try:
            try:
                a_type = ArtifactType(artifact_type)
            except ValueError as exc:
                raise HTTPException(
                    status_code=422, detail=f"unknown artifact_type: {artifact_type}"
                ) from exc
            if a_type is ArtifactType.EXPECTED_OUTPUT:
                raise HTTPException(
                    status_code=422,
                    detail="expected_output is a label, not an upload artifact type",
                )
            content = await file.read()
            try:
                artifact, created = await ingest_artifact(
                    session,
                    org_id=org_id,
                    artifact_type=a_type,
                    content=content,
                    source_document_id=source_document_id,
                    dataset_root=dataset_root or Path("data/datasets"),
                )
                await session.commit()
            except DatasetError as exc:
                raise _map_errors(exc) from exc
            return UploadResponse(
                artifact=_to_out(artifact),
                created=created,
                message=(
                    "artifact registered, consent pending - grant consent before "
                    "labeling or eval use"
                ),
            )
        finally:
            await session.close()

    @router.get("/api/v1/orgs/{org_id}/datasets", response_model=list[DatasetOut])
    async def list_datasets(
        request: Request,
        org_id: uuid.UUID,
        limit: int = 200,
    ) -> list[DatasetOut]:
        _require_org(request, org_id)
        session = _db()
        try:
            stmt = (
                select(DatasetArtifact)
                .where(DatasetArtifact.org_id == org_id)
                .order_by(DatasetArtifact.created_at.desc())
                .limit(min(limit, 500))
            )
            result = await session.execute(stmt)
            return [_to_out(row) for row in result.scalars().all()]
        finally:
            await session.close()

    @router.post(
        "/api/v1/orgs/{org_id}/datasets/{artifact_id}/consent",
        response_model=DatasetOut,
    )
    async def set_consent(
        request: Request,
        org_id: uuid.UUID,
        artifact_id: uuid.UUID,
        body: ConsentBody,
    ) -> DatasetOut:
        """Grant (with scope) or revoke consent for one artifact."""
        _require_org(request, org_id)
        session = _db()
        try:
            artifact = await get_artifact(session, org_id=org_id, artifact_id=artifact_id)
            if artifact is None:
                raise HTTPException(status_code=404, detail="artifact not found")
            try:
                if body.status == "granted":
                    await grant_consent(
                        session,
                        artifact,
                        scope=body.scope or "",
                    )
                else:
                    await revoke_consent(session, artifact)
                await session.commit()
            except DatasetError as exc:
                raise _map_errors(exc) from exc
            return _to_out(artifact)
        finally:
            await session.close()

    @router.post(
        "/api/v1/orgs/{org_id}/datasets/{artifact_id}/label",
        response_model=DatasetOut,
    )
    async def label_artifact(
        request: Request,
        org_id: uuid.UUID,
        artifact_id: uuid.UUID,
        body: LabelBody,
    ) -> DatasetOut:
        """Attach ground truth; refused until consent is granted (the gate)."""
        _require_org(request, org_id)
        session = _db()
        try:
            artifact = await get_artifact(session, org_id=org_id, artifact_id=artifact_id)
            if artifact is None:
                raise HTTPException(status_code=404, detail="artifact not found")
            try:
                await attach_label(
                    session,
                    artifact,
                    label_json=body.label_json,
                )
                await session.commit()
            except DatasetError as exc:
                raise _map_errors(exc) from exc
            return _to_out(artifact)
        finally:
            await session.close()

    @router.get(
        "/api/v1/orgs/{org_id}/datasets/{artifact_id}/versions",
        response_model=list[dict[str, Any]],
    )
    async def versions(
        request: Request,
        org_id: uuid.UUID,
        artifact_id: uuid.UUID,
    ) -> list[dict[str, Any]]:
        """Append-only version history (the audit_log rows for this artifact)."""
        _require_org(request, org_id)
        session = _db()
        try:
            artifact = await get_artifact(session, org_id=org_id, artifact_id=artifact_id)
            if artifact is None:
                raise HTTPException(status_code=404, detail="artifact not found")
            rows = await list_versions(session, org_id=org_id, artifact_id=artifact_id)
            return [
                {
                    "event": row.event.value,
                    "summary": row.summary,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]
        finally:
            await session.close()

    # Split assignment is exposed via the core module; add a thin route so
    # the consent gate is reachable through the API too.
    @router.post(
        "/api/v1/orgs/{org_id}/datasets/{artifact_id}/split",
        response_model=DatasetOut,
    )
    async def set_split(
        request: Request,
        org_id: uuid.UUID,
        artifact_id: uuid.UUID,
        split: str = Form(...),
    ) -> DatasetOut:
        """Assign eval/holdout (train is refused - no training loop yet)."""
        _require_org(request, org_id)
        session = _db()
        try:
            artifact = await get_artifact(session, org_id=org_id, artifact_id=artifact_id)
            if artifact is None:
                raise HTTPException(status_code=404, detail="artifact not found")
            try:
                split_enum = Split(split)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=f"unknown split: {split}") from exc
            try:
                await assign_split(session, artifact, split=split_enum)
                await session.commit()
            except DatasetError as exc:
                raise _map_errors(exc) from exc
            return _to_out(artifact)
        finally:
            await session.close()

    return router


__all__ = ["create_datasets_router"]
