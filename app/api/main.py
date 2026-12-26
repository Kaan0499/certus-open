"""T10: FastAPI surface for the orchestrator pipeline.

Endpoints (all typed to the frozen contracts):

    POST /api/v1/tenders/upload           ingest .ONLV (T01)
    POST /api/v1/pipelines/{id}/run       T02..T07: package -> match -> dispatch
                                          -> replies -> reconcile -> gate
    GET  /api/v1/pipelines/{id}/status    status + ComplianceReport for review
    GET  /api/v1/pipelines/{id}/priced-lv the reconciled PricedLV
    GET  /api/v1/pipelines/{id}/report    the ComplianceReport
    POST /api/v1/pipelines/{id}/approve   human confirmation (mandatory)
    POST /api/v1/pipelines/{id}/vault-fills   fill unpriced positions from
                                          user-confirmed vault records (RECONCILED only)
    POST /api/v1/pipelines/{id}/export    (gated) priced .ONLV export
    POST /api/v1/tenders/{id}/export/gaeb (gated) GAEB DA86 priced offer
                                          (behind the gaeb_export flag)
    POST /api/v1/tenders/{id}/replies     enqueue reply for async ingestion
                                          (202 + job_id; needs the worker)
    GET  /api/v1/jobs/{job_id}            job status/progress polling
    GET/PATCH /api/v1/org/market          the org's market setting ("at"|"de", P1d)

The T07 rulebook and the T05 model_call are injected at ``create_app`` time
(the LLM and the rulebook are app-level adapters, never HTTP payloads).
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from core.orchestration import Pipeline, PipelineStage, ReplyInput
from core.orchestration.errors import (
    ComplianceGateNotRunError,
    ComplianceRulebookUnavailableError,
    ExportBlockedError,
    HumanConfirmationRequiredError,
    PipelineNotRunError,
    PipelineStateError,
    ReplyNotDispatchedError,
)
from core.organizations import get_org_market
from domains.construction.response_ingest.errors import SourceParseError
from spec.contracts.compliance import Severity
from spec.contracts.priced import line_total

from .auth_store import AuthStore
from .deps import auth_guard, get_session, get_tenant_id
from .llm_gateway import build_model_call
from .observability import record_export, record_export_block, record_upload, setup_metrics
from .routes_analytics import router as analytics_router
from .routes_billing import enforce_tender_quota
from .routes_business import router as business_router
from .routes_features import router as features_router
from .routes_persistence import create_persistence_router
from .schemas import (
    ApproveRequest,
    ExportRequest,
    ExportResult,
    PipelineStatusResponse,
    PreisspiegelBundle,
    PricedLVResponse,
    ReviewBundle,
    RunPipelineRequest,
    TenderUploadResponse,
    UngroundedOffer,
    UploadTenderRequest,
    VaultFillsRequest,
    VaultFillsResult,
    ViolationAckResponse,
)
from .security import (
    CsrfOriginMiddleware,
    UploadMagicMismatchError,
    UploadPathTraversalError,
    UploadTooLargeError,
    UploadTypeNotAllowedError,
    require_role,
    setup_security,
    validate_upload,
)

_LOG = logging.getLogger(__name__)

#: Guards pipeline-id minting + store insertion so two concurrent
#: uploads can never mint the same id and clobber each other's entry.
_STORE_LOCK = threading.Lock()
#: Per-pipeline mutation locks (reliability 2026-12-20): /run, /approve and
#: /export are check-then-act on a SHARED Pipeline object from the anyio
#: threadpool. Without serialization, two concurrent /run calls both pass
#: the stage guard, then interleave list rebuilds (``self.quotes = []``) and
#: appends across the multi-second LLM-extraction window — lost quotes,
#: wrong exported prices, duplicate ledger/webhook side effects.
_PIPELINE_LOCKS: dict[str, threading.Lock] = {}
_PIPELINE_LOCKS_GUARD = threading.Lock()


def _pipeline_lock(pipeline_id: str) -> threading.Lock:
    """Serialize ALL mutations of one pipeline (per-process; multi-worker
    deployments need DB row locking — documented in the reliability report)."""
    with _PIPELINE_LOCKS_GUARD:
        lock = _PIPELINE_LOCKS.get(pipeline_id)
        if lock is None:
            lock = threading.Lock()
            _PIPELINE_LOCKS[pipeline_id] = lock
        return lock


#: Default cap for a single .ONLV upload (bytes). Override via
#: ``CERTUS_MAX_UPLOAD_BYTES``. Enforced on the multipart body BEFORE it is
#: read into memory, so an oversized upload is rejected with a typed 413
#: instead of exhausting the worker's memory (M3 hardening).
_DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MiB


def _max_upload_bytes() -> int:
    raw = os.environ.get("CERTUS_MAX_UPLOAD_BYTES", "").strip()
    if not raw:
        return _DEFAULT_MAX_UPLOAD_BYTES
    try:
        return max(1, int(raw))
    except ValueError:
        return _DEFAULT_MAX_UPLOAD_BYTES


def _default_ledger_path() -> Path:
    root = Path(os.environ.get("CERTUS_ROOT", Path(__file__).resolve().parents[2]))
    return root / "tasks" / "ledger.jsonl"


def _default_auth_session_factory():
    """Sync session factory for the auth store (defaults to CERTUS_DATABASE_URL)."""
    from core.persistence.config import session_factory as _sf

    return _sf()


def _review_positions_text(pipeline: Pipeline) -> dict[str, str]:
    """position_number -> langtext for every priced position with a langtext.

    The frozen ``PricedPosition`` carries no langtext, so the review payload
    joins it back from the tender's parsed positions. Empty langtext is
    skipped.
    """
    if pipeline.priced_lv is None or pipeline.tender is None:
        return {}
    priced = {pp.position_number for pp in pipeline.priced_lv.positions}
    return {
        pos.position_number: pos.langtext
        for pos in pipeline.tender.positions
        if pos.position_number in priced and pos.langtext
    }


def _review_ungrounded_offers(pipeline: Pipeline) -> list[UngroundedOffer]:
    """UngroundedOffer rows for quote lines without a resolvable citation.

    Quantity/unit prefer the supplier's own restatement and fall back to the
    LV position's values (same position - LV data, never invented); both are
    ``None`` when neither side states them. ``total`` is ``unit_price x
    quantity`` via the sanctioned ``line_total`` (HALF_UP to the cent) and is
    only set when a quantity exists.
    """
    rows: list[UngroundedOffer] = []
    for quote in pipeline.quotes or []:
        for line in quote.lines:
            if line.is_grounded:
                continue
            lv_position = (
                pipeline.tender.by_number(line.position_number)
                if pipeline.tender is not None
                else None
            )
            quantity = line.quantity
            if quantity is None and lv_position is not None:
                quantity = lv_position.quantity
            unit = line.unit
            if unit is None and lv_position is not None:
                unit = lv_position.unit
            rows.append(
                UngroundedOffer(
                    position_number=line.position_number,
                    supplier_id=quote.supplier_id,
                    quote_id=quote.quote_id,
                    unit_price=float(line.unit_price),
                    confidence=line.confidence,
                    quantity=float(quantity) if quantity is not None else None,
                    unit=unit,
                    total=(
                        float(line_total(quantity, line.unit_price))
                        if quantity is not None
                        else None
                    ),
                )
            )
    return rows


#: Minimum JWT secret length; shorter secrets are refused at startup (C1).
_MIN_JWT_SECRET_LEN = 32


def _mark_demo_xml(xml: str) -> str:
    """Add the demo notice after the XML declaration, which must stay first."""
    notice = "<!-- DEMO-MODUS: Demo-Export, keine echten Angebote -->\n"
    if xml.startswith("<?xml"):
        declaration, sep, rest = xml.partition("?>")
        return f"{declaration}{sep}\n{notice}{rest.lstrip()}"
    return notice + xml


def create_app(
    *,
    model_call: Callable[[str, str], str] | None = None,
    rulebook_call: Callable[..., object] | None = None,
    ledger_path: Path | None = None,
    session_factory: Any | None = None,
    persistence_session_factory: Any | None = None,
    auth_session_factory: Any | None = None,
    jwt_secret: str | None = None,
    require_auth: bool | None = None,
    default_org_id: Any | None = None,
    dataset_root: Path | None = None,
    demo_mode: bool | None = None,
) -> FastAPI:
    """Build the FastAPI app.

    Args:
        model_call: injected LLM adapter for T05 ``ingest_reply``
            (``(system_prompt, user_prompt) -> raw JSON``). Explicit injection
            always wins; when None, ``build_model_call()`` supplies the
            env-configured gateway (see app/api/llm_gateway.py) if a key is
            set - otherwise model_call stays None (offline/recorded mode).
        demo_mode: when True the whole instance runs in DEMO mode: the
            deterministic offline model_call is forced (a live LLM key is
            never used), billing/OAuth/real outreach are gated, and exports
            are marked DEMO. Defaults to ``CERTUS_DEMO_MODE=1`` in the
            environment. Off by default (fail-safe).
        rulebook_call: injected T07 gate (defaults to the documented
            ``compliance.run_rulebook`` when available).
        ledger_path: where pipeline audit entries are appended
            (defaults to ``<repo>/tasks/ledger.jsonl``).
        session_factory: SYNC session factory for the request-scoped DB
            (suppliers/outreach/ledger/GDPR via deps.get_session).
        persistence_session_factory: ASYNC session factory for the org-scoped
            persistence/datasets/intelligence routers; when None those routes
            answer 503 (persistence not configured).
        auth_session_factory: SYNC session factory for the argon2id auth store
            (db-backed users); defaults to CERTUS_DATABASE_URL.
        jwt_secret: when set (>= 32 chars), JWT auth is ENABLED and
            ``require_auth`` defaults to True. A shorter secret is refused at
            startup rather than silently weakening every issued token.
        require_auth: enforce 401 without a valid token. Defaults to True
            whenever ``jwt_secret`` is configured (C1); without a secret the
            app stays in anonymous dev mode.
        default_org_id: fallback org for anonymous dev-mode requests.
        dataset_root: where dataset uploads are stored (defaults to
            ``<repo>/data/datasets``); tests pass a temp path.
    """
    # F1 (security-testing 2026-09-20): the documented factory launch path
    # (``uvicorn app.api.main:create_app``) MUST behave like the scripted
    # launchers and read ``CERTUS_JWT_SECRET`` from the environment - a
    # production boot with the env var set but no explicit argument silently
    # ran in the insecure opaque mode before this line existed.
    if jwt_secret is None:
        jwt_secret = os.environ.get("CERTUS_JWT_SECRET", "").strip() or None

    if jwt_secret is not None and len(jwt_secret) < _MIN_JWT_SECRET_LEN:
        raise RuntimeError(
            "CERTUS_JWT_SECRET must be at least "
            f"{_MIN_JWT_SECRET_LEN} characters - refuse to boot with a "
            "brute-forceable signing key"
        )

    import os as _os

    env_require = _os.environ.get("CERTUS_REQUIRE_AUTH", "").strip()
    if require_auth is None:
        require_auth = bool(env_require) or jwt_secret is not None
    elif not require_auth and bool(env_require):
        require_auth = True

    jwt_enabled = jwt_secret is not None

    # F2 (security-testing 2026-09-20): opaque mode (no JWT secret) is only
    # ever acceptable in local/dev/test. In any other environment it silently
    # produced per-boot random tenants, unvalidated "sessions" and 500s on
    # API-key issuance. Refuse to boot instead of running insecure.
    _boot_env = os.environ.get("CERTUS_ENV", "").strip().lower()
    if not jwt_enabled and _boot_env not in ("", "local", "dev", "development", "test"):
        raise RuntimeError(
            "CERTUS_JWT_SECRET must be configured outside local/dev/test "
            "environments - refusing to boot in insecure opaque mode"
        )

    ledger = ledger_path or _default_ledger_path()
    sync_sf = auth_session_factory or _default_auth_session_factory()
    if model_call is None:
        # F28 (security-testing 2026-09-20): the pipeline processes REAL
        # supplier data - the EU-sovereignty guard must be active, never
        # short-circuited by an implicit synthetic default.
        model_call = build_model_call(real_customer_data=True)

    # DEMO MODE: force the deterministic offline model adapter and never let a
    # live LLM key leak into the demo. This makes every demo run reproducible.
    if demo_mode is None:
        demo_mode = bool(os.environ.get("CERTUS_DEMO_MODE", "").strip())
    if demo_mode:
        from .offline_model import make_deterministic_model_call

        model_call = make_deterministic_model_call()
    #: pipeline_id -> (pipeline, owning org id, durable pipelines-row id).
    #: Multi-tenant boundary for the in-memory pipeline surface: a pipeline is
    #: only ever reachable through its owning org's requests (404 otherwise).
    store: dict[str, tuple[Pipeline, str, Any]] = {}

    def _get_org_market(org_id: str) -> str:
        """Resolve the org's market (P1c, "at" default) for pipeline gates.

        Uses the privileged factory (org settings are not tenant data the RLS
        GUC gates); ``get_org_market`` never raises - any failure falls back
        to "at", so the market can never break an upload/demo seed.
        """
        from core.persistence.config import session_factory as _sf

        factory = sync_sf or _sf()
        with factory() as session:
            return get_org_market(org_id, session)

    def _append_audit(
        org_id: str,
        *,
        task_id: str,
        summary: str,
        event: str = "decision",
        agent: str = "certus-api",
        role: Any | None = None,
        session: Any | None = None,
    ) -> None:
        """Append one org-scoped audit row (the persisted ledger stream).

        With ``session`` (the request-scoped session) the row joins THAT
        transaction - audit and state commit/roll back together. Without it
        the legacy fresh sync session applies (set_config + immediate
        commit) for standalone callers.
        """
        import uuid as _uuid

        from sqlalchemy import text as _text

        from db.models import AuditLog
        from db.models.enums import AuditEvent, AuditRole

        if session is not None:
            session.add(
                AuditLog(
                    org_id=_uuid.UUID(str(org_id)),
                    task_id=task_id,
                    agent_id=agent,
                    model="certus-api",
                    role=AuditRole(role) if role is not None else AuditRole.WORKER,
                    event=AuditEvent(event),
                    summary=summary,
                )
            )
            session.flush()
            return
        with sync_sf() as session:
            session.execute(
                _text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": str(org_id)},
            )
            session.add(
                AuditLog(
                    org_id=_uuid.UUID(str(org_id)),
                    task_id=task_id,
                    agent_id=agent,
                    model="certus-api",
                    role=AuditRole(role) if role is not None else AuditRole.WORKER,
                    event=AuditEvent(event),
                    summary=summary,
                )
            )
            session.commit()

    def _emit_webhook(org_id: str, event_type: str, pipeline_id: Any, payload: dict) -> None:
        """M2: best-effort outbound webhook fan-out (never breaks a route).

        Bound to the sync auth session factory + the app's demo flag; the
        emit() inside swallows everything already - this try/except is
        belt-and-braces so a delivery hiccup can never surface as a 5xx.
        """
        try:
            from core.webhooks import emit

            emit(
                sync_sf,
                org_id=str(org_id),
                event_type=event_type,
                pipeline_id=str(pipeline_id) if pipeline_id is not None else None,
                payload=payload,
                demo_mode=bool(demo_mode),
            )
        except Exception:  # noqa: BLE001 - push events are strictly additive
            _LOG.exception("webhook emit failed (%s, pipeline %s)", event_type, pipeline_id)

    def _persist_new_run(
        org_id: str, pipeline: Pipeline, *, source_file_sha: str | None = None
    ) -> Any:
        """Create this pipeline's durable rows: tenders + pipelines(state_data).

        The outreach/review surfaces read ONLY the persisted state, so every
        transition snapshots through ``pipeline_store.snapshot_state`` - the
        same contract the async persistence router uses.
        """
        import uuid as _uuid

        from core.persistence.pipeline_store import snapshot_state
        from db.models import Organization, PipelineRun, Tender
        from db.models.enums import PipelineStage as _DbStage

        with sync_sf() as session:
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": str(org_id)},
            )
            # Standalone deployments without a configured default org get an
            # ephemeral one so uploads never die on an FK to a missing org.
            org_uuid = _uuid.UUID(str(org_id))
            if session.get(Organization, org_uuid) is None:
                session.add(
                    Organization(
                        id=org_uuid,
                        name="Ephemeral Org",
                        slug=f"ephemeral-{org_uuid.hex[:12]}",
                    )
                )
                session.flush()
            tender = Tender(
                id=_uuid.uuid4(),
                org_id=_uuid.UUID(str(org_id)),
                title=(
                    pipeline.tender.title
                    if pipeline.tender is not None
                    else "unbenannte Ausschreibung"
                ),
                source_file_sha=source_file_sha or _uuid.uuid4().hex * 2,
                parsed_data={},
            )
            session.add(tender)
            try:
                session.flush()
            except Exception as exc:
                from sqlalchemy.exc import IntegrityError as _IntegrityError

                if isinstance(exc, _IntegrityError) or (
                    exc.__cause__ is not None and isinstance(exc.__cause__, _IntegrityError)
                ):
                    session.rollback()
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "Ein identisches Angebot wurde in dieser Organisation "
                            "bereits hochgeladen."
                        ),
                    ) from exc
                raise
            row = PipelineRun(
                org_id=_uuid.UUID(str(org_id)),
                tender_id=tender.id,
                stage=_DbStage(pipeline.stage.value),
                state_data=snapshot_state(pipeline),
            )
            session.add(row)
            session.commit()
            return row.id

    def _persist_run_update(run_row_id: Any, org_id: str, pipeline: Pipeline) -> None:
        """Upsert the latest snapshot onto the pipeline's durable row."""

        from core.persistence.outbox_store import persist_outbox
        from core.persistence.pipeline_store import snapshot_state
        from db.models import PipelineRun
        from db.models.enums import PipelineStage as _DbStage

        with sync_sf() as session:
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": str(org_id)},
            )
            row = session.get(PipelineRun, run_row_id)
            if row is not None:
                row.stage = _DbStage(pipeline.stage.value)
                row.state_data = snapshot_state(pipeline)
            # T04 delivery state is durable too (dispatch happens on /run).
            persist_outbox(session, org_id=str(org_id), pipeline=pipeline)
            session.commit()

    _LEDGER_OFFSET_FILE = ledger.parent / "ledger.offset"

    def _load_ledger_offset() -> int:
        """Durable mirror offset (restart-safe).

        The in-memory offset used to reset to 0 on every boot, re-importing
        the whole JSONL into audit_log as duplicates after each restart.
        The sidecar file survives restarts; a shrunk/rotated ledger resets
        to 0 (offset > file size means the file was replaced).
        """
        try:
            return int(_LEDGER_OFFSET_FILE.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            return 0

    def _save_ledger_offset(offset: int) -> None:
        try:
            _LEDGER_OFFSET_FILE.write_text(str(offset), encoding="utf-8")
        except OSError:
            _LOG.warning("ledger mirror: could not persist offset %d", offset, exc_info=True)

    _ledger_offset = {"bytes": _load_ledger_offset()}

    def _mirror_ledger_to_audit(org_id: str) -> None:
        """Import newly written tasks/ledger.jsonl lines into audit_log.

        The orchestrator Pipeline keeps appending its own rich entries
        (T10-orchestrate, T10-pipeline, ...) to the JSONL stream; the queryable
        per-org ledger is the ``audit_log`` table. Reliability 2026-12-20:
        the stream is GLOBAL (one file for every org), so an entry is only
        mirrored under the org STAMPED ON THE ENTRY (``LedgerEntry.org_id``,
        set by the Pipeline at append time). Unstamped legacy entries are
        skipped — their attribution is unknowable, and attributing them to
        the acting org leaked other tenants' tender data into this org's
        /ledger (cross-tenant audit contamination, live-confirmed).
        """
        import uuid as _uuid

        from db.models import AuditLog
        from db.models.enums import AuditEvent, AuditRole
        from spec.contracts.ledger import LedgerEntry as _LedgerEntry

        if not ledger.exists():
            return
        with open(ledger, encoding="utf-8") as fh:
            start = _ledger_offset["bytes"]
            if start > ledger.stat().st_size:  # rotated/replaced -> start over
                start = 0
            fh.seek(start)
            fresh_lines = fh.readlines()
            _ledger_offset["bytes"] = fh.tell()
        if not fresh_lines:
            return
        imported = 0
        with sync_sf() as session:
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": str(org_id)},
            )
            for line in fresh_lines:
                if not line.strip():
                    continue
                try:
                    entry = _LedgerEntry.model_validate_json(line)
                except Exception:  # noqa: BLE001 - skip non-conforming lines
                    _LOG.debug("ledger mirror: skipping non-conforming line %.80r", line)
                    continue
                if str(entry.org_id) != str(org_id):
                    # Another org's entry (or a legacy unstamped line) —
                    # never attribute it to the acting org.
                    continue
                try:
                    event = AuditEvent(entry.event.value)
                except ValueError:
                    event = AuditEvent.PROGRESS
                try:
                    role = AuditRole(entry.role.value)
                except ValueError:
                    role = AuditRole.WORKER
                session.add(
                    AuditLog(
                        org_id=_uuid.UUID(str(org_id)),
                        task_id=entry.task_id,
                        agent_id=entry.agent_id,
                        model=entry.model,
                        role=role,
                        event=event,
                        summary=entry.summary,
                        decisions=[
                            d if isinstance(d, dict) else {"text": str(d)}
                            for d in (entry.decisions or [])
                        ]
                        or None,
                        artifacts=[
                            a if isinstance(a, dict) else {"ref": str(a)}
                            for a in (entry.artifacts or [])
                        ]
                        or None,
                    )
                )
                imported += 1
            session.commit()
        _save_ledger_offset(_ledger_offset["bytes"])

    def _seed_demo_org(org_id: str) -> None:
        """Seed a freshly-registered tenant with the full demo world.

        Only ever called when the app runs in demo mode. Reuses the SAME
        in-process pipeline machinery as a real upload/run (persist closures
        and supplier persistence), so the customer's first login shows a
        fully-priced tender at the Preisspiegel/gate stage. Any failure is
        logged and swallowed — registration must never fail because seeding
        hiccuped (the tenant is still usable, just empty).
        """
        try:
            import logging as _logging

            from core.demo.bootstrap import (
                DEMO_LV_PATH,
                build_reply_text,
                make_suppliers,
                replay_tender,
            )
            from spec.contracts.supplier import Supplier as SupplierContract
            from spec.contracts.supplier import SupplierSource

            if not DEMO_LV_PATH.exists():
                _logging.getLogger(__name__).warning("demo seed skipped: %s missing", DEMO_LV_PATH)
                return

            # 1. parse + replay to learn packages / per-request disclosed positions
            from domains.construction.packaging import package_trade_positions
            from domains.construction.parser_onlv import parse_onlv

            parsed = parse_onlv(DEMO_LV_PATH, source_document_id="demo_seed")
            pkg_set = package_trade_positions(parsed.tender)
            trades = sorted(
                {
                    p.trade.value if hasattr(p.trade, "value") else str(p.trade)
                    for p in pkg_set.packages
                }
            )
            # Supplier ids are a global primary key, so make them unique per
            # tenant; otherwise only the first demo account could be seeded.
            org_suffix = str(org_id).replace("-", "")[:12]
            suppliers = [
                {**s, "supplier_id": f"{s['supplier_id']}-{org_suffix}"}
                for s in make_suppliers([{"trade": t} for t in trades])
            ]
            _tender, requests = replay_tender(DEMO_LV_PATH, suppliers)
            level_by_id = {s["supplier_id"]: s["price_level"] for s in suppliers}

            # 2. seed the supplier directory (org-scoped, RLS-set like the routes)
            from app.api.routes_suppliers import _persist as _persist_supplier

            supplier_contracts: list[SupplierContract] = []
            with sync_sf() as session:
                session.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(org_id)}
                )
                for s in suppliers:
                    contract = SupplierContract(
                        supplier_id=s["supplier_id"],
                        name=s["name"],
                        email=s["email"],
                        trades=s["trades"],
                        city=s.get("city"),
                        postal_code=s.get("postal_code"),
                        source=SupplierSource.UPLOADED_LIST,
                        active=True,
                    )
                    supplier_contracts.append(contract)
                    _persist_supplier(session, str(org_id), contract)
                session.commit()

            # 3. build + run the pipeline (ingest -> dispatch -> replies -> gate)
            import uuid as _uuid

            pipeline = Pipeline(
                pipeline_id=f"pipe_{_uuid.uuid4().hex[:12]}",
                ledger_path=ledger,
                rulebook_call=rulebook_call,
                model_call=model_call,
                market=_get_org_market(org_id),
            )
            xml = DEMO_LV_PATH.read_text(encoding="utf-8")
            pipeline.ingest(xml, source_document_id="demo")
            run_row_id = _persist_new_run(
                org_id,
                pipeline,
                source_file_sha=hashlib.sha256(xml.encode("utf-8")).hexdigest(),
            )
            with _STORE_LOCK:
                store[pipeline.pipeline_id] = (pipeline, org_id, run_row_id)

            pipeline.package()
            pipeline.match(supplier_contracts)
            pipeline.dispatch(supplier_contracts)
            _persist_run_update(run_row_id, org_id, pipeline)

            request_ids = [r.request_id for r in pipeline.requests]
            replies = []
            for idx, req_id in enumerate(request_ids):
                info = requests[idx]
                replies.append(
                    ReplyInput(
                        request_id=req_id,
                        text_export=build_reply_text(
                            supplier_id=info["supplier_id"].removesuffix(f"-{org_suffix}"),
                            supplier_name=next(
                                s["name"]
                                for s in suppliers
                                if s["supplier_id"] == info["supplier_id"]
                            ),
                            request_index=idx,
                            disclosed=info["disclosed"],
                            price_level=level_by_id.get(info["supplier_id"], 1.0),
                            omit_slot=idx % 3,
                        ),
                    )
                )
            pipeline.ingest_replies(replies)
            pipeline.reconcile()
            pipeline.run_compliance_gate()
            _persist_run_update(run_row_id, org_id, pipeline)
            _mirror_ledger_to_audit(org_id)
        except Exception:
            import logging as _logging

            _logging.getLogger(__name__).exception("demo seed failed for org %s", org_id)

    def _rehydrate_pipeline(pipeline_id: str, org_id: str):
        """Reload a pipeline from its durable snapshot (restart recovery).

        Reliability 2026-12-20: the in-memory ``store`` used to be the ONLY
        access path — every restart orphaned all in-flight pipelines (404 for
        /run, /approve, /export, review...) even though the full state was
        durably snapshotted in ``pipelines.state_data``. On a cache miss the
        row is now restored (same rehydration machinery the outreach screen
        uses) and cached, so a restart no longer bricks tenders mid-review.
        """
        from sqlalchemy import select as _select

        from core.persistence.outbox_store import load_outbox
        from core.persistence.pipeline_store import restore_state
        from db.models import PipelineRun

        org_uuid = uuid.UUID(str(org_id))
        with sync_sf() as session:
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": str(org_id)},
            )
            rows = session.scalars(_select(PipelineRun).where(PipelineRun.org_id == org_uuid)).all()
            hit = None
            for row in rows:
                state = row.state_data or {}
                if state.get("pipeline_id") == pipeline_id or str(row.id) == pipeline_id:
                    hit = (row, state)
                    break
            if hit is None:
                return None
            row, state = hit
            revived = Pipeline(
                pipeline_id=pipeline_id,
                ledger_path=ledger,
                rulebook_call=rulebook_call,
                model_call=model_call,
                market=get_org_market(org_id, session),
                org_id=str(org_id),
            )
            restore_state(state, revived)
            revived.outbox = (
                load_outbox(session, org_id=str(org_uuid), pipeline_id=pipeline_id)
                or revived.outbox
            )
            return (revived, org_id, row.id)

    def _get_pipeline(pipeline_id: str, org_id: str | None = None) -> Pipeline:
        entry = store.get(pipeline_id)
        if entry is None and org_id is not None:
            entry = _rehydrate_pipeline(pipeline_id, org_id)
            if entry is not None:
                with _STORE_LOCK:
                    store.setdefault(pipeline_id, entry)
                entry = store[pipeline_id]
        if entry is None:
            raise HTTPException(status_code=404, detail=f"unknown pipeline {pipeline_id!r}")
        pipeline, owner_org, _run_row_id = entry
        # Cross-org reads are a hard 404 - never leak existence across orgs.
        if org_id is not None and str(owner_org) != str(org_id):
            raise HTTPException(status_code=404, detail=f"unknown pipeline {pipeline_id!r}")
        return pipeline

    def _status(pipeline: Pipeline) -> PipelineStatusResponse:
        report = pipeline.report
        ko_codes = (
            [v.code for v in report.ko_violations]
            if report is not None and hasattr(report, "ko_violations")
            else []
        )
        warnings = (
            [v.code for v in report.warnings]
            if report is not None and hasattr(report, "warnings")
            else []
        )
        return PipelineStatusResponse(
            pipeline_id=pipeline.pipeline_id,
            stage=pipeline.stage.value,
            halted=pipeline.stage is PipelineStage.HALTED,
            position_count=len(pipeline.tender.positions) if pipeline.tender else 0,
            package_count=len(pipeline.package_set.packages) if pipeline.package_set else None,
            request_count=len(pipeline.requests),
            request_ids=[r.request_id for r in pipeline.requests],
            quote_count=len(pipeline.quotes),
            priced_position_count=(
                len(pipeline.priced_lv.positions) if pipeline.priced_lv else None
            ),
            unpriced_count=len(pipeline.unpriced_ids) if pipeline.unpriced_ids else None,
            vault_fill_available=(
                len(pipeline.unpriced_ids)
                if pipeline.stage is PipelineStage.RECONCILED and pipeline.unpriced_ids
                else 0
            ),
            export_blocked=bool(report.export_blocked) if report is not None else None,
            export_ready=pipeline.stage
            in {
                PipelineStage.HUMAN_CONFIRMED,
                PipelineStage.EXPORTED,
            },
            report=report,
            ko_violation_codes=ko_codes,
            warnings=warnings,
        )

    def _http_error(exc: Exception) -> HTTPException:
        if isinstance(exc, PipelineStateError):
            return HTTPException(status_code=409, detail=str(exc))
        if isinstance(exc, ReplyNotDispatchedError):
            return HTTPException(status_code=400, detail=str(exc))
        if isinstance(exc, ComplianceRulebookUnavailableError):
            return HTTPException(status_code=503, detail=str(exc))
        if isinstance(exc, ExportBlockedError):
            return HTTPException(status_code=403, detail=str(exc))
        if isinstance(exc, HumanConfirmationRequiredError):
            return HTTPException(status_code=403, detail=str(exc))
        if isinstance(exc, (ComplianceGateNotRunError, PipelineNotRunError)):
            return HTTPException(status_code=409, detail=str(exc))
        return HTTPException(status_code=500, detail=str(exc))

    app = FastAPI(title="Certus API", version="0.0.1")

    from .routes_auth import create_auth_router
    from .routes_org import (
        create_org_market_router,
        create_org_pricing_preferences_router,
        create_org_skills_consent_router,
    )
    from .routes_outreach import create_outreach_router
    from .routes_pricing import create_pricing_router
    from .routes_pricing_reference import create_pricing_reference_router
    from .routes_suppliers import create_suppliers_router
    from .routes_team import create_team_router

    # -- request-scoped state (read by app.api.deps) -------------------------
    app.state.session_factory = session_factory or _default_auth_session_factory()
    # M1: privileged (non-RLS) session factory for credential resolution -
    # API-key lookups run BEFORE the tenant GUC exists (deps._api_key_principal).
    app.state.auth_session_factory = sync_sf
    app.state.jwt_enabled = jwt_enabled
    app.state.jwt_secret = jwt_secret
    app.state.require_auth = require_auth
    app.state.default_org_id = default_org_id or str(uuid.uuid4())
    app.state.ledger_path = ledger

    # One shared AuthStore: the persistence router must see the same sessions
    # as the auth router (org binding reads org_id_for_token). Users live in
    # the DB; passwords are argon2id PHC strings.
    auth_store = AuthStore(
        auth_session_factory or _default_auth_session_factory(),
        jwt_secret=jwt_secret,
    )
    app.include_router(create_auth_router(store=auth_store))
    # Phase B2: multi-seat team management (invites, roles, deactivation).
    app.include_router(create_team_router(auth_store=auth_store))
    # P1d: org settings (market switch) - privileged session factory,
    # mirrors _get_org_market's org-settings-are-not-tenant-data posture.
    app.include_router(create_org_market_router(session_factory=sync_sf))
    # plan §3.2: org pricing preferences (region/source) - same posture.
    app.include_router(create_org_pricing_preferences_router(session_factory=sync_sf))
    # Skills-Karten: org-level data-sharing consent (per-trade scope,
    # lifecycle, audited) - same org-settings posture as above.
    app.include_router(create_org_skills_consent_router(session_factory=sync_sf))
    app.include_router(create_suppliers_router())
    app.include_router(create_outreach_router())
    app.include_router(create_pricing_router())
    app.include_router(create_pricing_reference_router())
    app.include_router(create_persistence_router(auth_store, persistence_session_factory))
    from .routes_datasets import create_datasets_router

    app.include_router(
        create_datasets_router(
            auth_store,
            persistence_session_factory,
            dataset_root=dataset_root,
        )
    )
    from .routes_intelligence import create_intelligence_router
    from .routes_my_tenders import create_my_tenders_router
    from .routes_positions import _active_overrides, _tender_uuid
    from .routes_tenders import create_tenders_router

    app.include_router(create_intelligence_router(auth_store, persistence_session_factory))
    # BEFORE the discovery router: the static /tenders/mine must win over the
    # discovery router's parameterized /tenders/{tender_id} (route order).
    app.include_router(create_my_tenders_router())
    app.include_router(create_tenders_router(auth_store, persistence_session_factory))
    # P2b: position-level review actions (manual overrides + comments). The
    # router keys on the SAME in-memory pipeline store the upload route fills
    # and reuses the durable-snapshot closure (see routes_positions.py
    # docstring for the wiring contract). Mounted AFTER create_tenders_router
    # because its /tenders/{tender_id}/positions/* paths nest under that
    # prefix without colliding with the discovery routes.
    from .routes_positions import create_positions_router

    app.include_router(create_positions_router(store=store, persist_run_update=_persist_run_update))

    from app.jobs import InMemoryJobStore, JobQueue
    from app.jobs.router import build_jobs_router

    # WS-P6 async jobs — the tested-but-secondary path (the synchronous /run
    # flow stays the demo/CI default; nothing in the UI or the pipeline
    # endpoints switches to the queue). POST replies enqueues (202 + job_id),
    # GET /jobs/{id} polls; processing requires a running worker
    # (``python -m app.jobs.worker``, or an in-process worker over
    # ``app.state.job_store``/``app.state.job_queue`` when no Redis is
    # configured — the in-process deque fallback cannot cross processes).
    # Tenant-scoped with the same deps as every other router; the tender
    # guard is ``_get_pipeline`` (hard 404 across orgs) exactly like the
    # sibling tender routes.
    job_store = InMemoryJobStore()
    job_queue = JobQueue()
    app.state.job_store = job_store
    app.state.job_queue = job_queue
    app.include_router(
        build_jobs_router(
            store=job_store,
            queue=job_queue,
            auth_dep=auth_guard,
            tenant_dep=get_tenant_id,
            tender_guard=_get_pipeline,
        )
    )

    app.include_router(
        __import__("app.api.routes_import", fromlist=["create_import_router"]).create_import_router(
            store=store,
            ledger_path=ledger,
            rulebook_call=rulebook_call,
            model_call=model_call,
            max_upload_bytes=_max_upload_bytes,
            persist_new_run=_persist_new_run,
            append_audit=_append_audit,
            mirror_ledger_to_audit=_mirror_ledger_to_audit,
        )
    )

    @app.post("/api/v1/tenders/upload", response_model=TenderUploadResponse)
    async def upload_tender(
        request: Request,
        file: UploadFile | None = File(default=None),
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
        _quota: None = Depends(enforce_tender_quota),
    ) -> TenderUploadResponse:
        """T01: ingest an .ONLV and open a pipeline for it.

        Accepts the .ONLV either as multipart ``file`` (the UI contract) or
        as a JSON body ``{"xml": ..., "source_document_id": ...}`` (the
        pipeline API contract). Phase B3: creation passes the billing
        entitlement gate (no-op while the ``billing`` flag is off).
        """
        if file is not None:
            max_bytes = _max_upload_bytes()
            # Bounded read: never slurp an unbounded multipart body into
            # memory. Read at most limit+1 bytes; one byte over the limit is
            # enough to reject with a typed 413.
            content = await file.read(max_bytes + 1)
            if len(content) > max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=(f"upload exceeds the {max_bytes}-byte limit (CERTUS_MAX_UPLOAD_BYTES)"),
                )
            try:
                validated = validate_upload(
                    filename=file.filename or "upload.onlv",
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
            if validated.is_zip:
                raise HTTPException(
                    status_code=400,
                    detail="tender upload must be an .onlv XML file",
                )
            try:
                xml = content.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"upload is not valid UTF-8: {exc}",
                ) from exc
            source_document_id = None
        else:
            try:
                raw_body = await request.json()
            except Exception:  # noqa: BLE001 - invalid JSON is a client error
                raise HTTPException(
                    status_code=400, detail="request body must be valid JSON"
                ) from None
            body = UploadTenderRequest.model_validate(raw_body)
            xml = body.xml
            source_document_id = body.source_document_id
            if len(xml.encode("utf-8")) > _max_upload_bytes():
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"xml payload exceeds the {_max_upload_bytes()}-byte "
                        "limit (CERTUS_MAX_UPLOAD_BYTES)"
                    ),
                )
        pipeline = Pipeline(
            pipeline_id=f"pipe_{uuid.uuid4().hex[:12]}",
            ledger_path=ledger,
            rulebook_call=rulebook_call,
            model_call=model_call,
            market=_get_org_market(org_id),
            org_id=str(org_id),
        )
        try:
            # Reliability 2026-12-20: this route is `async def`, so blocking
            # work runs ON THE EVENT LOOP — a 50MiB ONLV parse froze every
            # concurrent request. Every blocking stage is offloaded to the
            # threadpool; the route stays async only to await the body.
            await run_in_threadpool(pipeline.ingest, xml, source_document_id=source_document_id)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"upload is not a valid .ONLV document: {exc}",
            ) from exc
        # 4-A: the tender's unique (org, source_file_sha) constraint only
        # protects against duplicate uploads when the sha is the REAL content
        # hash - not a random synthetic id.
        content_sha = hashlib.sha256(xml.encode("utf-8")).hexdigest()
        run_row_id = await run_in_threadpool(
            _persist_new_run, org_id, pipeline, source_file_sha=content_sha
        )
        # uuid4 ids cannot collide, but the dict insert is still guarded so a
        # read-modify of the shared store never interleaves with a concurrent
        # upload's insert.
        with _STORE_LOCK:
            store[pipeline.pipeline_id] = (pipeline, org_id, run_row_id)
        tender = pipeline.tender
        await run_in_threadpool(
            _append_audit,
            org_id,
            task_id="T01",
            summary=(
                f"tender '{tender.title}' ingested -> {pipeline.stage.value} "
                f"(pipeline {pipeline.pipeline_id})"
            ),
            event="started",
        )
        record_upload()
        await run_in_threadpool(_mirror_ledger_to_audit, org_id)
        # M2: push tender.ingested (AFTER the ingest + persist succeeded).
        await run_in_threadpool(
            _emit_webhook,
            org_id,
            "tender.ingested",
            pipeline.pipeline_id,
            {
                "title": tender.title,
                "position_count": len(tender.positions),
                "source_document_id": tender.source_document_id,
            },
        )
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

    @app.post("/api/v1/pipelines/{pipeline_id}/run", response_model=PipelineStatusResponse)
    def run_pipeline(
        pipeline_id: str,
        body: RunPipelineRequest,
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
    ) -> PipelineStatusResponse:
        """Advance the pipeline to the next phase (T02..T07).

        The run is resumable, because replies reference the request ids that
        dispatch creates::

            POST /run {"suppliers": [...]}        -> dispatch (T02..T04)
            POST /run {"replies": [...], ...}     -> gate     (T05..T07)

        A second call may carry an (ignored) supplier list or an empty one;
        the pipeline advances from its current stage only.
        """
        pipeline = _get_pipeline(pipeline_id, org_id)
        # P1c: the T07 gate applies the org's CURRENT market (source of truth
        # is organizations.market, re-resolved per run - e.g. the German
        # disposal rules R15-R18 run for "de" tenants only).
        pipeline.market = get_org_market(org_id, session)
        stage_before = pipeline.stage
        # First-call (dispatch) validation: requires non-empty suppliers.
        # Raised BEFORE the try/except so the HTTPException is never swallowed
        # by the generic _http_error mapper. Second-call (replies) path hits
        # this only when stage is not INGESTED, so omitting suppliers is fine.
        if pipeline.stage is PipelineStage.INGESTED and not body.suppliers:
            raise HTTPException(
                status_code=422,
                detail="suppliers must not be empty for the first /run call (stage=ingested)",
            )
        try:
            with _pipeline_lock(pipeline_id):
                if pipeline.stage is PipelineStage.INGESTED:
                    pipeline.package()
                    pipeline.match(body.suppliers)
                    pipeline.dispatch(body.suppliers)
                if body.replies and pipeline.stage in {
                    PipelineStage.MATCHED,
                    PipelineStage.DISPATCHED,
                }:
                    if pipeline.stage is PipelineStage.MATCHED:
                        pipeline.dispatch(body.suppliers)
                    replies = [
                        ReplyInput(request_id=r.request_id, text_export=r.text_export)
                        for r in body.replies
                    ]
                    pipeline.ingest_replies(replies)
                    pipeline.reconcile()
                    # P2b: manual overrides survive re-reconciliation — re-apply
                    # the tender's active override rows BEFORE the gate so the T07
                    # compliance rules judge the LV the reviewer actually confirmed
                    # (routes_positions.py wiring contract).
                    pipeline.apply_position_overrides(
                        _active_overrides(
                            session, org_id, _tender_uuid(session, store[pipeline.pipeline_id][2])
                        )
                    )
                    # gate=False pauses at RECONCILED so the review flow can fill
                    # unpriced positions from confirmed vault records first; the
                    # gate then runs on the filled LV (the reconciled branch below).
                    if body.gate:
                        pipeline.run_compliance_gate()
                elif pipeline.stage is PipelineStage.RECONCILED and body.gate:
                    # P2b: same contract — the gate re-runs on the override-adjusted
                    # LV after review (fills + overrides), never the raw reconcile.
                    pipeline.apply_position_overrides(
                        _active_overrides(
                            session, org_id, _tender_uuid(session, store[pipeline.pipeline_id][2])
                        )
                    )
                    pipeline.run_compliance_gate()
                elif pipeline.stage is PipelineStage.REPLIES_INGESTED:
                    # Resume path (brick fix 2026-12-20): ingest_replies
                    # transitions to REPLIES_INGESTED *before* reconcile
                    # runs; any failure there (bad override row, DB hiccup)
                    # used to strand the stage with NO branch able to
                    # advance it — permanently bricked tender. Retrying /run
                    # now re-reconciles from the ingested quotes.
                    pipeline.reconcile()
                    pipeline.apply_position_overrides(
                        _active_overrides(
                            session, org_id, _tender_uuid(session, store[pipeline.pipeline_id][2])
                        )
                    )
                    if body.gate:
                        pipeline.run_compliance_gate()
                elif pipeline.stage is PipelineStage.PACKAGED and body.suppliers:
                    # Resume path (brick fix 2026-12-20): a failure inside
                    # match()/dispatch() after package() used to leave
                    # PACKAGED unreachable (no branch) — retry /run with
                    # the supplier list now re-drives match+dispatch.
                    pipeline.match(body.suppliers)
                    pipeline.dispatch(body.suppliers)
        except SourceParseError as exc:
            # A pasted reply that is not a recognized Angebotsformat (a
            # Docling export without its source headers) is USER INPUT, not a
            # server fault — typed 422, never a 500. Stress test 2026-12-20:
            # arbitrary pasted reply text surfaced here as a 500.
            raise HTTPException(
                status_code=422,
                detail=(f"Die Antwort ist kein erkanntes Angebotsformat (Docling-Export): {exc}"),
            ) from exc
        except Exception as exc:
            raise _http_error(exc) from exc
        dispatched = body.suppliers and not body.replies
        phase = "dispatch" if dispatched else ("reconcile+gate" if body.gate else "reconcile")
        _persist_run_update(store[pipeline.pipeline_id][2], org_id, pipeline)
        _mirror_ledger_to_audit(org_id)
        _append_audit(
            org_id,
            task_id="T04" if dispatched else "T07",
            summary=(
                f"pipeline {pipeline.pipeline_id} advanced ({phase}) -> {pipeline.stage.value}"
            ),
            event="progress",
        )
        # M2: push lifecycle events - only for transitions that actually ran
        # and persisted (a failed transition raises above and never emits).
        try:
            dispatch_ran = bool(body.suppliers) and stage_before in {
                PipelineStage.INGESTED,
                PipelineStage.MATCHED,
            }
            replies_ran = bool(body.replies) and stage_before in {
                PipelineStage.MATCHED,
                PipelineStage.DISPATCHED,
            }
            gate_ran = bool(body.gate) and (replies_ran or stage_before is PipelineStage.RECONCILED)
            if dispatch_ran:
                _emit_webhook(
                    org_id,
                    "pipeline.dispatched",
                    pipeline.pipeline_id,
                    {"request_count": len(pipeline.requests)},
                )
            if replies_ran:
                _emit_webhook(
                    org_id,
                    "pipeline.replies_ingested",
                    pipeline.pipeline_id,
                    {"quote_count": len(pipeline.quotes)},
                )
                _emit_webhook(
                    org_id,
                    "pipeline.reconciled",
                    pipeline.pipeline_id,
                    {"unpriced_count": len(pipeline.unpriced_ids or [])},
                )
            if gate_ran and pipeline.stage in {
                PipelineStage.COMPLIANCE_CHECKED,
                PipelineStage.HALTED,
            }:
                gate_event = (
                    "pipeline.gate_passed"
                    if pipeline.stage is PipelineStage.COMPLIANCE_CHECKED
                    else "pipeline.gate_halted"
                )
                _emit_webhook(
                    org_id, gate_event, pipeline.pipeline_id, {"stage": pipeline.stage.value}
                )
        except Exception:  # noqa: BLE001 - belt-and-braces, emit swallows internally
            _LOG.exception("webhook emit failed for pipeline %s", pipeline.pipeline_id)
        return _status(pipeline)

    @app.get("/api/v1/pipelines/{pipeline_id}/status", response_model=PipelineStatusResponse)
    def pipeline_status(
        pipeline_id: str,
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> PipelineStatusResponse:
        return _status(_get_pipeline(pipeline_id, org_id))

    @app.get("/api/v1/pipelines/{pipeline_id}/priced-lv", response_model=PricedLVResponse)
    def priced_lv(
        pipeline_id: str,
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> PricedLVResponse:
        pipeline = _get_pipeline(pipeline_id, org_id)
        if pipeline.priced_lv is None:
            raise HTTPException(
                status_code=409,
                detail="pipeline has not been reconciled yet",
            )
        return PricedLVResponse(
            priced_lv=pipeline.priced_lv,
            unpriced_ids=list(pipeline.unpriced_ids),
        )

    @app.get(
        "/api/v1/pipelines/{pipeline_id}/report",
        response_model=dict | None,
    )
    def compliance_report(
        pipeline_id: str,
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> dict | None:
        # C-2: tenant-scoped like every other pipeline endpoint - without the
        # org_id any authenticated user could read any org's compliance report.
        pipeline = _get_pipeline(pipeline_id, org_id)
        if pipeline.report is None:
            raise HTTPException(
                status_code=409,
                detail="compliance gate has not run yet",
            )
        return pipeline.report.model_dump(mode="json")

    @app.post("/api/v1/pipelines/{pipeline_id}/approve", response_model=PipelineStatusResponse)
    def approve(
        pipeline_id: str,
        body: ApproveRequest,
        user: Any | None = Depends(require_role("reviewer")),
        org_id: str = Depends(get_tenant_id),
    ) -> PipelineStatusResponse:
        """Human-in-the-loop: release the PricedLV for export (REVIEWER+).

        H2: the reviewer identity is the AUTHENTICATED user's email - a
        client-supplied body value is never trusted. ESTIMATOR is a 403
        (role matrix, phase B2).
        """
        pipeline = _get_pipeline(pipeline_id, org_id)
        reviewer = getattr(user, "email", None) or body.reviewer
        try:
            pipeline.confirm_human(reviewer)
        except Exception as exc:
            raise _http_error(exc) from exc
        result = _status(pipeline)
        _persist_run_update(store[pipeline.pipeline_id][2], org_id, pipeline)
        _mirror_ledger_to_audit(org_id)
        _append_audit(
            org_id,
            task_id="T08",
            summary=(
                f"{reviewer} approved pipeline {pipeline.pipeline_id} (human confirmation recorded)"
            ),
        )
        return result

    @app.post(
        "/api/v1/pipelines/{pipeline_id}/violations/{violation_id}/acknowledge",
        response_model=ViolationAckResponse,
    )
    def acknowledge_violation(
        pipeline_id: str,
        violation_id: str,
        user: Any | None = Depends(require_role("reviewer")),
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
    ) -> ViolationAckResponse:
        """Persist a WARNING acknowledgment into the compliance report (T07).

        REVIEWER+ only (role matrix, phase B2): ESTIMATOR is a 403.
        H2: the acknowledging reviewer is the AUTHENTICATED user's email - the
        endpoint takes no body value, a client-supplied identity is never
        trusted. A KO violation cannot be acknowledged away (frozen contract).
        """
        reviewer = getattr(user, "email", None)
        if not reviewer:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")
        pipeline = _get_pipeline(pipeline_id, org_id)
        report = pipeline.report
        if report is None:
            raise HTTPException(
                status_code=409,
                detail="compliance gate has not run yet",
            )
        violation = next((v for v in report.violations if v.violation_id == violation_id), None)
        if violation is None:
            raise HTTPException(
                status_code=404,
                detail=f"unknown violation {violation_id!r}",
            )
        if violation.severity is Severity.KO:
            raise HTTPException(
                status_code=409,
                detail="KO-Verstöße können nicht quittiert werden.",
            )
        # Idempotency: an already-acknowledged violation keeps its FIRST
        # acknowledger - a second call is a 409, never a silent overwrite of
        # the human audit trail.
        if violation.acknowledged_by is not None:
            raise HTTPException(status_code=409, detail="Bereits quittiert.")
        violation.acknowledged_by = reviewer
        _persist_run_update(store[pipeline.pipeline_id][2], org_id, pipeline)
        _append_audit(
            org_id,
            task_id="T07",
            summary=f"warning acknowledged: {violation_id} by {reviewer}",
            event="decision",
            role="human",
            session=session,
        )
        return ViolationAckResponse(
            id=violation.violation_id, acknowledged_by=violation.acknowledged_by
        )

    @app.post("/api/v1/pipelines/{pipeline_id}/vault-fills", response_model=VaultFillsResult)
    def vault_fills(
        pipeline_id: str,
        body: VaultFillsRequest | None = None,
        user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
    ) -> VaultFillsResult:
        """Fill unpriced positions from user-confirmed Eigenpreisen (vault bridge).

        Only legal in RECONCILED: the fills enter the PricedLV as HISTORICAL
        with ``reviewed_by`` set, the stage does not transition and the T07
        gate re-runs afterwards. The reviewer identity is the AUTHENTICATED
        user's email - a client-supplied body value is only a dev-mode
        fallback for anonymous calls.
        """
        pipeline = _get_pipeline(pipeline_id, org_id)
        reviewer = getattr(user, "email", None) or (body.reviewer if body is not None else None)
        if not reviewer:
            raise HTTPException(
                status_code=403,
                detail="vault fills need a reviewer: authenticate or pass a reviewer (dev mode)",
            )
        from datetime import date as _date

        from domains.construction.pricing_agent.bridge import vault_fills as match_vault_fills
        from domains.construction.vault.repository import VaultRepository

        assert pipeline.tender is not None, "invariant: reconcile() ran before vault fills"
        unpriced = [
            pos
            for number in pipeline.unpriced_ids
            if (pos := pipeline.tender.by_number(number)) is not None
        ]
        records = VaultRepository(session, org_id).candidates(limit=200)
        try:
            fills = match_vault_fills(
                unpriced, records, reviewed_by=reviewer, tender_date=_date.today()
            )
            applied = pipeline.apply_vault_fills(fills)
            # P2b wiring contract (routes_positions.py docstring): every fill
            # batch re-derives quote/vault prices on the rebuilt LV, so the
            # tender's active manual overrides re-apply right after it —
            # a position the reviewer overrode must never silently fall back
            # to the machine price because a fill batch ran.
            pipeline.apply_position_overrides(
                _active_overrides(
                    session, org_id, _tender_uuid(session, store[pipeline.pipeline_id][2])
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise _http_error(exc) from exc
        # Persist FIRST, then audit on the request transaction: a failed
        # persist leaves the in-memory pipeline untouched (store rehydrates
        # from DB on the next request), and the audit can never describe a
        # fill that did not survive.
        _persist_run_update(store[pipeline.pipeline_id][2], org_id, pipeline)
        _append_audit(
            org_id,
            task_id="T06",
            summary=(
                f"{reviewer} filled {len(applied)} unpriced position(s) from confirmed "
                f"vault records (pipeline {pipeline.pipeline_id})"
            ),
            session=session,
        )
        _mirror_ledger_to_audit(org_id)
        return VaultFillsResult(filled=applied, remaining_unpriced=list(pipeline.unpriced_ids))

    @app.post("/api/v1/pipelines/{pipeline_id}/export", response_class=PlainTextResponse)
    def export(
        pipeline_id: str,
        user: Any | None = Depends(require_role("reviewer")),
        org_id: str = Depends(get_tenant_id),
    ) -> PlainTextResponse:
        """Gated export: only after the gate passed AND human confirmation.

        REVIEWER+ only (role matrix, phase B2): ESTIMATOR is a 403.
        """
        pipeline = _get_pipeline(pipeline_id, org_id)
        try:
            xml = pipeline.export()
        except Exception as exc:
            raise _http_error(exc) from exc
        _persist_run_update(store[pipeline.pipeline_id][2], org_id, pipeline)
        _append_audit(
            org_id,
            task_id="T09",
            summary=(
                f"{getattr(user, 'email', None) or 'anonymous'} exported "
                f"pipeline {pipeline.pipeline_id}"
            ),
        )
        record_export()
        _mirror_ledger_to_audit(org_id)
        # M2: push pipeline.exported (AFTER the export succeeded + persisted).
        _emit_webhook(
            org_id,
            "pipeline.exported",
            pipeline.pipeline_id,
            {"title": pipeline.tender.title if pipeline.tender else None},
        )
        return PlainTextResponse(xml, media_type="application/xml")

    # -- UI contract surface (app/web/src/api/client.ts) --------------------------------

    def _suppliers_of(pipeline: Pipeline) -> list:
        matched_ids = {
            m.supplier_id for package_matches in pipeline.matches or [] for m in package_matches
        }
        return [s for s in pipeline.suppliers if s.supplier_id in matched_ids]

    @app.get("/api/v1/tenders/{tender_id}/review", response_model=ReviewBundle)
    def review(
        tender_id: str,
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> ReviewBundle:
        """GET /tenders/{tender_id}/review - the review screen payload."""
        pipeline = _get_pipeline(tender_id, org_id)
        if pipeline.priced_lv is None or pipeline.report is None:
            raise HTTPException(
                status_code=409,
                detail="pipeline has not been reconciled and gated yet",
            )
        return ReviewBundle(
            priced_lv=pipeline.priced_lv,
            report=pipeline.report,
            ungrounded_offers=_review_ungrounded_offers(pipeline),
            suppliers=_suppliers_of(pipeline),
            positions_text=_review_positions_text(pipeline),
        )

    @app.get("/api/v1/tenders/{tender_id}/preisspiegel", response_model=PreisspiegelBundle)
    def tender_preisspiegel(
        tender_id: str,
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> PreisspiegelBundle:
        """GET /tenders/{tender_id}/preisspiegel - Preisspiegel + suppliers."""
        pipeline = _get_pipeline(tender_id, org_id)
        if pipeline.preisspiegel is None:
            raise HTTPException(
                status_code=409,
                detail="pipeline has not been reconciled yet",
            )
        return PreisspiegelBundle(
            preisspiegel=pipeline.preisspiegel,
            suppliers=_suppliers_of(pipeline),
        )

    @app.get("/api/v1/ledger")
    def ledger_entries(
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> list[dict]:
        """GET /ledger - THIS org's persisted audit stream.

        Backed by ``audit_log`` (the durable, queryable version of
        tasks/ledger.jsonl) and scoped to the acting tenant: two orgs never
        see each other's entries, in dev-header mode just as under auth.
        """
        import uuid as _uuid

        from sqlalchemy import select

        from db.models import AuditLog

        try:
            org_uuid = _uuid.UUID(org_id)
        except ValueError:
            return []
        rows = []
        with sync_sf() as session:
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": str(org_id)},
            )
            found = session.scalars(
                select(AuditLog)
                .where(AuditLog.org_id == org_uuid)
                .order_by(AuditLog.created_at.asc())
            ).all()
            for row in found:
                rows.append(
                    {
                        "id": str(row.id),
                        "task_id": row.task_id,
                        "agent_id": row.agent_id,
                        "model": row.model,
                        "role": row.role.value,
                        "event": row.event.value,
                        "summary": row.summary,
                        "decisions": row.decisions or [],
                        "artifacts": row.artifacts or [],
                    }
                )
        return rows

    @app.post("/api/v1/tenders/{tender_id}/export", response_model=ExportResult)
    def tender_export(
        tender_id: str,
        body: ExportRequest,
        request: Request,
        user: Any | None = Depends(require_role("reviewer")),
        org_id: str = Depends(get_tenant_id),
    ) -> ExportResult:
        """Gated UI export: human confirmation travels in the request body.

        REVIEWER+ only (role matrix, phase B2): ESTIMATOR is a 403.
        409 when the compliance gate blocks (export_blocked), 403 when the
        pipeline state forbids export without an explicit reviewer.
        """
        pipeline = _get_pipeline(tender_id, org_id)
        approver = getattr(user, "email", None) or body.approved_by
        try:
            if pipeline.stage is PipelineStage.COMPLIANCE_CHECKED:
                pipeline.confirm_human(approver)
            xml = pipeline.export()
        except ExportBlockedError as exc:
            record_export_block()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except HumanConfirmationRequiredError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise _http_error(exc) from exc
        safe = "".join(
            c if c.isalnum() or c in "._- " else "_" for c in pipeline.tender.title
        ).strip()
        filename = f"{safe or pipeline.tender.source_document_id}.ONLV"
        if bool(getattr(request.app.state, "demo_mode", False)):
            filename = f"DEMO_{filename}"
            xml = _mark_demo_xml(xml)
        if tender_id in store:
            _persist_run_update(store[tender_id][2], org_id, pipeline)
        record_export()
        _append_audit(
            org_id,
            task_id="T09",
            summary=f"{approver} exported tender {tender_id}",
        )
        # M2: push pipeline.exported (AFTER the export succeeded + persisted).
        _emit_webhook(org_id, "pipeline.exported", tender_id, {"filename": filename})
        return ExportResult(
            filename=filename,
            content=xml,
            report=pipeline.report,
        )

    @app.post("/api/v1/tenders/{tender_id}/export/gaeb", response_model=ExportResult)
    def tender_export_gaeb(
        tender_id: str,
        body: ExportRequest,
        request: Request,
        user: Any | None = Depends(require_role("reviewer")),
        org_id: str = Depends(get_tenant_id),
    ) -> ExportResult:
        """Gated GAEB DA86 export: identical gate to the .ONLV export.

        Behind the ``gaeb_export`` feature flag (flag off -> 404, the same
        dark-launch pattern as billing/white_label). REVIEWER+ only (role
        matrix, phase B2): ESTIMATOR is a 403. 409 when the compliance gate
        blocks (export_blocked), 403 without an explicit reviewer - the SAME
        T09/T08 pipeline gate as the .ONLV path runs here first, then the
        DA86 serializer's own self-gate re-checks the ComplianceReport
        (defense in depth) before any XML is returned.
        """
        if not request.app.state.flags.is_enabled("gaeb_export", org_id=org_id):
            raise HTTPException(status_code=404, detail="GAEB-Export deaktiviert.")
        pipeline = _get_pipeline(tender_id, org_id)
        approver = getattr(user, "email", None) or body.approved_by
        try:
            if pipeline.stage is PipelineStage.COMPLIANCE_CHECKED:
                pipeline.confirm_human(approver)
            # The orchestrator gate runs IDENTICALLY to the .ONLV export:
            # 409 while export_blocked, 403 without human confirmation. Its
            # T08 round-trip/price verification is the payload-agnostic
            # proof the priced data is exportable; the DA86 below is a
            # projection of the same verified tender + PricedLV.
            pipeline.export()
        except ExportBlockedError as exc:
            record_export_block()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except HumanConfirmationRequiredError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise _http_error(exc) from exc
        from domains.construction.export_gaeb import (
            ExportGateNotPassedError,
            export_gaeb,
        )
        from domains.construction.export_gaeb import (
            verify_export as verify_gaeb_export,
        )

        try:
            gaeb_xml = export_gaeb(
                pipeline.tender,
                priced_lv=pipeline.priced_lv,
                export_report=pipeline.report,
            )
        except ExportGateNotPassedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            raise _http_error(exc) from exc
        assert pipeline.tender is not None
        violations = verify_gaeb_export(gaeb_xml, pipeline.tender, pipeline.priced_lv)
        if violations:
            raise HTTPException(
                status_code=409,
                detail=f"GAEB export verification failed: {violations[0].message}",
            )
        safe = "".join(
            c if c.isalnum() or c in "._- " else "_" for c in pipeline.tender.title
        ).strip()
        filename = f"{safe or pipeline.tender.source_document_id}.X86"
        if bool(getattr(request.app.state, "demo_mode", False)):
            filename = f"DEMO_{filename}"
            gaeb_xml = _mark_demo_xml(gaeb_xml)
        if tender_id in store:
            _persist_run_update(store[tender_id][2], org_id, pipeline)
        record_export()
        _append_audit(
            org_id,
            task_id="T09",
            summary=f"{approver} exported tender {tender_id} (GAEB DA86)",
        )
        # M2: push pipeline.exported (AFTER the GAEB export succeeded).
        _emit_webhook(
            org_id, "pipeline.exported", tender_id, {"filename": filename, "format": "gaeb-d86"}
        )
        return ExportResult(
            filename=filename,
            content=gaeb_xml,
            report=pipeline.report,
        )

    @app.delete("/api/v1/orgs/{org_id}", status_code=204)
    def delete_org(
        org_id: str,
        user: Any | None = Depends(auth_guard),
    ) -> None:
        """GDPR right-to-erasure: an authenticated OWNER deletes own org.

        - anonymous callers are ALWAYS a 401 (dev mode included): erasure is
          never an unauthenticated operation;
        - non-owner roles and cross-org ids are 403;
        - the ``organizations`` row is deleted with the ``app.tenant_id`` GUC
          set so even a NON-OWNER database role can feed the ON DELETE
          CASCADE that wipes every child row (H1 regression).
        """
        import uuid as _uuid

        from sqlalchemy import delete as _sa_delete

        from db.models import Organization

        if user is None:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")
        role = getattr(getattr(user, "role", None), "value", None)
        if role != "admin":
            raise HTTPException(
                status_code=403,
                detail="Nur Owner dürfen ihre Organisation löschen.",
            )
        try:
            org_uuid = _uuid.UUID(str(org_id))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="org id must be a UUID") from exc
        if str(getattr(user, "org_id", "")) != str(org_uuid):
            raise HTTPException(
                status_code=403,
                detail=f"Zugriff auf Organisation {org_id} verweigert.",
            )
        with sync_sf() as session:
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": str(org_uuid)},
            )
            result = session.execute(_sa_delete(Organization).where(Organization.id == org_uuid))
            if not result.rowcount:
                session.rollback()
                raise HTTPException(
                    status_code=404,
                    detail=f"Organisation {org_id!r} nicht gefunden",
                )
            session.commit()

    from core.flags import FlagService

    app.state.flags = FlagService(session_factory=sync_sf)
    app.state.demo_mode = bool(demo_mode)
    app.state.demo_seed = _seed_demo_org if demo_mode else None
    # M2: webhook emitter closure (sync session factory + demo flag bound).
    app.state.webhook_emit = _emit_webhook
    app.include_router(features_router)
    app.include_router(analytics_router)
    app.include_router(business_router)
    from .routes_billing import router as billing_router

    app.include_router(billing_router)
    from .routes_integrations import router as integrations_router

    app.include_router(integrations_router)
    from .routes_branding import router as branding_router

    app.include_router(branding_router)
    from .routes_api_keys import create_api_keys_router

    app.include_router(create_api_keys_router(append_audit=_append_audit))
    from .routes_webhooks import create_webhooks_router

    app.include_router(create_webhooks_router(append_audit=_append_audit))

    # -- operational health (reliability 2026-12-20) -------------------------
    # The compose healthcheck used to hit /openapi.json — an app with a dead
    # DB still passed it. Liveness = process serves HTTP; readiness = the
    # database actually answers with the migrated schema.
    @app.get("/health")
    def health() -> dict:
        """Liveness probe: cheap, no dependency checks (keep it that way)."""
        return {"status": "ok"}

    @app.get("/ready")
    def ready():
        """Readiness probe: DB round-trip + migrations applied.

        Load balancers and Docker healthchecks MUST use this one: an
        instance whose DB is unreachable serves 503 here and must stop
        receiving traffic (it cannot serve any tenant request anyway).
        """
        from fastapi.responses import JSONResponse

        try:
            with sync_sf() as session:
                session.execute(text("SELECT 1"))
                # pipelines exists only after the migrate step ran — this
                # catches an unmigrated (boot-racing) database.
                session.execute(text("SELECT 1 FROM pipelines LIMIT 1"))
        except Exception:  # noqa: BLE001 - any failure = not ready
            _LOG.exception("readiness probe failed")
            return JSONResponse(status_code=503, content={"status": "unready"})
        return JSONResponse(status_code=200, content={"status": "ready"})

    setup_metrics(app)
    setup_security(app)
    app.add_middleware(CsrfOriginMiddleware)
    return app
