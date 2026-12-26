"""GAEB import surface: ``POST /api/v1/tenders/import``.

The upload endpoint only accepts ``.onlv``; real contracting authorities also
deliver GAEB dialects. This module exposes the SAME ingest flow for the GAEB
family (and .onlv), landing every import in the SAME pipeline state the ONLV
path produces:

    POST /api/v1/tenders/import   multipart .onlv / GAEB XML / GAEB 2000 /
                                  GAEB 90 -> TenderUploadResponse

Security posture is identical to ``/tenders/upload`` (security.py):

- extension allow-list + filename sanitisation (path traversal refused),
- bounded multipart read with the ``CERTUS_MAX_UPLOAD_BYTES`` cap (typed 413),
- magic/content sniff BEFORE any parse (connector registry ``detect_format``
  as source of truth, with the parser's own dialect detector closing its
  GAEB-90 blind spot), ZIP bytes always refused,
- XXE-safe parsing: every XML dialect flows through the domain trunk's
  ``secure_xml.fromstring_secure`` (defusedxml + DOCTYPE/DTD forbidden),
  reached via ``parse_with_fallback`` — the parser package's documented
  one-shot ingest entry (A2063/legacy ONLV, GAEB DA-XML DA83/DA86,
  X31/D31/D81/P81, GAEB 2000, GAEB 90; typed failures only, no guessing).
- tenant-scoped (``get_tenant_id`` / RLS), auth-gated (``auth_guard``),
  dedup 409 on the content SHA via the shared ``(org, source_file_sha)``
  unique constraint, audit-logged like the upload route.

The parse result is normalized into the exact shape ``Pipeline.ingest``
produces (frozen-contract ``StructuredTender`` + INGESTED state + ledger
entry), so downstream T02+ stages run unchanged.
"""

from __future__ import annotations

import hashlib
import os
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from core.orchestration import Pipeline, PipelineStage
from core.organizations import get_org_market
from domains.construction.parser_onlv import ONLVError, parse_with_fallback
from spec.contracts.ledger import Event

from .deps import auth_guard, get_session, get_tenant_id
from .observability import record_upload
from .routes_billing import enforce_tender_quota
from .schemas import TenderUploadResponse
from .security import (
    UploadMagicMismatchError,
    UploadPathTraversalError,
    UploadTooLargeError,
    UploadTypeNotAllowedError,
    _sanitise_filename,
)

#: Import allow-list: the native format plus the GAEB container extensions
#: (DA-XML offer/award files ``.x83``/``.x86``, GAEB 2000 ``.x31``-era files,
#: GAEB 90/86 ``.d*`` phase files). Content sniffing decides reality, never
#: the extension.
IMPORT_EXTENSIONS: frozenset[str] = frozenset(
    {".onlv", ".xml", ".gaeb", ".x31", ".x83", ".x86", ".d83", ".d86"}
)

#: Guards pipeline-id minting + store insertion against concurrent imports
#: (same discipline as the upload route's ``_STORE_LOCK``).
_STORE_LOCK = threading.Lock()


def _decode_upload(content: bytes) -> str:
    """Decode upload bytes: UTF-8 (BOM stripped) first, ANSI/latin-1 fallback.

    GAEB 2000/90 phase files are ANSI (cp1252/latin-1) fixed-format text —
    latin-1 is total (never fails) and is the domain layer's own decoding
    convention (connector_gaeb._import, dialects._decode_sniff).
    """
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("latin-1")


def _smells_like_tender_document(content: bytes) -> bool:
    """Content sniff BEFORE parsing (magic gate, upload-path discipline).

    The connector registry (``detect_format``) is the source of truth: it
    recognizes ONLV XML, GAEB DA-XML and GAEB 2000 ``#begin[GAEB]`` files.
    The parser's dialect detector backstops the registry's GAEB-90 blind
    spot (line records with 6-digit sequence numbers). XML-shaped bytes
    pass the sniff and hit the typed parser, which rejects foreign roots —
    the parse itself stays the final arbiter for everything admitted here.
    """
    stripped = content[:16].lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(b"<"):
        return True
    if stripped[:2] == b"PK":
        return False
    import domains.construction.connectors.registry  # noqa: F401 - side-effect registration
    from domains.construction.connectors import detect_format

    if detect_format(content) is not None:
        return True
    from domains.construction.parser_onlv import ONLVDialect, detect_dialect

    return detect_dialect(content).dialect in {ONLVDialect.GAEB_2000, ONLVDialect.GAEB_90}


def validate_import_upload(
    *,
    filename: str,
    content: bytes,
    max_size_mb: int,
) -> str:
    """Validate one import upload; returns the sanitised filename.

    Raises the same typed ``UploadValidationError`` family as
    ``security.validate_upload`` so the route maps them identically.
    """
    limit_bytes = max_size_mb * 1024 * 1024
    if len(content) > limit_bytes:
        raise UploadTooLargeError(
            f"upload of {len(content)} bytes exceeds the {max_size_mb} MB limit"
        )
    safe = _sanitise_filename(filename)
    ext = os.path.splitext(safe)[1].lower()
    if ext not in IMPORT_EXTENSIONS:
        raise UploadTypeNotAllowedError(
            f"extension {ext!r} is not allowed; expected one of {sorted(IMPORT_EXTENSIONS)}"
        )
    if not _smells_like_tender_document(content):
        raise UploadMagicMismatchError("file does not look like an ONLV or GAEB tender document")
    return safe


