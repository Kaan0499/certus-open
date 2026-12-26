"""Supplier CRUD router (T03 repository behind the UI contract, DB-backed).

    from app.api.routes_suppliers import create_suppliers_router
    app.include_router(create_suppliers_router())

Every request resolves the acting org via ``get_tenant_id`` (dev header stub,
authenticated membership in production) and serves the org-scoped supplier
directory from Postgres through ``db.models.Supplier``. The frozen
``spec.contracts.supplier.Supplier`` stays the wire format: its full payload
is round-tripped losslessly through the ``data`` JSONB column while the
relational columns carry the query/dedup fields. Duplicate detection is the
business rule on top of storage: a supplier with the same UID number or the
same name+email pair is rejected with 409.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Supplier as SupplierRow
from domains.construction.supplier_match.repository import (
    DuplicateSupplierError,
)
from spec.contracts.base import new_id
from spec.contracts.supplier import Supplier as SupplierContract
from spec.contracts.supplier import SupplierSource

from .deps import get_session, get_tenant_id
from .schemas_suppliers import SupplierCreated, SupplierInput, SuppliersListResponse
from .security import require_role


def _contracts(session: Session, org_id: str) -> list[SupplierContract]:
    """Every supplier contract for this org (lossless from ``data``)."""
    rows = session.scalars(select(SupplierRow).where(SupplierRow.org_id == org_id)).all()
    return [SupplierContract.model_validate(row.data) for row in rows]


def _row_of(session: Session, org_id: str, supplier_id: str) -> SupplierRow | None:
    return session.scalar(
        select(SupplierRow).where(
            SupplierRow.org_id == org_id,
            SupplierRow.id == supplier_id,
        )
    )


def _ensure_unique(
    session: Session,
    org_id: str,
    body: SupplierInput,
    *,
    exclude_id: str | None = None,
) -> None:
    """Reject a duplicate supplier before it reaches storage.

    The business duplicate rule is same UID number or same name+email pair.
    """
    for existing in _contracts(session, org_id):
        if exclude_id is not None and existing.supplier_id == exclude_id:
            continue
        if body.uid_number and existing.uid_number and existing.uid_number == body.uid_number:
            raise DuplicateSupplierError(
                f"Lieferant {body.name!r}: UID-Nummer {body.uid_number} existiert bereits"
            )
        if (
            body.email
            and existing.email
            and existing.email.lower() == body.email.lower()
            and existing.name == body.name
        ):
            raise DuplicateSupplierError(
                f"Lieferant {body.name!r} mit E-Mail {body.email!r} existiert bereits"
            )


def _persist(
    session: Session,
    org_id: str,
    contract: SupplierContract,
) -> SupplierRow:
    """Upsert one org-scoped supplier row from its contract."""
    row = _row_of(session, org_id, contract.supplier_id)
    if row is None:
        # Auto-create ephemeral org if missing (matches upload endpoint
        # pattern — the default org_id from get_tenant_id is random, so
        # the FK would fail without this).
        import uuid as _uuid

        from db.models import Organization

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
        row = SupplierRow(id=contract.supplier_id, org_id=org_id)
        session.add(row)
    row.name = contract.name
    row.contact_email = contract.email
    row.phone = contract.phone
    row.trades = [t.value for t in contract.trades]
    row.is_active = contract.active
    row.data = contract.model_dump(mode="json")
    session.flush()
    return row


def create_suppliers_router() -> APIRouter:
    """Build the supplier CRUD router (org-scoped per request)."""
    router = APIRouter(prefix="/api/v1/suppliers", tags=["suppliers"])

    @router.get("", response_model=SuppliersListResponse)
    def list_suppliers(
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> SuppliersListResponse:
        """GET /api/v1/suppliers - this org's suppliers, sorted by name."""
        ordered = sorted(
            _contracts(session, org_id),
            key=lambda s: (s.name.lower(), s.supplier_id),
        )
        return SuppliersListResponse(suppliers=ordered)

    @router.post("", response_model=SupplierCreated, status_code=201)
    def create_supplier(
        body: SupplierInput,
        _user: object | None = Depends(require_role("reviewer")),
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> SupplierCreated:
        """POST /api/v1/suppliers - server assigns id and source="manual".

        REVIEWER+ only (role matrix, phase B2): ESTIMATOR is a 403.
        """
        try:
            _ensure_unique(session, org_id, body)
            supplier_id = new_id("sup")
            contract = SupplierContract(
                supplier_id=supplier_id,
                source=SupplierSource.MANUAL,
                **body.model_dump(),
            )
            _persist(session, org_id, contract)
        except DuplicateSupplierError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return SupplierCreated(supplier=contract)

    @router.put("/{supplier_id}", response_model=SupplierCreated)
    def update_supplier(
        supplier_id: str,
        body: SupplierInput,
        _user: object | None = Depends(require_role("reviewer")),
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> SupplierCreated:
        """PUT /api/v1/suppliers/{id} - full replace, identity preserved.

        REVIEWER+ only (role matrix, phase B2).
        """
        try:
            _ensure_unique(session, org_id, body, exclude_id=supplier_id)
        except DuplicateSupplierError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        row = _row_of(session, org_id, supplier_id)
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"Lieferant {supplier_id!r} nicht gefunden",
            )
        previous = SupplierContract.model_validate(row.data)
        contract = SupplierContract(
            supplier_id=previous.supplier_id,
            source=previous.source,
            **body.model_dump(),
        )
        _persist(session, org_id, contract)
        return SupplierCreated(supplier=contract)

    @router.delete("/{supplier_id}", status_code=204)
    def delete_supplier(
        supplier_id: str,
        _user: object | None = Depends(require_role("reviewer")),
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> None:
        """DELETE /api/v1/suppliers/{id} - 204 on success, 404 on unknown.

        REVIEWER+ only (role matrix, phase B2).
        """
        row = _row_of(session, org_id, supplier_id)
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"Lieferant {supplier_id!r} nicht gefunden",
            )
        session.delete(row)

    return router
