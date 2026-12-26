"""Jobs API surface (mounted in ``app.api.main`` via ``build_jobs_router``).

- ``POST /api/v1/tenders/{tender_id}/replies`` — enqueue a supplier reply
  for asynchronous ingestion. Accepts either a pre-extracted Docling
  ``text_export`` (the normal path) or a ``raw_path`` (worker-side docling
  conversion). Returns ``202 Accepted`` with ``job_id``.
- ``GET /api/v1/jobs/{job_id}`` — job status + progress + result summary.

Both endpoints are tenant-scoped when mounted through ``create_app``: the
acting tenant comes from the authenticated session (``app.api.deps.get_tenant_id``,
the exact dependency every other router uses) and the tender must belong to
that tenant — a foreign/unknown tender is a hard 404, like every sibling
tender route. The dependency parameters below default to no-ops ONLY for
isolated unit tests that mount the bare router without the app's auth stack;
the production wiring in ``app.api.main`` always passes them.

The router only needs the store + queue: model_call, request_resolver and
the QuoteSink are worker-side dependencies injected via ``build_worker``,
not the router (kept out of this signature to avoid a dead interface).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .queue import JobQueue
from .store import Job, JobStore


class EnqueueReplyRequest(BaseModel):
    """Body of a supplier-reply enqueue.

    One of ``text_export`` (pre-extracted Docling text, the normal path) or
    ``raw_path`` (worker-side docling conversion) must be set.
    """

    text_export: str | None = None
    raw_path: str | None = None
    request_id: str | None = None
    token: str | None = None
    source_document_id: str | None = None
    source_format: str | None = None
    lv_positions: list | None = None


class EnqueueReplyResponse(BaseModel):
    job_id: str
    status: str = "queued"
    detail: str = "reply enqueued for asynchronous ingestion"


class JobStatusResponse(BaseModel):
    job_id: str
    kind: str
    state: str
    progress: float = Field(ge=0.0, le=1.0)
    error: str | None = None
    result: dict | None = None
    created_at: str
    updated_at: str


def _no_dep() -> None:
    """Isolated-test default: no auth stack mounted (see build_jobs_router)."""
    return None


def _no_guard(tender_id: str, org_id: str) -> None:
    """Isolated-test default: no tenant boundary to enforce."""
    return None


def build_jobs_router(
    *,
    store: JobStore,
    queue: JobQueue,
    auth_dep: Callable[..., Any] | None = None,
    tenant_dep: Callable[..., Any] | None = None,
    tender_guard: Callable[[str, str], Any] | None = None,
) -> APIRouter:
    """Build the jobs APIRouter bound to concrete store/queue.

    Args:
        store: JobStore implementation (InMemory/JsonFile now, DB in WS-P3).
        queue: JobQueue (Redis or in-process).
        auth_dep: FastAPI dependency demanding identity on both endpoints
            (``app.api.deps.auth_guard``): an anonymous caller is a 401 once
            JWT auth is enabled. ``create_app`` always passes it; the no-op
            default exists for isolated unit tests only.
        tenant_dep: FastAPI dependency resolving the acting tenant
            (``app.api.deps.get_tenant_id`` — session/membership first, dev
            header fallback). No-op default for unit tests only.
        tender_guard: ``callable(tender_id, org_id)`` verifying the tender
            belongs to the acting tenant (raises 404 otherwise). ``create_app``
            passes ``_get_pipeline`` — the same guard as every sibling tender
            route, so existence is never leaked across orgs.
    """
    auth = auth_dep if auth_dep is not None else _no_dep
    tenant = tenant_dep if tenant_dep is not None else _no_dep
    guard = tender_guard if tender_guard is not None else _no_guard
    router = APIRouter(tags=["jobs"])

    @router.post(
        "/api/v1/tenders/{tender_id}/replies",
        response_model=EnqueueReplyResponse,
        status_code=202,
    )
    def enqueue_reply(
        tender_id: str,
        body: EnqueueReplyRequest,
        _user: Any | None = Depends(auth),
        org_id: Any | None = Depends(tenant),
    ) -> EnqueueReplyResponse:
        """Enqueue one supplier reply for asynchronous ingestion (202).

        The reply is only queued here: processing happens in the worker
        (``python -m app.jobs.worker``), which must run for the job to move
        past ``queued``. Clients poll ``GET /api/v1/jobs/{job_id}``. Requires
        the tender to belong to the caller's tenant (404 otherwise).
        """
        guard(tender_id, str(org_id))
        if not body.text_export and not body.raw_path:
            raise HTTPException(
                status_code=422,
                detail="enqueue requires text_export (pre-extracted) or raw_path",
            )
        job = Job(
            kind="docling_ingest",
            payload={
                "tender_id": tender_id,
                "org_id": str(org_id) if org_id is not None else None,
                "text_export": body.text_export,
                "raw_path": body.raw_path,
                "request_id": body.request_id,
                "token": body.token,
                "source_document_id": body.source_document_id,
                "source_format": body.source_format,
                "lv_positions": body.lv_positions,
            },
        )
        store.create_job(job)
        queue.enqueue(job.job_id)
        return EnqueueReplyResponse(job_id=job.job_id)

    @router.get("/api/v1/jobs/{job_id}", response_model=JobStatusResponse)
    def job_status(
        job_id: str,
        _user: Any | None = Depends(auth),
        org_id: Any | None = Depends(tenant),
    ) -> JobStatusResponse:
        """Return job status + progress (polling contract for the UI).

        Tenant-scoped: a job enqueued by another org is a hard 404 —
        existence is never leaked across tenants.
        """
        job = store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"unknown job {job_id!r}")
        if org_id is not None:
            job_org = job.payload.get("org_id")
            if job_org is not None:
                if str(job_org) != str(org_id):
                    raise HTTPException(status_code=404, detail=f"unknown job {job_id!r}")
            else:
                # Externally created job (no enqueue org recorded): fall back
                # to the tender guard so the tenant boundary still holds.
                guard(str(job.payload.get("tender_id", "")), str(org_id))
        result: dict | None = None
        if job.result:
            try:
                result = json.loads(job.result)
            except (json.JSONDecodeError, TypeError):
                result = {"raw": job.result}
        return JobStatusResponse(
            job_id=job.job_id,
            kind=job.kind,
            state=job.state,
            progress=job.progress,
            error=job.error,
            result=result,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )

    return router


__all__ = [
    "EnqueueReplyRequest",
    "EnqueueReplyResponse",
    "JobStatusResponse",
    "build_jobs_router",
]
