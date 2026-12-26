"""Domain-Knowledge-Agent curated tables (ARCHITECTURE_v3.1 D2, WS-1).

``regulations`` and ``regulation_classes`` are GLOBAL curated reference data
(like ``tender_notices``): the domain knowledge of the disposal/recycling
domain (EBV classes, obsolete pre-EBV Z-classes) is curated centrally, not
per tenant. ``facilities`` (Anlagen: recycling centers, landfills, thermal
treatment) ARE tenant data — every org geocodes and maintains its own
facility register (D10) — so they carry ``org_id``.

The seed lives in ``domains/construction/domain_knowledge/seed.py``; these
tables are its durable persistence (minimal seed only per D2 — the full
research ingestion is a later workstream).
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import Date, Float, String
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, OrgScopedMixin, StringArrayType, TimestampMixin


class Regulation(Base, TimestampMixin):
    """A regulation/standard in force for a class system (D2: regulations)."""

    __tablename__ = "regulations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    system: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    ref: Mapped[str] = mapped_column(String(128), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    market: Mapped[str] = mapped_column(
        String(16), nullable=False, default="at", server_default="at"
    )

    def __repr__(self) -> str:
        return f"<Regulation {self.system}/{self.ref} from {self.effective_from}>"


class RegulationClass(Base, TimestampMixin):
    """One class inside a system, with its validity window (D2: classes).

    ``obsolete_from`` is the obsolescence column the hard-veto logic reads:
    a record whose derived class is obsolete at the tender date gets a HARD
    flag (P5 — hard vetoes beat scores).
    """

    __tablename__ = "regulation_classes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    system: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    obsolete_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    market: Mapped[str] = mapped_column(
        String(16), nullable=False, default="at", server_default="at"
    )

    def __repr__(self) -> str:
        return f"<RegulationClass {self.system}:{self.code}>"


class Facility(Base, OrgScopedMixin, TimestampMixin):
    """An Anlage (disposal facility) with its accepted classes (D2/D10)."""

    __tablename__ = "facilities"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    classes: Mapped[list[str]] = mapped_column(StringArrayType, default=list, nullable=False)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)

    def __repr__(self) -> str:
        return f"<Facility {self.type} {self.lat},{self.lon}>"


__all__ = ["Facility", "Regulation", "RegulationClass"]
