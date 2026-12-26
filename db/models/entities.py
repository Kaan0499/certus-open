"""Entity - the resolved company identity at the core of the OSINT layer.

Every company that appears in public procurement records (winner, authority,
supplier) is resolved to ONE ``Entity`` record. Raw observed spellings live in
``entity_aliases``; this table holds the canonical "true" name plus every
variant seen, so downstream intelligence (awards, profiles, market stats)
joins on a single stable key.

Global/public table (like ``tender_notices``): procurement intelligence is not
tenant data. RLS policy in migration 0003 mirrors the notice policy.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Float, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, JsonType, StringArrayType, TimestampMixin, UpdatedAtMixin
from db.models.enums import EntityType, enum_column
from spec.contracts.base import utc_now


class Entity(Base, TimestampMixin, UpdatedAtMixin):
    """One resolved company/organization identity."""

    __tablename__ = "entities"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    canonical_name: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    name_variants: Mapped[list] = mapped_column(StringArrayType, default=list, nullable=False)
    entity_type: Mapped[EntityType] = mapped_column(
        enum_column(EntityType), default=EntityType.UNKNOWN, nullable=False, index=True
    )
    country: Mapped[str] = mapped_column(String(2), default="AT", nullable=False)
    # Firmenbuch number if found in public registry data (nullable - requires
    # the Firmenbuch integration that is future work).
    registry_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    website: Mapped[str | None] = mapped_column(String(500), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)
    # NOTE: the Python attribute is ``metadata_`` because ``metadata`` is
    # reserved by SQLAlchemy's DeclarativeBase; the DB column is "metadata".
    metadata_: Mapped[dict | None] = mapped_column("metadata", JsonType, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    # NULL = public/global; set when an org claims or saves the entity.
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    def __repr__(self) -> str:
        return f"<Entity {self.canonical_name!r} type={self.entity_type.value}>"
