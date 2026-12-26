"""Generic async repository (CRUD per model) with mandatory org_id scoping.

The tenant boundary is enforced HERE (belt) and by Supabase RLS (suspenders).
Every read/write on a tenant model requires ``org_id``; a caller that omits it
gets a hard ``ValueError`` instead of silently leaking another tenant's rows.
"""

from __future__ import annotations

import uuid
from typing import Any, Generic, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.base import Base

M = TypeVar("M", bound=Base)

#: Columns a caller may never reassign through ``update``. ``org_id`` is the
#: tenant boundary - a row can never move to another tenant; ``id`` is the PK.
_IMMUTABLE_COLUMNS = frozenset({"id", "org_id"})


class Repository(Generic[M]):
    """CRUD for one model, always org-scoped when the model has ``org_id``."""

    def __init__(self, model: type[M], session: AsyncSession) -> None:
        self.model = model
        self.session = session

    # -- helpers -------------------------------------------------------------

    @property
    def _is_tenant_model(self) -> bool:
        return "org_id" in self.model.__table__.columns

    def _org_arg(self, org_id: uuid.UUID | None) -> uuid.UUID:
        if org_id is None:
            raise ValueError(f"{self.model.__name__} is tenant-scoped: org_id is required")
        return org_id

    def _scope(self, stmt: Any, org_id: uuid.UUID | None) -> Any:
        if not self._is_tenant_model:
            return stmt
        return stmt.where(self.model.__table__.c.org_id == self._org_arg(org_id))

    # -- CRUD ----------------------------------------------------------------

    async def create(self, obj: M) -> M:
        self.session.add(obj)
        await self.session.flush()
        return obj

    async def get(self, obj_id: uuid.UUID, org_id: uuid.UUID | None = None) -> M | None:
        stmt = select(self.model).where(self.model.__table__.c.id == obj_id)
        stmt = self._scope(stmt, org_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by(
        self,
        org_id: uuid.UUID | None,
        *,
        key: str,
        value: Any,
        extra: dict[str, Any] | None = None,
    ) -> M | None:
        """Fetch one row by a unique column, always org-scoped."""
        column = self.model.__table__.c[key]
        stmt = select(self.model).where(column == value)
        stmt = self._scope(stmt, org_id)
        for extra_key, extra_value in (extra or {}).items():
            stmt = stmt.where(self.model.__table__.c[extra_key] == extra_value)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list(
        self,
        org_id: uuid.UUID | None,
        *,
        limit: int = 100,
        offset: int = 0,
        order_by: str | None = None,
        descending: bool = True,
        **filters: Any,
    ) -> list[M]:
        stmt = select(self.model)
        stmt = self._scope(stmt, org_id)
        for column_name, value in filters.items():
            if value is not None:
                stmt = stmt.where(self.model.__table__.c[column_name] == value)
        order_col = self.model.__table__.c[order_by] if order_by else None
        if order_col is not None:
            stmt = stmt.order_by(order_col.desc() if descending else order_col.asc())
        stmt = stmt.limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def count(self, org_id: uuid.UUID | None, **filters: Any) -> int:
        stmt = select(func.count()).select_from(self.model)
        stmt = self._scope(stmt, org_id)
        for column_name, value in filters.items():
            if value is not None:
                stmt = stmt.where(self.model.__table__.c[column_name] == value)
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def update(
        self,
        obj_id: uuid.UUID,
        org_id: uuid.UUID | None,
        **values: Any,
    ) -> M | None:
        """Update a row, refusing to mutate the tenant boundary or the PK."""
        immutable = {key for key in values if key in _IMMUTABLE_COLUMNS}
        if immutable:
            raise ValueError(
                f"cannot update immutable columns on {self.model.__name__}: {sorted(immutable)}"
            )
        obj = await self.get(obj_id, org_id=org_id)
        if obj is None:
            return None
        for field, value in values.items():
            setattr(obj, field, value)
        await self.session.flush()
        return obj

    async def delete(self, obj_id: uuid.UUID, org_id: uuid.UUID | None) -> bool:
        obj = await self.get(obj_id, org_id=org_id)
        if obj is None:
            return False
        await self.session.delete(obj)
        await self.session.flush()
        return True


__all__ = ["Repository"]
