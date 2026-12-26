"""Email service: outbox persistence and dispatch orchestration.

Wraps an :class:`core.email.transport.EmailTransport` + the
``outbox_entries`` table for durable email delivery:

- :func:`enqueue` - persists a row with state=queued, returns the row id
- :func:`process_outbox` - sends queued rows, transitions queued→sent|failed
- Idempotent per dedup_key (unique-ish guard)

SOVEREIGNTY POSTURE:
    Real customer data must only leave via an explicit
    ``CERTUS_ALLOW_NON_EU_REAL_DATA=1`` opt-in when the provider is
    non-EU (Resend is US-hosted). SMTP to customer-premise servers
    is the EU-safe default. The default state (EMAIL_PROVIDER=none)
    uses DryRunTransport - nothing is sent until explicitly configured.

DISPATCH STAYS GATED:
    Nothing leaves the outbox unless a transport is explicitly
    configured AND the dispatch endpoint is called by a user.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.email.transport import (
    DryRunTransport,
    EmailTransport,
    EmailTransportError,
    make_transport,
)
from db.models import OutboxEntryRow
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    pass

#: Max rows to process in a single outbox sweep.
_PROCESS_BATCH_LIMIT = 50

#: Default retry count for transient transport errors.
_MAX_ATTEMPTS = 3


class EmailService:
    """All email delivery: outbox persistence + transport dispatch.

    Args:
        transport_factory: Callable returning an :class:`EmailTransport`.
            Defaults to :func:`make_transport` from env.
        org_id: The org this service is scoped to (for outbox queries).
    """

    def __init__(
        self,
        transport_factory: Callable[[], EmailTransport] | None = None,
        *,
        org_id: str | None = None,
    ):
        self._transport_factory = transport_factory or make_transport
        self._org_id = org_id

    @property
    def transport(self) -> EmailTransport:
        """The currently configured transport (cached per call)."""
        return self._transport_factory()

    @property
    def provider_name(self) -> str:
        """The name of the current transport provider."""
        return self.transport.name

    def is_configured(self) -> bool:
        """Return True when a non-DryRun transport is configured."""
        return not isinstance(self.transport, DryRunTransport)

    def is_real_provider(self) -> bool:
        """Return True when the provider is a real (non-DryRun) transport."""
        return self.is_configured()

    def enqueue(
        self,
        session: Session,
        *,
        to: str,
        subject: str,
        body: str,
        pipeline_id: str = "",
        request_id: str = "",
        meta: dict[str, str] | None = None,
        dedup_key: str | None = None,
        org_id: str | None = None,
    ) -> OutboxEntryRow:
        """Persist an email enqueued for delivery.

        Args:
            session: DB session.
            to: Recipient email address.
            subject: Email subject line.
            body: Plain-text body.
            pipeline_id: Pipeline identifier (for outbox scoping).
            request_id: Price request identifier.
            meta: Optional extra metadata serialized to JSON.
            dedup_key: Unique-ish guard against duplicate sends.
            org_id: Override org_id (defaults to self._org_id).

        Returns:
            The persisted :class:`OutboxEntryRow` with state=queued.
        """
        effective_org_id = org_id or self._org_id or ""

        # Idempotent dedup: skip if a row with the same dedup_key exists
        if dedup_key and effective_org_id:
            existing = session.scalar(
                select(OutboxEntryRow)
                .where(OutboxEntryRow.dedup_key == dedup_key)
                .where(OutboxEntryRow.org_id == _to_uuid(effective_org_id))
            )
            if existing is not None:
                return existing

        row = OutboxEntryRow(
            org_id=_to_uuid(effective_org_id),
            pipeline_id=pipeline_id,
            request_id=request_id,
            status="queued",
            data={
                "to": to,
                "subject": subject,
                "body": body,
                "meta": meta or {},
                "transport": self.provider_name,
            },
            email_to=to,
            email_subject=subject,
            email_body_text=body,
            email_headers={},
            dedup_key=dedup_key,
            attempts=0,
        )
        session.add(row)
        session.flush()
        return row

    def process_outbox(
        self,
        session: Session,
        *,
        limit: int = _PROCESS_BATCH_LIMIT,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Send all queued outbox rows.

        Transitions each row: queued→sent on success, queued→failed on
        permanent or exhausted-retry failure. Updates error_text and
        attempts counter.

        Args:
            session: DB session.
            limit: Max rows to process.
            org_id: Filter by org (defaults to self._org_id).

        Returns:
            Dict with counts: {sent, failed, skipped}.
        """
        effective_org_id = org_id or self._org_id or ""
        transport = self.transport
        is_dry = isinstance(transport, DryRunTransport)

        rows = session.scalars(
            select(OutboxEntryRow)
            .where(OutboxEntryRow.status == "queued")
            .where(OutboxEntryRow.org_id == _to_uuid(effective_org_id))
            .limit(limit)
        ).all()

        sent_count = 0
        failed_count = 0
        skipped_count = 0

        for row in rows:
            if is_dry:
                # DryRunTransport: mark as sent immediately (simulated)
                row.status = "sent"
                row.dispatched_at = utc_now()
                sent_count += 1
                continue

            # Attempt delivery
            row.attempts += 1
            try:
                transport.send(
                    to=row.email_to or "",
                    subject=row.email_subject or "",
                    body_text=row.email_body_text or "",
                    body_html=row.email_body_html,
                    headers=row.email_headers,
                )
                row.status = "sent"
                row.dispatched_at = utc_now()
                sent_count += 1
            except EmailTransportError as exc:
                if row.attempts >= _MAX_ATTEMPTS:
                    row.status = "failed"
                    row.error_text = str(exc)
                    failed_count += 1
                else:
                    row.error_text = str(exc)
                    # stays queued for retry
                    skipped_count += 1

        session.flush()
        return {
            "sent": sent_count,
            "failed": failed_count,
            "skipped": skipped_count,
        }


def _to_uuid(value: str | uuid.UUID | None) -> uuid.UUID:
    """Convert a string to a UUID, handling already-UUID strings."""
    if value is None or value == "":
        return uuid.uuid4()
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))
