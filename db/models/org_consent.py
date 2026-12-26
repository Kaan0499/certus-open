"""OrgConsent - the org-level data-sharing consent (Skills-Karten).

The per-artifact consent (``dataset_artifacts``) gates ONE uploaded file.
The org consent is the CLIENT-level Einwilligung: it records that the
organisation agreed to contribute price data to the anonymized per-trade
knowledge cards ("Skills-Karten", consent template) for a
bounded set of Gewerke. It is the per-trade data-sharing setting for the
whole tenant - grant, scope and revocation all live on this one row.

Lifecycle: one row per (org, kind). ``status`` moves granted -> revoked
(re-grant re-activates the same row). Every API mutation writes an
audit_log entry (P2 - belegt und prüfen); the builder only ever reads
``status='granted'`` rows, so a revoked org drops out of the next card
rebuild - no further processing of that org's data (consent §6).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, OrgScopedMixin, StringArrayType, TimestampMixin
from db.models.enums import ConsentStatus, enum_column
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    from db.models.organization import Organization

#: The only consent kind today (extensible: more sharing kinds later).
CONSENT_KIND_SKILLS_CARDS = "skills_cards"


class OrgConsent(Base, OrgScopedMixin, TimestampMixin):
    """One org-level data-sharing consent row (kind-scoped, lifecycle-managed)."""

    __tablename__ = "org_consents"
    __table_args__ = (UniqueConstraint("org_id", "kind", name="uq_org_consents_org_kind"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[ConsentStatus] = mapped_column(
        enum_column(ConsentStatus), default=ConsentStatus.GRANTED, nullable=False, index=True
    )
    #: Canonical Trade enum values this org consented to share (e.g.
    #: ["Erdarbeiten"]). An empty list is an empty consent - nothing shared.
    scope_trades: Mapped[list[str]] = mapped_column(StringArrayType, default=list, nullable=False)
    obtained_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(nullable=True)
    #: Reference to the signed Einwilligung (e.g. the outreach template id
    #: customer files) - the consent is a document, not just a flag.
    consent_doc_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    organization: Mapped[Organization] = relationship(back_populates="org_consents")

    @property
    def is_active(self) -> bool:
        """A granted consent that has not been revoked."""
        return self.status is ConsentStatus.GRANTED

    def __repr__(self) -> str:
        return f"<OrgConsent {self.kind} status={self.status.value} trades={self.scope_trades}>"


__all__ = ["CONSENT_KIND_SKILLS_CARDS", "OrgConsent"]
