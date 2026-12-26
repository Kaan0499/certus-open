"""Webhook - per-tenant outbound event endpoints (M2).

One row per registered endpoint of an org. When the pipeline reaches a
lifecycle stage (``core.webhooks.EVENT_TYPES``) Certus POSTs a signed JSON
envelope to every enabled endpoint whose event filter matches (an empty
``events`` list subscribes to ALL events).

The ``secret`` is stored PLAINTEXT because Certus signs WITH it
(HMAC-SHA256 over the exact body -> ``X-Certus-Signature``); it is shown to
the caller EXACTLY ONCE at creation and never returned by list/update
endpoints (same discipline as ApiKey's one-time key, mirrored storage
direction). Delivery stats (``last_delivered_at``/``last_status``/
``last_error``/``delivery_count``) are best-effort bookkeeping maintained by
``core.webhooks.emit``; ``delivery_count`` counts delivery ATTEMPTS.
Org isolation via OrgScopedMixin (repository filter + RLS policies in 0015).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, JsonType, OrgScopedMixin, TimestampMixin


class Webhook(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "webhooks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    #: http(s) callback URL - validated at create/update (core.webhooks.validate_url)
    url: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    #: HMAC-SHA256 signing secret; plaintext BY DESIGN (we sign with it),
    #: never exposed by the API after the one-time creation response.
    secret: Mapped[str] = mapped_column(String(128), nullable=False)
    #: subscribed event types; EMPTY LIST = all events
    events: Mapped[list[Any]] = mapped_column(JsonType, nullable=False, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: best-effort delivery bookkeeping (updated by core.webhooks.emit)
    last_delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: "ok" | "error" (outcome of the most recent delivery)
    last_status: Mapped[str | None] = mapped_column(String(20))
    last_error: Mapped[str | None] = mapped_column(Text)
    #: cumulative number of delivery ATTEMPTS (retries included)
    delivery_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Webhook {self.name} org={self.org_id} url={self.url}>"


__all__ = ["Webhook"]
