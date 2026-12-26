"""In-memory supplier repository with CRUD operations.

All mutations go through this repository.  The store is deliberately
in-memory for v0; a persistence layer can be added later without changing
the public API.
"""

from __future__ import annotations

from spec.contracts.supplier import Supplier


class SupplierNotFoundError(Exception):
    """Raised when a supplier_id is not found in the repository."""


class DuplicateSupplierError(Exception):
    """Raised when trying to create a supplier with an existing id."""


class SupplierRepository:
    """In-memory CRUD store for Supplier records."""

    def __init__(self) -> None:
        self._store: dict[str, Supplier] = {}

    def create(self, supplier: Supplier) -> Supplier:
        """Insert a new supplier.  Raises DuplicateSupplierError on id collision."""
        if supplier.supplier_id in self._store:
            raise DuplicateSupplierError(f"supplier {supplier.supplier_id} already exists")
        self._store[supplier.supplier_id] = supplier
        return supplier

    def get(self, supplier_id: str) -> Supplier:
        """Return a supplier by id.  Raises SupplierNotFoundError if missing."""
        try:
            return self._store[supplier_id]
        except KeyError as exc:
            raise SupplierNotFoundError(f"supplier {supplier_id} not found") from exc

    def update(self, supplier: Supplier) -> Supplier:
        """Replace an existing supplier.  Raises SupplierNotFoundError if missing."""
        if supplier.supplier_id not in self._store:
            raise SupplierNotFoundError(f"supplier {supplier.supplier_id} not found")
        self._store[supplier.supplier_id] = supplier
        return supplier

    def delete(self, supplier_id: str) -> None:
        """Remove a supplier by id.  Raises SupplierNotFoundError if missing."""
        if supplier_id not in self._store:
            raise SupplierNotFoundError(f"supplier {supplier_id} not found")
        del self._store[supplier_id]

    def list_all(self) -> list[Supplier]:
        """Return all suppliers (unordered)."""
        return list(self._store.values())

    def list_active(self) -> list[Supplier]:
        """Return only active suppliers."""
        return [s for s in self._store.values() if s.active]

    def list_contactable(self) -> list[Supplier]:
        """Return active suppliers with an email address."""
        return [s for s in self._store.values() if s.is_contactable]

    def find_by_trade(self, trade: str) -> list[Supplier]:
        """Return active, contactable suppliers that carry the given trade."""
        return [
            s
            for s in self._store.values()
            if s.is_contactable and trade in [t.value for t in s.trades]
        ]

    def count(self) -> int:
        return len(self._store)


__all__ = [
    "DuplicateSupplierError",
    "SupplierNotFoundError",
    "SupplierRepository",
]
