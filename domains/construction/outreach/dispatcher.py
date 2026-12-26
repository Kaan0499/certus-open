"""T04: Outbox, email rendering, and price-request dispatch.

Tracks per-request delivery state and renders outreach emails for
tokenized price requests.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from domains.construction.supplier_match import (
    PriceRequestError,
    create_price_request,
)
from spec.contracts.packaging import TradePackage, TradePackageSet
from spec.contracts.supplier import (
    PriceRequest,
    RequestStatus,
    Supplier,
    SupplierMatch,
)

# --------------------------------------------------------------------------
# OutboxEntry
# --------------------------------------------------------------------------


@dataclass
class OutboxEntry:
    """Tracks per-request delivery state."""

    request: PriceRequest
    rendered_subject: str
    rendered_body: str
    dispatched_at: datetime | None = None
    status: RequestStatus = RequestStatus.DRAFT
    reminder_count: int = 0
    next_reminder_at: datetime | None = None


# --------------------------------------------------------------------------
# Outbox
# --------------------------------------------------------------------------


class Outbox:
    """In-memory record of all dispatched requests."""

    def __init__(self) -> None:
        self._entries: dict[str, OutboxEntry] = {}

    def add(self, entry: OutboxEntry) -> None:
        self._entries[entry.request.request_id] = entry

    @property
    def entries(self) -> list[OutboxEntry]:
        """All tracked envelopes (insertion order) - persistence surface."""
        return list(self._entries.values())

    def get_by_request_id(self, request_id: str) -> OutboxEntry:
        return self._entries[request_id]

    def get_by_supplier(self, supplier_id: str) -> list[OutboxEntry]:
        return [e for e in self._entries.values() if e.request.supplier_id == supplier_id]

    def get_by_package(self, package_id: str) -> list[OutboxEntry]:
        return [e for e in self._entries.values() if e.request.package_id == package_id]

    def get_pending(self) -> list[OutboxEntry]:
        return [
            e
            for e in self._entries.values()
            if e.status in {RequestStatus.SENT, RequestStatus.OPENED}
        ]

    def get_expired(self, now: datetime) -> list[OutboxEntry]:
        return [
            e
            for e in self._entries.values()
            if e.request.due_at is not None
            and e.request.due_at < now
            and e.status in {RequestStatus.SENT, RequestStatus.OPENED}
        ]

    def mark_sent(self, request_id: str, sent_at: datetime) -> None:
        entry = self._entries[request_id]
        entry.status = RequestStatus.SENT
        entry.dispatched_at = sent_at

    def mark_opened(self, request_id: str) -> None:
        self._entries[request_id].status = RequestStatus.OPENED

    def mark_responded(self, request_id: str) -> None:
        self._entries[request_id].status = RequestStatus.RESPONDED

    def mark_declined(self, request_id: str) -> None:
        self._entries[request_id].status = RequestStatus.DECLINED

    def mark_expired(self, request_id: str, now: datetime) -> None:
        entry = self._entries[request_id]
        entry.status = RequestStatus.EXPIRED

    def record_reminder(self, request_id: str, now: datetime) -> None:
        entry = self._entries[request_id]
        entry.reminder_count += 1
        entry.next_reminder_at = None


# --------------------------------------------------------------------------
# ReminderCadence
# --------------------------------------------------------------------------


@dataclass
class ReminderCadence:
    """Controls follow-up schedule."""

    first_reminder_hours: float = 24.0
    reminder_interval_hours: float = 48.0
    max_reminders: int = 3

    def is_due(self, entry: OutboxEntry, now: datetime) -> bool:
        if entry.status not in {RequestStatus.SENT, RequestStatus.OPENED}:
            return False
        if entry.reminder_count >= self.max_reminders:
            return False
        if entry.reminder_count == 0:
            if entry.dispatched_at is None:
                return False
            return now >= entry.dispatched_at + timedelta(hours=self.first_reminder_hours)
        if entry.next_reminder_at is None:
            return False
        return now >= entry.next_reminder_at

    def next_reminder_time(self, entry: OutboxEntry, now: datetime) -> datetime:
        if entry.reminder_count == 0:
            if entry.dispatched_at is None:
                raise ValueError("dispatched_at is required")
            return entry.dispatched_at + timedelta(hours=self.first_reminder_hours)
        if entry.next_reminder_at is None:
            raise ValueError("next_reminder_at is required for subsequent reminders")
        return entry.next_reminder_at


# --------------------------------------------------------------------------
# Email rendering
# --------------------------------------------------------------------------

#: Positions are listed verbatim in the email body only while the joined list
#: stays within this budget. Above it the list is summarized so the rendered
#: body stays far below the 8000-char ``body_preview`` cap (frozen contract),
#: even for very large packages.
POSITIONS_LIST_MAX_CHARS = 4000

#: How many positions to list verbatim before summarizing the rest.
POSITIONS_LIST_SHOWN = 12


def _de_number(n: int) -> str:
    """Format an integer with the German thousands separator (period)."""
    return f"{n:,}".replace(",", ".")


def _summarized_positions(disclosed_positions: list[str]) -> str:
    """List the first positions, then summarize the remainder in German.

    The summary keeps the rendered body within the frozen 8000-char
    ``body_preview`` cap for packages with thousands of positions.
    """
    shown = ", ".join(disclosed_positions[:POSITIONS_LIST_SHOWN])
    remaining = len(disclosed_positions) - POSITIONS_LIST_SHOWN
    if remaining == 1:
        remainder = "eine weitere Position"
    else:
        remainder = f"{_de_number(remaining)} weitere Positionen"
    total = _de_number(len(disclosed_positions))
    return f"{shown} … sowie {remainder} (insgesamt {total})"


def render_price_request_email(
    supplier: Supplier,
    package: TradePackage,
    request: PriceRequest,
    tender_title: str,
) -> tuple[str, str]:
    """Render a price-request email.

    Returns:
        (subject, body) tuple.
    """
    greeting = (
        f"Sehr geehrte/r {supplier.contact_person}"
        if supplier.contact_person
        else "Sehr geehrte Damen und Herren"
    )

    if not request.disclosed_positions:
        positions_str = "keine"
    else:
        positions_str = ", ".join(request.disclosed_positions)
        if (
            len(request.disclosed_positions) > POSITIONS_LIST_SHOWN
            and len(positions_str) > POSITIONS_LIST_MAX_CHARS
        ):
            positions_str = _summarized_positions(request.disclosed_positions)

    due_line = ""
    if request.due_at is not None:
        due_date_str = request.due_at.strftime("%d.%m.%Y")
        due_line = f"\n\nAbgabefrist: {due_date_str}"

    token_link = f"https://angebote.certus.example.com/r/{request.token}"

    subject = f"Preisanfrage: {tender_title} – {package.name}"
    body = (
        f"{greeting},\n\n"
        f"wir bitten Sie um ein Angebot für das folgende Los:\n\n"
        f"Ausschreibung: {tender_title}\n"
        f"Gewerk: {package.name} ({package.trade.value})\n\n"
        f"Offengelegte Positionen: {positions_str}\n"
        f"\n{token_link}"
        f"{due_line}\n\n"
        f"Mit freundlichen Grüßen\n"
    )

    return subject, body


# --------------------------------------------------------------------------
# Build price requests
# --------------------------------------------------------------------------


def build_price_requests_for_package(
    package: TradePackage,
    matches: list[SupplierMatch],
    suppliers: list[Supplier],
    tender_id: str,
    tender_title: str,
    disclosed_positions: list[str] | None = None,
) -> list[PriceRequest]:
    """Build price requests for one package.

    Returns:
        list of PriceRequest, one per contactable, matched supplier.

    Raises:
        PriceRequestError: If no contactable suppliers found.
    """
    supplier_map = {s.supplier_id: s for s in suppliers}
    requests: list[PriceRequest] = []

    for match in matches:
        supplier = supplier_map.get(match.supplier_id)
        if supplier is None or not supplier.is_contactable:
            continue

        request = create_price_request(
            tender_id=tender_id,
            package=package,
            supplier=supplier,
            disclosed_positions=disclosed_positions,
        )

        subject, body = render_price_request_email(
            supplier=supplier,
            package=package,
            request=request,
            tender_title=tender_title,
        )

        entry = OutboxEntry(
            request=request,
            rendered_subject=subject,
            rendered_body=body,
            status=RequestStatus.DRAFT,
        )
        entry.request.subject = subject
        entry.request.body_preview = body

        requests.append(request)

    if not requests:
        raise PriceRequestError(f"no contactable suppliers found for package {package.package_id}")

    return requests


def build_price_requests_for_package_set(
    package_set: TradePackageSet,
    all_matches: list[list[SupplierMatch]],
    suppliers: list[Supplier],
    tender_id: str,
    tender_title: str,
) -> dict[str, list[PriceRequest]]:
    """Build price requests for all packages in a set.

    Returns:
        dict keyed by package_id, values are lists of PriceRequest.
    """
    result: dict[str, list[PriceRequest]] = {}
    for package, matches in zip(package_set.packages, all_matches, strict=True):
        result[package.package_id] = build_price_requests_for_package(
            package=package,
            matches=matches,
            suppliers=suppliers,
            tender_id=tender_id,
            tender_title=tender_title,
        )
    return result


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------


def dispatch_request(
    outbox: Outbox,
    request_id: str,
    sent_at: datetime | None = None,
) -> None:
    """Transition a PriceRequest from DRAFT to SENT.

    Raises:
        PriceRequestError: If request is not in DRAFT status or sent_at is missing.
    """
    entry = outbox.get_by_request_id(request_id)
    if entry.status != RequestStatus.DRAFT:
        raise PriceRequestError(
            f"request {request_id} is not in DRAFT status (current: {entry.status.value})"
        )
    if sent_at is None:
        raise PriceRequestError(f"DRAFT->SENT transition requires sent_at for request {request_id}")

    outbox.mark_sent(request_id, sent_at)
