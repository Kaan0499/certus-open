"""Certus connector framework.

A **connector** adapts one external exchange format to Certus' internal model
in both directions:

    import:  external bytes  -> ONLVParseResult (frozen-contract tender)
    export:  PricedLV        -> external priced document

The registry auto-detects the format from content, so callers never branch on
file extensions. Adding a new AVA-family/ERP format means dropping one module
that registers itself — nothing else changes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Optional

from spec.contracts.priced import PricedLV


@dataclass
class ExportResult:
    """A priced document in the target exchange format."""

    format_name: str
    filename: str
    media_type: str
    content: bytes
    notes: list[str] = field(default_factory=list)


@dataclass
class Connector:
    """One exchange format. ``detect`` returns a confidence in [0, 1]."""

    name: str
    detect: Callable[[bytes], float]
    import_tender: Callable[[bytes, str], object]  # -> ONLVParseResult
    export_quote: Callable[[PricedLV], ExportResult] | None = None


_CONNECTORS: list[Connector] = []


def register(connector: Connector) -> None:
    """Register a connector (idempotent by name)."""
    if not any(c.name == connector.name for c in _CONNECTORS):
        _CONNECTORS.append(connector)


def connectors() -> list[Connector]:
    return list(_CONNECTORS)


def detect_format(data: bytes) -> str | None:
    """Best-scoring connector for these bytes, or None when unknown."""
    best: tuple[float, str] | None = None
    for c in _CONNECTORS:
        try:
            score = c.detect(data)
        except Exception:  # noqa: BLE001 - detection must never crash routing
            score = 0.0
        if score > 0 and (best is None or score > best[0]):
            best = (score, c.name)
    return best[1] if best else None


def get(name: str) -> Connector | None:
    for c in _CONNECTORS:
        if c.name == name:
            return c
    return None


def import_document(data: bytes, source_document_id: str) -> object:
    """Route bytes to the detected connector and parse the tender."""
    fmt = detect_format(data)
    if fmt is None:
        from domains.construction.parser_onlv.errors import (
            ONLVContractEscalationError,
        )

        raise ONLVContractEscalationError(
            source_document_id=source_document_id,
            conflicts=[
                {
                    "field": "source_format",
                    "observed": "<unrecognized>",
                    "expected": "ONLV (A2063/legacy) or GAEB XML/2000/90",
                }
            ],
        )
    return get(fmt).import_tender(data, source_document_id)  # type: ignore[union-attr]


def export_priced(priced_lv: PricedLV, fmt: str) -> ExportResult:
    connector = get(fmt)
    if connector is None or connector.export_quote is None:
        raise ValueError(f"connector {fmt!r} has no export")
    return connector.export_quote(priced_lv)
