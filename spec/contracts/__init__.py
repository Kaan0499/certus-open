"""Certus frozen contract layer (v0-contracts).

Every worker agent (T01..T09) imports from here and MUST NOT modify these
modules. Changes require an architect-owned task and a version bump.

Modules
-------
base        : shared primitives (CertusModel, Quantity, Money, Confidence, Citation)
tender      : StructuredTender, Position, Hierarchy  (OENORM A 2063)
packaging   : TradePackage
supplier    : Supplier, SupplierQuote
extraction  : ExtractionResult, ExtractedField (confidence + citation + grounding)
priced      : PricedLV, PricedPosition, Preisspiegel
compliance  : Violation, ComplianceReport
ledger      : TaskNode, LedgerEntry, Role, Status, Event
"""

CONTRACT_VERSION = "v0-contracts"

__all__ = ["CONTRACT_VERSION"]
