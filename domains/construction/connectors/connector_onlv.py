"""ONLV connector: the native format (A2063 / legacy XML), import + export."""

from __future__ import annotations

from pathlib import Path

from domains.construction.connectors import Connector, ExportResult, register
from domains.construction.parser_onlv.parser import parse_onlv
from spec.contracts.priced import PricedLV


def _detect(data: bytes) -> float:
    head = data[:4096].lstrip()
    if head.startswith(b"<?xml"):
        head = head.split(b"?>", 1)[-1].lstrip() or head
    if b"<ONLV" in head and (True):
        return 1.0 if b"A2063" in head else 0.9
    return 0.0


def _import(data: bytes, source_document_id: str) -> object:
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".onlv", delete=False) as handle:
        handle.write(data)
        tmp = Path(handle.name)
    try:
        return parse_onlv(tmp, source_document_id=source_document_id)
    finally:
        tmp.unlink(missing_ok=True)


def _export(priced_lv: PricedLV) -> ExportResult:

    # The exporter needs the tender structure; PricedLV carries source refs,
    # so callers with a live pipeline use export_onlv directly. This connector
    # path serves the standalone exchange case where the priced LV embeds the
    # positions to emit.
    raise NotImplementedError(
        "ONLV export requires the parsed StructuredTender; use "
        "domains.construction.export_onlv.exporter.export_onlv inside the "
        "pipeline, or the GAEB connector for standalone priced exports"
    )


register(
    Connector(
        name="onlv",
        detect=_detect,
        import_tender=_import,
    )
)