def create_import_router(
    *,
    store: dict[str, tuple[Pipeline, str, Any]],
    ledger_path: Path,
    rulebook_call: Any,
    model_call: Any,
    max_upload_bytes: Any,
    persist_new_run: Any,
    append_audit: Any,
    mirror_ledger_to_audit: Any,
) -> APIRouter:
    """Build the import router with the upload route's shared collaborators.

    ``store`` is the SAME in-memory pipeline surface the upload route fills,
    so a pipeline opened by an import is fully runnable through
    ``/api/v1/pipelines/{id}/run`` without special casing. The persistence
    and audit callables are the upload route's closures (same org-scoped
    transactions, same 409 dedup on the content SHA).
    """
    router = APIRouter(tags=["tenders"])

    @router.post("/api/v1/tenders/import", response_model=TenderUploadResponse)
    async def import_tender(
        file: UploadFile | None = File(default=None),
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
        _quota: None = Depends(enforce_tender_quota),
        session: Session = Depends(get_session),
    ) -> TenderUploadResponse:
        """T01: ingest an .onlv OR GAEB tender and open a pipeline for it.

        Same contract as ``POST /api/v1/tenders/upload`` (identical response
        shape), extended to the GAEB family. Dedup 409 on identical content
        within the org; parse failures are typed 400s. Phase B3: creation
        passes the billing entitlement gate (no-op while the flag is off).
        """
        if file is None:
            raise HTTPException(
                status_code=400,
                detail="multipart file field is required",
            )
        max_bytes = max_upload_bytes()
        # Bounded read: never slurp an unbounded multipart body into memory
        # (M3 hardening, mirrored from the upload route).
        content = await file.read(max_bytes + 1)
        if len(content) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=(f"upload exceeds the {max_bytes}-byte limit (CERTUS_MAX_UPLOAD_BYTES)"),
            )
        try:
            validate_import_upload(
                filename=file.filename or "import.xml",
                content=content,
                max_size_mb=max(1, max_bytes // (1024 * 1024)),
            )
        except UploadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except (
            UploadTypeNotAllowedError,
            UploadMagicMismatchError,
            UploadPathTraversalError,
        ) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        text = _decode_upload(content)
        # One-shot parse entry for the whole dialect family: ONLV XML, GAEB
        # DA-XML, X31/D31/D81/P81, GAEB 2000, GAEB 90 — all XXE-safe
        # (secure_xml) and all escalating typed. Anything unparseable is a
        # 400, never a guessed tender.
        try:
            result = parse_with_fallback(text)
        except ONLVError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"upload is not a valid .ONLV or GAEB document: {exc}",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"upload is not a valid .ONLV or GAEB document: {exc}",
            ) from exc

        pipeline = Pipeline(
            pipeline_id=f"pipe_{uuid.uuid4().hex[:12]}",
            ledger_path=ledger_path,
            rulebook_call=rulebook_call,
            model_call=model_call,
            # P1c: the T07 gate applies the org's market (organizations.market,
            # "at" default) - the German disposal rules R15-R18 run for "de"
            # tenants only. /run re-resolves per gate run.
            market=get_org_market(org_id, session),
        )
        # Mirror of Pipeline.ingest's T01 step with parse_with_fallback as
        # the parse entry (ingest hardcodes parse_onlv, which cannot map the
        # X31/D31/D81/P81 shapes). Same transition, same ledger entry shape:
        # the pipeline lands in the SAME INGESTED state the ONLV path
        # produces, so T02+ run unchanged.
        pipeline.tender = result.tender
        pipeline._transition(PipelineStage.INGESTED)
        tender = pipeline.tender
        assert tender is not None, "invariant: parse_with_fallback returned a tender"
        pipeline._append(
            Event.PROGRESS,
            f"T01 ingest: parsed {tender.tender_id!r} "
            f"({len(tender.positions)} positions) from "
            f"{tender.source_document_id!r}",
            decisions=[f"tender {tender.tender_id}: {tender.title}"],
            artifacts=[tender.source_document_id],
            citations=["domains/construction/parser_onlv/__init__.py"],
        )
        # 4-A: dedup on the REAL content hash (same semantics as the upload
        # route: the decoded document text, re-encoded UTF-8).
        content_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        run_row_id = persist_new_run(org_id, pipeline, source_file_sha=content_sha)
        with _STORE_LOCK:
            store[pipeline.pipeline_id] = (pipeline, org_id, run_row_id)
        append_audit(
            org_id,
            task_id="T01",
            summary=(
                f"tender '{tender.title}' ingested -> {pipeline.stage.value} "
                f"(pipeline {pipeline.pipeline_id})"
            ),
            event="started",
        )
        record_upload()
        mirror_ledger_to_audit(org_id)
        return TenderUploadResponse(
            pipeline_id=pipeline.pipeline_id,
            stage=pipeline.stage.value,
            tender=tender,
            tender_id=pipeline.pipeline_id,
            source_document_id=tender.source_document_id,
            title=tender.title,
            auftraggeber=tender.auftraggeber,
            position_count=len(tender.positions),
            trade_package_count=(
                len(pipeline.package_set.packages) if pipeline.package_set else None
            ),
            price_status=tender.price_status.value,
            onlv_version=tender.onlv_version,
        )

    return router
