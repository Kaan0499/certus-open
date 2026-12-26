"""Supplier - mirrors spec/contracts/supplier.py Supplier (persistable subset)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Float, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import (
    Base,
    JsonType,
    OrgScopedMixin,
    StringArrayType,
    TimestampMixin,
    UpdatedAtMixin,
)
from spec.contracts.base import new_id

if TYPE_CHECKING:
    from db.models.organization import Organization
    from db.models.price_request import PriceRequest
    from db.models.supplier_quote import SupplierQuote


class Supplier(Base, OrgScopedMixin, TimestampMixin, UpdatedAtMixin):
    """Supplier directory row.

    ``id`` is a stable string id (``sup_`` prefix) so the external supplier
    id format is preserved across the consolidation.
    """

    __tablename__ = "suppliers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("sup"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    contact_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    trades: Mapped[list[str]] = mapped_column(StringArrayType, default=list, nullable=False)
    past_responsiveness: Mapped[float | None] = mapped_column(Float, nullable=True)
    past_price_competitiveness: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    #: Full frozen-contract payload (``Supplier.model_dump(mode="json")``) so
    #: the API layer round-trips losslessly; relational columns above carry
    #: the query/dedup fields (name, contact_email, trades, is_active).
    data: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)

    organization: Mapped[Organization] = relationship(back_populates="suppliers")
    price_requests: Mapped[list[PriceRequest]] = relationship(back_populates="supplier")
    quotes: Mapped[list[SupplierQuote]] = relationship(back_populates="supplier")

    @property
    def is_contactable(self) -> bool:
        """Computed: T04 must not dispatch to an uncontactable supplier."""
        return bool(self.is_active and self.contact_email)

    def __repr__(self) -> str:
        return f"<Supplier {self.name!r} org={self.org_id}>"
