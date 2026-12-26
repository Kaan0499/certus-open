"""Typed errors for ONLV parsing.

Every parse failure raises a subclass of ONLVError.  Generic exceptions
(e.g. xml.etree.ElementTree.ParseError) are caught and re-raised with the
ONLV-specific type so callers can handle them uniformly.
"""

from __future__ import annotations


class ONLVError(Exception):
    """Base class for all ONLV parse errors."""


class ONLVSchemaError(ONLVError):
    """The XML structure does not match the expected ONLV layout."""


class ONLVMalformedError(ONLVError):
    """The file is truncated, corrupt, or otherwise unreadable."""


class ONLVFieldError(ONLVError):
    """A specific field value violates an ÖNORM invariant.

    Attributes:
        field: The field name (e.g. "kurztext", "quantity").
        xpath: XPath-like locator in the source XML.
        detail: Human-readable explanation of what is wrong.
    """

    def __init__(self, field: str, xpath: str, detail: str) -> None:
        self.field = field
        self.xpath = xpath
        self.detail = detail
        super().__init__(f"[{field}] {xpath}: {detail}")


class ONLVUnsupportedDialectError(ONLVSchemaError):
    """The file uses a recognized but unsupported ONLV-family dialect.

    Raised when dialect detection identifies a format the parser knows about
    but deliberately does not map into the internal model — currently the
    ``<onlb>`` Leistungsbibliothek (LB text library), which is a text
    catalog, not a tender document. Forcing it into ``StructuredTender``
    would fabricate a tender that was never in the source, so this is a
    typed, self-explanatory rejection instead of a generic wrong_root error.

    Subclasses ``ONLVSchemaError`` so existing handlers keep working.

    Attributes:
        dialect: Machine-readable dialect name (e.g. ``"onlb-library"``).
        detail: Human-readable explanation of what the file is and why it
            is not parsed as a tender.
    """

    def __init__(self, *, dialect: str, detail: str) -> None:
        self.dialect = dialect
        self.detail = detail
        super().__init__(f"unsupported ONLV-family dialect {dialect!r}: {detail}")


class ONLVContractEscalationError(ONLVError):
    """A real ÖNORM A 2063 structure the FROZEN contract cannot represent.

    Raised instead of fabricating or coercing real data. With the
    orchestrator-approved widening of ``OenormCode`` to the XSD's own
    [A-Z0-9]{2} keystring pattern (correction-wave Task A), real alphanumeric
    codes import as-is; this error now fires for structures the widened
    contract still cannot hold (empty/oversized codes, absent lvmenge/einheit,
    a Z-Position without langtext). spec/contracts is frozen — the orchestrator
    owns any contract change; this error is the escalation signal carrying the
    exact evidence a blocked LedgerEntry needs.

    Attributes:
        source_document_id: The artifact being parsed.
        conflicts: List of ``dict`` with keys ``field``, ``observed``,
            ``expected``, ``evidence`` (one per distinct contract conflict).
    """

    def __init__(
        self,
        *,
        source_document_id: str,
        conflicts: list[dict],
    ) -> None:
        self.source_document_id = source_document_id
        self.conflicts = conflicts
        summary = "; ".join(
            f"{c['field']}={c['observed']!r} (expected {c['expected']})" for c in conflicts
        )
        super().__init__(
            f"{source_document_id}: real source structure cannot map into the "
            f"frozen contract (spec/contracts) — {summary}; orchestrator "
            f"decision required, do not edit the contract"
        )


__all__ = [
    "ONLVContractEscalationError",
    "ONLVError",
    "ONLVFieldError",
    "ONLVMalformedError",
    "ONLVSchemaError",
    "ONLVUnsupportedDialectError",
]
