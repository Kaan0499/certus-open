"""T04: TradePackage -> tokenized PriceRequest. Outbox + email rendering."""

from .adapter import dispatch_for_tender
from .dispatcher import (
    Outbox,
    OutboxEntry,
    ReminderCadence,
    build_price_requests_for_package,
    build_price_requests_for_package_set,
    dispatch_request,
    render_price_request_email,
)

__all__ = [
    "Outbox",
    "OutboxEntry",
    "ReminderCadence",
    "build_price_requests_for_package",
    "build_price_requests_for_package_set",
    "dispatch_for_tender",
    "dispatch_request",
    "render_price_request_email",
]
