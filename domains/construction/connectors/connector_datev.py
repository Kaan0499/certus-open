"""DATEV connector: award -> EXTF booking-batch export.

Tender import is intentionally NOT supported from EXTF: DATEV files carry
accounting batches, not AVA tenders - forcing them into the frozen contracts
would invent data. Detection still routes EXTF bytes so callers get a typed
escalation instead of a silent misparse by another connector.
"""

from __future__ import annotations

from domains.construction.connectors import (
    Connector,
    ExportResult,
    register,
)
from domains.construction.parser_onlv.errors import ONLVContractEscalationError
from spec.contracts.priced import PricedLV

_DATEV_FILENAME = "certus_buchungsstapel.csv"


def _detect(data: bytes) -> float:
    head = data[:4096].decode("cp1252", errors="ignore")
    stripped = head.lstrip()
    # Fixed-width EXTF records start bare ("EXTF..."); the legacy CSV variant
    # is quoted/semicolon-prefixed. Both are DATEV exchange files.
    if stripped.startswith(("EXTF", '"EXTF";')):
        return 0.95
    return 0.0


def _import(data: bytes, source_document_id: str) -> object:
    raise ONLVContractEscalationError(
        source_document_id=source_document_id,
        conflicts=[
            {
                "field": "document_kind",
                "observed": "DATEV EXTF batch",
                "expected": "ONLV or GAEB tender document",
                "evidence": (
                    "EXTF files are accounting-side exchange batches; "
                    "tender import stays in the AVA family. Use the "
                    "datev connector's export_quote instead."
                ),
            }
        ],
    )


def _export(priced_lv: PricedLV) -> ExportResult:
    from domains.construction.connectors.datev_format import booking_batch_result_from_priced

    result = booking_batch_result_from_priced(priced_lv)
    skipped = sum(1 for p in priced_lv.positions if p.unit_price is None or p.quantity is None)
    notes = []
    if skipped:
        notes.append(f"{skipped} unpriced position(s) not booked (never invented)")
    if result.unmapped:
        notes.append(
            "no chart entry for position class(es) "
            + ", ".join(result.unmapped)
            + " -> booked to the default revenue account (never invented)"
        )
    return ExportResult(
        format_name="datev",
        filename=_DATEV_FILENAME,
        media_type="text/csv",
        content=result.content,
        notes=notes,
    )


register(Connector(name="datev", detect=_detect, import_tender=_import, export_quote=_export))
