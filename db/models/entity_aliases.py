"""EntityAlias - a raw company name as observed in a source record.

The input to entity resolution: every company name encountered during
ingestion (winner names, authority names, supplier names) creates an alias row
with ``entity_id`` NULL. The resolution pipeline
(``core/osint/resolver_pipeline.py``) matches aliases to ``Entity`` records
and back-fills ``entity_id`` + ``resolution_method`` + ``confidence``.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Float, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, TimestampMixin
from db.models.enums import ResolutionMethod, enum_column


class EntityAlias(Base, TimestampMixin):
    """One raw company-name occurrence plus its resolution state."""

    __tablename__ = "entity_aliases"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    raw_name: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    # NULL = unresolved; back-filled by the resolution pipeline.
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("entities.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    source_record_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    resolution_method: Mapped[ResolutionMethod] = mapped_column(
        enum_column(ResolutionMethod),
        default=ResolutionMethod.UNRESOLVED,
        nullable=False,
    )
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    # NULL = public/global; set when an org claims or saves the alias.
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    def __repr__(self) -> str:
        return (
            f"<EntityAlias {self.raw_name!r} -> "
            f"entity={self.entity_id} method={self.resolution_method.value}>"
        )
