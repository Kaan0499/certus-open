"""Org-scoped persistence API (database-layer workstream).

Additive to the existing surface. Every route enforces the tenant boundary:

- the session user (cookie) must exist and belong to the path ``org_id``;
  cross-org access is a 403;
- all DB access goes through the repository/stores with ``org_id``.

Endpoints:

    POST /api/v1/orgs                       create an organization (id, slug)
    POST /api/v1/orgs/{org_id}/tenders      upload .ONLV -> tender + pipeline row
    GET  /api/v1/orgs/{org_id}/pipelines    list pipeline runs (summary)
    GET  /api/v1/orgs/{org_id}/pipelines/{id}  full pipeline state
    GET  /api/v1/orgs/{org_id}/audit-log    queryable persisted ledger

A ``session_factory`` is required; when ``None`` the router is mounted but
every route answers 503 (persistence not configured).
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.auth_store import AuthStore
from core.orchestration import Pipeline
from core.persistence import (
    audit_store,
    pipeline_store,
    tender_store,
)
from core.persistence.wiring import persist_pipeline_snapshot
from db.models import PipelineRun
from db.repository import Repository
from spec.contracts.ledger import Event, LedgerEntry, Role

from .deps import auth_guard

# --------------------------------------------------------------------------
# Wire schemas
# --------------------------------------------------------------------------


class OrgCreate(BaseModel):
    model_config = {"extra": "forbid"}

    name: str = Field(..., min_length=1, max_length=200)
    slug: str = Field(..., min_length=1, max_length=100, pattern=r"^[a-z0-9-]+$")


class OrgResponse(BaseModel):
    id: str
    name: str
    slug: str


class TenderUploadResponse(BaseModel):
    tender_id: str
    pipeline_id: str
    stage: str
    title: str
    position_count: int


class PipelineSummary(BaseModel):
    id: str
    tender_id: str
    stage: str
    created_at: str
    updated_at: str


class AuditEntryOut(BaseModel):
    id: str
    task_id: str
    agent_id: str
    event: str
    role: str
    summary: str
    created_at: str


# --------------------------------------------------------------------------
# Router
# --------------------------------------------------------------------------


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def create_persistence_router(
    store: AuthStore,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> APIRouter:
    router = APIRouter()

    def _db() -> AsyncSession:
        if session_factory is None:
            raise HTTPException(
                status_code=503,
                detail="persistence layer is not configured (session_factory)",
            )
        return session_factory()

    def _session_user(request: Request) -> dict:
        token = request.cookies.get("certus_session")
        user = store.user_for_token(token) if token else None
        if user is None:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")
        return user

    def _require_org(request: Request, org_id: str) -> None:
        """401 unauthenticated, 403 when the user's org != path org_id.

        The tenant is read via ``AuthStore.org_id_for_token`` because the
        public user wire shape deliberately omits org_id (test_api_auth pins
        ``set(user) == {id, name, email}``).
        """
        token = request.cookies.get("certus_session")
        if not token or store.user_for_token(token) is None:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")
        user_org = store.org_id_for_token(token)
        if not user_org or str(user_org) != str(org_id):
            raise HTTPException(
                status_code=403,
                detail=f"Zugriff auf Organisation {org_id} verweigert.",
            )

    @router.post("/api/v1/orgs", response_model=OrgResponse, status_code=201)
    async def create_org(
        body: OrgCreate,
        _user: Any | None = Depends(auth_guard),
    ) -> OrgResponse:
        """Create an organization row (id, slug).

        F23 (security-testing 2026-09-20): requires an authenticated caller
        under JWT auth (401 anonymous; dev mode stays anonymous as before).
        Tenant creation is a platform-level operation - callers may not bind
        the new org to their own membership here.
        """
        session = _db()
        try:
            from db.models import Organization

            org_repo = Repository(Organization, session)
            existing = await org_repo.get_by(None, key="slug", value=body.slug)
            if existing is not None:
                raise HTTPException(status_code=409, detail="slug already exists")
            org = await org_repo.create(Organization(name=body.name, slug=body.slug))
            await session.commit()
            return OrgResponse(id=str(org.id), name=org.name, slug=org.slug)
        finally:
            await session.close()

    @router.post(
        "/api/v1/orgs/{org_id}/tenders",
        response_model=TenderUploadResponse,
        status_code=201,
    )
    async def upload_tender(
        request: Request,
        org_id: str,
        file: UploadFile | None = File(default=None),
    ) -> TenderUploadResponse:
        """T01 upload for an org: parse .ONLV, create tender + pipeline rows."""
        _require_org(request, org_id)
        session = _db()
        try:
            content: bytes
            source_document_id: str | None = None
            if file is not None:
                content = await file.read()
                source_document_id = file.filename
                if not content:
                    raise HTTPException(status_code=400, detail="empty upload")
            else:
                body = await request.json()
                xml = body.get("xml", "")
                source_document_id = body.get("source_document_id")
                if not xml:
                    raise HTTPException(status_code=400, detail="missing xml")
                content = xml.encode("utf-8")

            pipeline = Pipeline(
                pipeline_id=f"pipe_{uuid.uuid4().hex[:12]}",
                ledger_path=Path("tasks") / "ledger.jsonl",
            )
            try:
                pipeline.ingest(
                    content.decode("utf-8"),
                    source_document_id=source_document_id,
                )
            except Exception as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

            tender_row = await tender_store.create_tender(
                session,
                org_id=uuid.UUID(org_id),
                tender=pipeline.tender,
                source_file_sha=_sha256(content),
            )
            pipeline_run = await persist_pipeline_snapshot(
                session,
                org_id=uuid.UUID(org_id),
                tender_id=tender_row.id,
                pipeline=pipeline,
            )
            await audit_store.append_audit_entry(
                session,
                org_id=uuid.UUID(org_id),
                entry=LedgerEntry(
                    task_id="T01",
                    agent_id="api",
                    model="certus-api",
                    role=Role.WORKER,
                    event=Event.PROGRESS,
                    summary=(
                        f"tender '{pipeline.tender.title}' ingested "
                        f"-> {pipeline.stage.value} (persisted)"
                    ),
                    decisions=["tender + pipeline persisted for org"],
                    artifacts=[
                        f"tender {tender_row.id}",
                        f"pipeline {pipeline_run.id}",
                    ],
                ),
            )
            await session.commit()
            return TenderUploadResponse(
                tender_id=str(tender_row.id),
                pipeline_id=str(pipeline_run.id),
                stage=pipeline.stage.value,
                title=pipeline.tender.title,
                position_count=len(pipeline.tender.positions),
            )
        finally:
            await session.close()

    @router.get("/api/v1/orgs/{org_id}/pipelines", response_model=list[PipelineSummary])
    async def list_pipelines(request: Request, org_id: str) -> list[PipelineSummary]:
        _require_org(request, org_id)
        session = _db()
        try:
            rows = await pipeline_store.list_pipelines(session, org_id=uuid.UUID(org_id))
            return [
                PipelineSummary(
                    id=str(r.id),
                    tender_id=str(r.tender_id),
                    stage=r.stage.value,
                    created_at=r.created_at.isoformat(),
                    updated_at=r.updated_at.isoformat(),
                )
                for r in rows
            ]
        finally:
            await session.close()

    @router.get(
        "/api/v1/orgs/{org_id}/pipelines/{pipeline_id}",
        response_model=dict[str, Any],
    )
    async def get_pipeline(request: Request, org_id: str, pipeline_id: str) -> dict[str, Any]:
        """Full persisted pipeline state (stage + state_data JSON)."""
        _require_org(request, org_id)
        session = _db()
        try:
            row = await Repository(PipelineRun, session).get(
                uuid.UUID(pipeline_id), org_id=uuid.UUID(org_id)
            )
            if row is None:
                raise HTTPException(status_code=404, detail="pipeline not found")
            return {
                "id": str(row.id),
                "tender_id": str(row.tender_id),
                "stage": row.stage.value,
                "state_data": row.state_data,
                "created_at": row.created_at.isoformat(),
                "updated_at": row.updated_at.isoformat(),
            }
        finally:
            await session.close()

    @router.get("/api/v1/orgs/{org_id}/audit-log", response_model=list[AuditEntryOut])
    async def audit_log(
        request: Request,
        org_id: str,
        limit: int = 200,
        event: Event | None = None,
    ) -> list[AuditEntryOut]:
        """Queryable persisted ledger for this org."""
        _require_org(request, org_id)
        session = _db()
        try:
            rows = await audit_store.list_audit_entries(
                session,
                org_id=uuid.UUID(org_id),
                limit=min(limit, 500),
                event=event.value if event is not None else None,
            )
            return [
                AuditEntryOut(
                    id=str(r.id),
                    task_id=r.task_id,
                    agent_id=r.agent_id,
                    event=r.event.value,
                    role=r.role.value,
                    summary=r.summary,
                    created_at=r.created_at.isoformat(),
                )
                for r in rows
            ]
        finally:
            await session.close()

    return router
