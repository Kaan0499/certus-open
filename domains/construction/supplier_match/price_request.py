"""Create tokenized price requests.

A PriceRequest is the only credential in the outreach loop.  The supplier
never authenticates — they act through an opaque, single-purpose token bound
to (supplier, package).  Tokens are cryptographically random and unique.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from spec.contracts.base import utc_now
from spec.contracts.packaging import TradePackage
from spec.contracts.supplier import (
    PriceRequest,
    RequestChannel,
    RequestStatus,
    Supplier,
    new_token,
)

#: Default token validity: 30 days.
DEFAULT_TOKEN_TTL_DAYS = 30


class PriceRequestError(Exception):
    """Raised when PriceRequest creation fails."""


def create_price_request(
    *,
    tender_id: str,
    package: TradePackage,
    supplier: Supplier,
    channel: RequestChannel = RequestChannel.EMAIL,
    subject: str | None = None,
    body_preview: str | None = None,
    disclosed_positions: list[str] | None = None,
    ttl_days: int = DEFAULT_TOKEN_TTL_DAYS,
    due_at: datetime | None = None,
) -> PriceRequest:
    """Create a new tokenized price request.

    Args:
        tender_id: The tender this request belongs to.
        package: The TradePackage being priced.
        supplier: The recipient supplier (must be contactable).
        channel: Delivery channel (default: email).
        subject: Optional message subject.
        body_preview: Optional rendered message body for the audit log.
        disclosed_positions: Positions disclosed to the supplier (subset of package).
        ttl_days: Token validity in days (default: 30).
        due_at: Explicit deadline; overrides ttl_days if provided.

    Returns:
        A PriceRequest in DRAFT status with a unique token.

    Raises:
        PriceRequestError: If the supplier is not contactable.
    """
    if not supplier.is_contactable:
        raise PriceRequestError(
            f"supplier {supplier.supplier_id} is not contactable "
            f"(active={supplier.active}, email={supplier.email})"
        )

    if disclosed_positions is None:
        disclosed_positions = []
    else:
        # Validate disclosed_positions is a subset of package positions
        pkg_positions = set(package.position_numbers)
        for pos in disclosed_positions:
            if pos not in pkg_positions:
                raise PriceRequestError(
                    f"disclosed position {pos} is not in package {package.package_id}"
                )

    now = utc_now()
    expiry = due_at if due_at else now + timedelta(days=ttl_days)

    token = new_token()

    return PriceRequest(
        tender_id=tender_id,
        package_id=package.package_id,
        supplier_id=supplier.supplier_id,
        token=token,
        channel=channel,
        status=RequestStatus.DRAFT,
        created_at=now,
        due_at=expiry,
        subject=subject,
        body_preview=body_preview,
        disclosed_positions=disclosed_positions,
    )


def is_token_expired(request: PriceRequest, now: datetime | None = None) -> bool:
    """Check if a price request's token has expired."""
    if request.due_at is None:
        return False
    check_time = now or utc_now()
    return check_time > request.due_at


__all__ = [
    "DEFAULT_TOKEN_TTL_DAYS",
    "PriceRequestError",
    "create_price_request",
    "is_token_expired",
]
