"""Supplier CRUD request/response models.

``spec/contracts/supplier.py`` is the source of truth for field shapes; the
input model drops the server-owned fields (``supplier_id``, ``source``) and
mirrors every validation the frozen contract enforces (email pattern, UID
pattern, length bounds, default values) - never looser.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from spec.contracts.packaging import Trade
from spec.contracts.supplier import EMAIL_PATTERN, Supplier


class SupplierInput(BaseModel):
    """Body of POST/PUT /api/v1/suppliers: the Supplier fields the client owns.

    ``supplier_id`` and ``source`` are server-managed and rejected with 422
    (``extra="forbid"``); the server sets ``supplier_id`` and ``source="manual"``.
    """

    model_config = {"extra": "forbid"}

    name: str = Field(..., min_length=1, max_length=200)
    email: str | None = Field(
        None, pattern=EMAIL_PATTERN, max_length=254, description="Primary outreach address"
    )
    contact_person: str | None = Field(None, max_length=120)
    phone: str | None = Field(None, max_length=40)

    uid_number: str | None = Field(
        None,
        pattern=r"^ATU\d{8}$",
        description="Austrian UID (VAT) number, format ATU########",
    )
    firmenbuchnummer: str | None = Field(
        None, max_length=20, description="Austrian Firmenbuch number, e.g. FN 123456a"
    )

    trades: list[Trade] = Field(default_factory=list, description="Gewerke this supplier can bid")
    postal_code: str | None = Field(None, max_length=10)
    city: str | None = Field(None, max_length=120)
    country: str = Field("AT", pattern=r"^[A-Z]{2}$")
    languages: list[str] = Field(default_factory=lambda: ["de"])

    active: bool = True
    notes: str | None = Field(None, max_length=4000)

    @field_validator("uid_number", mode="before")
    @classmethod
    def _upper_uid(cls, v: str | None) -> str | None:
        # Mirrors Supplier._upper_uid: normalise case BEFORE the pattern runs,
        # so "atu12345678" and "ATU 12345678" both dedupe against "ATU12345678".
        return v.upper().replace(" ", "") if isinstance(v, str) else v


class SupplierCreated(BaseModel):
    """Response of POST /api/v1/suppliers (201)."""

    supplier: Supplier


class SuppliersListResponse(BaseModel):
    """Response of GET /api/v1/suppliers."""

    suppliers: list[Supplier] = Field(default_factory=list)
