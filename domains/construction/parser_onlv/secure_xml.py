"""XXE-safe XML parsing for the T01 ONLV ingest path.

The parser accepts arbitrary uploaded .ONLV XML, so a malicious file must
never be able to read local files (XXE), fetch remote resources (SSRF),
or expand entities without bound ("billion laughs").

``fromstring_secure`` parses via ``defusedxml`` with a parser subclass that
forbids DOCTYPE/DTD declarations entirely (raised BEFORE any entity
resolution or external fetch). Every rejection surfaces as the typed
``ONLVMalformedError`` so the rest of the pipeline treats it like any other
malformed document — loud, safe, no crash, no hang, no OOM.

defusedxml also kills the classic entity-expansion bombs (internal
entities are forbidden), but the explicit DTD gate is the primary defense:
it stops the parse at the declaration itself, before expat would even
consider resolving anything.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

from defusedxml import ElementTree as _SafeET
from defusedxml.common import DefusedXmlException

from .errors import ONLVMalformedError

__all__ = ["fromstring_secure"]


class _NoDTDParser(_SafeET.DefusedXMLParser):
    """defusedxml parser that rejects ANY DOCTYPE/DTD declaration.

    expat calls ``StartDoctypeDeclHandler`` when a ``<!DOCTYPE ...>``
    appears; raising here aborts the parse before entity definitions are
    processed, before any SYSTEM identifier is resolved, and before any
    external resource could be fetched. External (SYSTEM) DOCTYPEs never
    reach the network, and internal entity subsets never expand.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.parser.StartDoctypeDeclHandler = self._forbid_doctype

    def _forbid_doctype(
        self,
        name: str,
        system_id: str | None,
        public_id: str | None,
        has_internal_subset: int,
    ) -> None:  # pragma: no cover - exercised via pytest exceptions
        raise DefusedXmlException(
            f"DOCTYPE/DtdForbidden name={name!r} system_id={system_id!r} "
            f"public_id={public_id!r} has_internal_subset={has_internal_subset}"
        )


def fromstring_secure(raw: str | bytes) -> ET.Element:
    """Parse XML text with external entities, DTDs and entity bombs disabled.

    Args:
        raw: XML document text or bytes (text should be BOM-stripped
            by the caller; bytes are decoded as UTF-8 first).

    Returns:
        The parsed ``xml.etree.ElementTree.Element`` root.

    Raises:
        ONLVMalformedError: The document is not valid XML or declares a
            DOCTYPE/DTD (entity/XXE/bomb attempt) — a typed, safe failure.
    """
    try:
        # THIS is the XXE mitigation: defusedxml + explicit DTD forbid.
        return ET.fromstring(raw, parser=_NoDTDParser())  # nosec B314 - hardened by _NoDTDParser above
    except DefusedXmlException as exc:
        # DTD/DOCTYPE/entity attempt — rejected before any resolution.
        raise ONLVMalformedError(
            "DTD/DOCTYPE/entity declarations are not allowed in .ONLV files "
            f"(possible XXE attempt): {exc}"
        ) from exc
    except ET.ParseError as exc:
        raise ONLVMalformedError(f"not valid XML: {exc}") from exc
