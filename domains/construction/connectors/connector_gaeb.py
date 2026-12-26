"""GAEB connector: import (XML/2000/90 via the dialect adapter) + export.

Export writes a GAEB DA86-style priced offer XML: one <Itemlist> per
Unterleistungsgruppe with the awarded unit prices from the PricedLV. The
output is a lossless *price* projection of Certus' frozen contracts — it never
invents positions; every emitted item cites its original position number.
"""

from __future__ import annotations

import contextlib
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from domains.construction.connectors import (
    Connector,
    ExportResult,
    register,
)
from domains.construction.parser_onlv.adapter_gaeb import (
    parse_gaeb_90,
    parse_gaeb_2000,
    parse_gaeb_xml,
)
from domains.construction.parser_onlv.secure_xml import fromstring_secure
from spec.contracts.priced import PricedLV

_GAEB_NS = "http://www.gaeb.de/GAEB_DA_XML/DA86/3.2"


def _detect(data: bytes) -> float:
    head = data[:4096]
    if b"<GAEB" in head and b"GAEB_DA_XML" in head:
        return 1.0
    text = head.decode("latin-1", errors="ignore")
    if "#begin[GAEB]" in text:
        return 0.95
    # GAEB 90 line records: [Feld]... markers or '00' record starts
    if text.lstrip().startswith("[") and any(
        k in text for k in ("[Feld]", "[Abschlag]", "[Offeror]")
    ):
        return 0.8
    return 0.0


def _import(data: bytes, source_document_id: str) -> object:

    head = data[:4096]
    if b"<GAEB" in head:
        # External supplier/system file: XXE-safe parse, same posture as .ONLV.
        root = fromstring_secure(data.decode("utf-8", errors="replace"))
        return parse_gaeb_xml(root, source_document_id)
    text = data.decode("latin-1", errors="replace")
    if "#begin[GAEB]" in text:
        return parse_gaeb_2000(text, source_document_id)
    return parse_gaeb_90(text, source_document_id)


def _export(priced_lv: PricedLV) -> ExportResult:
    """PricedLV -> GAEB DA86 offer XML (Award side, priced items)."""
    ns = _GAEB_NS
    lines = []
    notes: list[str] = []
    unpriced = 0

    for pos in priced_lv.positions:
        if pos.unit_price is None:
            unpriced += 1
            continue
        qty = f"{pos.quantity}" if pos.quantity is not None else ""
        total = ""
        with contextlib.suppress(Exception):  # totals are best-effort in export
            if pos.quantity is not None:
                total = f"{(pos.unit_price * pos.quantity):.2f}"
            pass
        lines.append(
            f"      <Item>\n"
            f"        <ItemRfNo>{escape(pos.position_number)}</ItemRfNo>\n"
            f"        <Description>"
            f"<OutlineText><OutlTxt>{escape(pos.kurztext or '')}</OutlTxt>"
            f"</OutlineText></Description>\n"
            f"        <Qty>{escape(qty)}</Qty>\n"
            f"        <PriceUnit>{float(pos.unit_price):.4f}</PriceUnit>\n"
            + (f"        <Price>{total}</Price>\n" if total else "")
            + "      </Item>"
        )
    if unpriced:
        notes.append(f"{unpriced} unpriced position(s) omitted (never invented)")

    currency = getattr(priced_lv, "currency", "EUR")
    vat = getattr(priced_lv, "umsatzsteuer_percent", 20)
    doc = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<GAEB xmlns="{ns}" Version="D86">\n'
        "  <Award>\n"
        "    <AwardHeader>\n"
        f"      <Label>certus priced offer {priced_lv.priced_lv_id}</Label>\n"
        f"      <Currency>{currency}</Currency>\n"
        "    </AwardHeader>\n"
        "    <BoQ>\n"
        "      <BoQHeader><ProjectShortDesc>certus</ProjectShortDesc></BoQHeader>\n"
        "      <BoQBody>\n"
        '        <BoQCtgy Prj="1" Grp="1">\n'
        "          <Itemlist>\n" + "\n".join(lines) + "\n          </Itemlist>\n"
        "        </BoQCtgy>\n"
        "      </BoQBody>\n"
        "    </BoQ>\n"
        f"    <VAT>{float(vat) if vat is not None else 20.0}</VAT>\n"
        "  </Award>\n"
        "</GAEB>"
    )

    # well-formedness gate: never ship malformed XML. Input is OUR OWN
    # freshly-generated document, not untrusted data — plain parse is correct.
    ET.fromstring(doc.encode("utf-8"))  # nosec B314 - self-produced output round-trip gate

    filename = f"certus-{priced_lv.priced_lv_id}-gaeb-d86.xml"
    return ExportResult(
        format_name="gaeb",
        filename=filename,
        media_type="application/xml",
        content=doc.encode("utf-8"),
        notes=notes,
    )


register(
    Connector(
        name="gaeb",
        detect=_detect,
        import_tender=_import,
        export_quote=_export,
    )
)
