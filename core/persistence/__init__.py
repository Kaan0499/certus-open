"""Certus persistence layer (WS-P3 / database-layer).

Bridges the in-memory pipeline (core/orchestration) and the database (db/):

- ``pipeline_store``: load/save PipelineState to/from the DB on every stage
  transition (durable pipeline runs).
- ``tender_store``: persist parsed StructuredTender -> tenders.
- ``quote_store``: persist SupplierQuote -> supplier_quotes.
- ``compliance_store``: persist ComplianceReport -> compliance_reports.
- ``export_store``: persist export records WITH the human-approval gate.
- ``audit_store``: append LedgerEntry -> audit_log (mirrors ledger.jsonl).
- ``wiring``: hooks that connect the orchestrator to the stores additively.

All stores are async and accept an AsyncSession. The orchestrator itself is
NOT modified; persistence is wired via a thin subclass/hook (see wiring.py).
"""

from __future__ import annotations

# `db` re-exported here keeps the root alembic scaffold import
# (from core.persistence.db import Base) working.
from db.base import Base

__all__ = ["Base"]
