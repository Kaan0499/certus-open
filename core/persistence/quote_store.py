"""Quote store: persist a SupplierQuote into the supplier_quotes table.

Contract ``QuoteLine`` objects land in ``supplier_quotes.items`` JSONB; the
columns carry the queryable summary (status, currency, raw artifact sha).
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from db.models import QuoteStatus, SupplierQuote
from spec.contracts.supplier import QuoteStatus as ContractQuoteStatus
from spec.contracts.supplier import SupplierQuote as ContractQuote


def _map_status(status: ContractQuoteStatus) -> QuoteStatus:
    """Contract QuoteStatus -> DB QuoteStatus (same values, separate classes)."""
    return QuoteStatus(status.value)


async def create_quote(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    quote: ContractQuote,
    price_request_id: uuid.UUID,
    supplier_id: uuid.UUID,
    raw_artifact_sha: str | None = None,
) -> SupplierQuote:
    row = SupplierQuote(
        org_id=org_id,
        price_request_id=price_request_id,
        supplier_id=supplier_id,
        raw_artifact_sha=raw_artifact_sha,
        status=_map_status(quote.status),
        currency=quote.currency,
        valid_until=quote.valid_until,
        items=[line.model_dump(mode="json") for line in quote.lines],
    )
    session.add(row)
    await session.flush()
    return row


__all__ = ["create_quote"]
