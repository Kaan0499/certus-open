"""T04-adapter: Outreach adapter for orchestration.

Wires supplier ranking, price-request creation, email rendering, and
dispatch into a single callable for the orchestrator.
"""

from __future__ import annotations

from datetime import timedelta

from domains.construction.supplier_match.price_request import create_price_request
from domains.construction.supplier_match.ranker import rank_suppliers_for_package
from domains.construction.supplier_match.repository import SupplierRepository
from spec.contracts.packaging import TradePackageSet
from spec.contracts.supplier import RequestStatus, Supplier
from spec.contracts.tender import StructuredTender

from .dispatcher import (
    Outbox,
    OutboxEntry,
    render_price_request_email,
)


def dispatch_for_tender(
    structured_tender: StructuredTender,
    trade_package_set: TradePackageSet,
    supplier_repository: SupplierRepository,
    disclosed_positions: list[str] | None = None,
) -> Outbox:
    """Dispatch price requests for every package in a tender.

    Steps:
      1. Fetch all active suppliers from the repository.
      2. For each package, rank suppliers, filter to contactable trade-matching
         suppliers, create tokenized price requests, render emails, and
         populate an Outbox.

    Args:
        structured_tender: The parsed tender.
        trade_package_set: Packages to dispatch.
        supplier_repository: Repository with active suppliers.
        disclosed_positions: Optional subset of positions to disclose.
            When None, all package positions are disclosed.
    """
    all_suppliers: list[Supplier] = supplier_repository.list_active()
    supplier_map = {s.supplier_id: s for s in all_suppliers}
    outbox = Outbox()

    for package in trade_package_set.packages:
        matches = rank_suppliers_for_package(package, all_suppliers)

        for match in matches:
            supplier = supplier_map.get(match.supplier_id)
            if supplier is None or not supplier.is_contactable:
                continue
            if match.score <= 0:
                continue

            request = create_price_request(
                tender_id=structured_tender.tender_id,
                package=package,
                supplier=supplier,
                disclosed_positions=disclosed_positions,
            )
            subject, body = render_price_request_email(
                supplier, package, request, structured_tender.title
            )
            entry = OutboxEntry(
                request=request,
                rendered_subject=subject,
                rendered_body=body,
                status=RequestStatus.DRAFT,
            )
            entry.request.subject = subject
            entry.request.body_preview = body
            entry.next_reminder_at = request.created_at + timedelta(hours=24)
            outbox.add(entry)

    return outbox
