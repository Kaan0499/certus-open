"""T09 sibling: StructuredTender + PricedLV -> priced GAEB DA86 offer XML.

Public API::

    from domains.construction.export_gaeb import (
        export_gaeb, verify_export, ExportGateNotPassedError,
    )

The module mirrors ``domains/construction/export_onlv`` (same data input, same
write gate, same Austrian number formatting) but serializes the GAEB DA-XML
award dialect (``GAEB_DA_XML/DA86/3.2``) instead of ONLV. Format reference:
``datasets/onlv_samples/public/gaeb/GAEBXML_DE.X86`` (DA86) and the GAEB DA86
XSD; the existing minimal projection in
``domains/construction/connectors/connector_gaeb.py`` is superseded for the
API surface by this module (the connector stays for the registry contract).

GAEB DA86 field mapping
-----------------------
Mapped (element for element against the DA86 sample):

- ``<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA86/3.2">`` root.
- ``GAEBInfo``: Version/VersDate fixed 3.2/2013-10, Date/Time generated,
  ProgSystem/ProgName identify Certus.
- ``PrjInfo/NamePrj`` <= StructuredTender.title; ``Cur`` <= currency.
- ``Award/DP`` = 86 (DA86 phase marker); ``AwardInfo/Cur`` <= currency.
- ``Award/OWN/Address/Name1`` <= tender.auftraggeber (omitted when absent).
- ``BoQ/BoQInfo``: Name <= title, Date generated, OutlCompl "AllTxt", the
  BoQBkdn breakdown declaring the 4 group levels + item level (length 2),
  and - only when priced - the ``Totals`` block (Total/TotalNet <=
  PricedLV.nettosumme / nettosumme_nach_nachlass, VAT <=
  umsatzsteuer_percent, VATAmount <= umsatzsteuer, TotalGross <=
  bruttosumme; Angebotssumme excludes Eventualpositionen per the frozen
  money rules).
- Hierarchy: each of HG/OG/LG/ULG becomes a nested ``BoQCtgy`` with
  ``RNoPart`` <= node.code and ``LblTx/span`` <= node.bezeichnung (DA86
  categories nest recursively, deeper than the 2 levels the samples use).
- ``Itemlist/Item`` per position, grouped under its ULG exactly like the
  ONLV exporter nests ``Positionen``:
  - ``RNoPart`` <= ordinal (+ Positionsindex) - the group-local item number.
  - ``Qty`` <= quantity, exactly 3dp; ``QU`` <= unit; Austrian comma format.
  - priced: ``UP`` <= PricedLV unit_price (2dp) and ``IT`` <=
    Positionspreis (quantity x EP, HALF_UP 2dp via the sanctioned
    ``line_total``).
  - ``Description/CompleteText/OutlineText/OutlTxt/TextOutlTxt/span`` <=
    Kurztext verbatim; ``DetailTxt/Text/span`` <= Langtext when present.
  - ``Description/StLNo`` <= lb_reference (the GAEB Std-Leistungsnummer slot
    carries our LB reference, same slot the T01 GAEB parser reads it back
    from).

Intentionally minimal (documented, not forgotten):

- Z-Pos: DA86 award XML has no Z-Positionsflag. A Z-Position exports as a
  normal item in its group; the Z survives only in the .ONLV export.
- Zuschlag: no Basis/Umrechnung counterpart on DA86 award items - the
  Zuschlagsposition exports as a plain item without its basis/percent.
- Positionsart: the four item types have no DA86 attribute; every item
  exports structurally identical.
- Nachlass appears only inside the Totals arithmetic (TotalNet), not as a
  dedicated element.
- Numbers use the Austrian comma (same ``250,000``/``25,50`` convention as
  the ONLV exporter). The strict XSD decimal type prefers a dot; the target
  here is the Austrian award-tooling convention the task mandates.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from domains.construction.export_onlv import ExportGateNotPassedError
from spec.contracts.compliance import ComplianceReport
from spec.contracts.priced import PricedLV, PricedPosition, line_total
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    Position,
    StructuredTender,
)

#: DA86 DA-XML namespace (3.2 revision), matches the X86 samples.
GAEB_NS = "http://www.gaeb.de/GAEB_DA_XML/DA86/3.2"

__all__ = ["GAEB_NS", "ExportGateNotPassedError", "export_gaeb"]


# ---------------------------------------------------------------------------
# Austrian number formatting (Decimal -> DA86 string; mirrors export_onlv)
# ---------------------------------------------------------------------------


def _format_decimal(value: Decimal, places: int = 3) -> str:
    """Format a Decimal to the Austrian GAEB string: comma, no thousands sep."""
    quantized = value.quantize(Decimal(10) ** -places)
    return str(quantized).replace(".", ",")


# ---------------------------------------------------------------------------
# Hierarchy walk (shared by exporter AND verifier so the item order can
# never diverge between the two)
# ---------------------------------------------------------------------------


class _HierarchyTree:
    """Nested lookup over the flat HierarchyNode list (mirror of export_onlv)."""

    def __init__(self, hierarchy: Hierarchy) -> None:
        self._nodes = {n.path: n for n in hierarchy.nodes}

    def roots(self) -> list[HierarchyNode]:
        return [n for n in self._nodes.values() if n.level is HierarchyLevel.HAUPTGRUPPE]

    def children(self, parent_path: tuple[str, ...]) -> list[HierarchyNode]:
        return [n for n in self._nodes.values() if n.parent_path == parent_path]


def walk_ulgs(tender: StructuredTender) -> list[tuple[list[HierarchyNode], list[Position]]]:
    """The HG>OG>LG>ULG chains with their positions, in export order.

    The ONE canonical enumeration: ``export_gaeb`` emits exactly this order
    and ``verify_export`` compares against exactly this order.
    """
    tree = _HierarchyTree(tender.hierarchy)
    ulg_positions: dict[tuple[str, ...], list[Position]] = defaultdict(list)
    for pos in tender.positions:
        ulg_positions[pos.group_path].append(pos)
    out: list[tuple[list[HierarchyNode], list[Position]]] = []
    for hg in tree.roots():
        for og in tree.children(hg.path):
            for lg in tree.children(og.path):
                for ulg in tree.children(lg.path):
                    positions = sorted(ulg_positions.get(ulg.path, []), key=lambda p: p.ordinal)
                    out.append(([hg, og, lg, ulg], positions))
    return out


# ---------------------------------------------------------------------------
# Core export
# ---------------------------------------------------------------------------


def export_gaeb(
    tender: StructuredTender,
    priced_lv: PricedLV | None = None,
    source: str | Path | None = None,
    *,
    export_report: ComplianceReport | None = None,
) -> str:
    """Export a StructuredTender (optionally with prices) to GAEB DA86 XML.

    Args:
        tender: The parsed tender to serialize.
        priced_lv: Optional priced positions. If provided, ``UP``/``IT``
            elements and the ``Totals`` block are written.
        source: Optional file path to write the XML to.
        export_report: Compliance evidence for the write gate.

    Returns:
        The GAEB DA86 XML as a string.

    Raises:
        ExportGateNotPassedError: when ``priced_lv`` is given and the gate is
            not proven passed (no ``export_report`` attached, or its
            ``export_blocked`` is True).

    Note:
        THE WRITE GATE. Unlike the ONLV exporter (which gates only the file
        write because pure string serialization is its T01-inverse test
        path), a priced DA86 is ALWAYS an award-side offer document - so the
        self-gate applies to every priced serialization, string included.
        An unpriced export (``priced_lv=None``) is not a bid file and is not
        gated. The exception is REUSED from ``export_onlv`` (one gate, one
        error type across both export formats).
    """
    if priced_lv is not None:
        _assert_export_gate(export_report)

    price_map: dict[str, PricedPosition] = {}
    if priced_lv is not None:
        for pp in priced_lv.positions:
            price_map[pp.position_number] = pp

    root = ET.Element("GAEB")
    root.set("xmlns", GAEB_NS)

    _build_gaebinfo(root)
    _build_prj_info(root, tender)

    award = ET.SubElement(root, "Award")
    _sub_text(award, "DP", "86")
    award_info = ET.SubElement(award, "AwardInfo")
    _sub_text(award_info, "Cur", tender.currency)
    if tender.auftraggeber:
        own = ET.SubElement(award, "OWN")
        address = ET.SubElement(own, "Address")
        _sub_text(address, "Name1", tender.auftraggeber)

    boq = ET.SubElement(award, "BoQ")
    boq_info = ET.SubElement(boq, "BoQInfo")
    _sub_text(boq_info, "Name", tender.title)
    _sub_text(boq_info, "Date", date.today().isoformat())
    _sub_text(boq_info, "OutlCompl", "AllTxt")
    for _ in range(4):
        _build_boq_bkdn(boq_info, "BoQLevel", 2)
    _build_boq_bkdn(boq_info, "Item", 2)
    if priced_lv is not None:
        _build_totals(boq_info, priced_lv)

    boq_body = ET.SubElement(boq, "BoQBody")
    open_bodies: dict[tuple[str, ...], ET.Element] = {}
    for chain, positions in walk_ulgs(tender):
        parent = boq_body
        for node in chain:
            if node.path not in open_bodies:
                parent = _open_ctgy(parent, open_bodies, node)
            else:
                parent = open_bodies[node.path]
        itemlist = ET.SubElement(parent, "Itemlist")
        for pos in positions:
            itemlist.append(_build_item(pos, price_map.get(pos.position_number)))

    ET.indent(root, space="  ")
    xml_bytes = ET.tostring(root, encoding="unicode", xml_declaration=False)
    xml_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_bytes + "\n"

    if source is not None:
        path = Path(source)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(xml_str, encoding="utf-8")

    return xml_str


def _assert_export_gate(export_report: ComplianceReport | None) -> None:
    """The exporter's own gate (defense in depth): never serialize a priced
    offer without proof the T07 compliance gate passed."""
    if export_report is None:
        raise ExportGateNotPassedError(
            "export refused: no ComplianceReport attached; a priced GAEB "
            "DA86 offer may only be written after the T07 compliance gate "
            "passed"
        )
    if export_report.export_blocked:
        raise ExportGateNotPassedError(
            "export refused: the attached ComplianceReport is "
            "export_blocked (any KO violation blocks the write)"
        )


# ---------------------------------------------------------------------------
# Element builders
# ---------------------------------------------------------------------------


def _build_gaebinfo(root: ET.Element) -> None:
    info = ET.SubElement(root, "GAEBInfo")
    _sub_text(info, "Version", "3.2")
    _sub_text(info, "VersDate", "2013-10")
    now = datetime.now(UTC)
    _sub_text(info, "Date", now.date().isoformat())
    _sub_text(info, "Time", now.time().replace(microsecond=0).isoformat())
    _sub_text(info, "ProgSystem", "Certus")
    _sub_text(info, "ProgName", "Certus LV-Preisengine")


def _build_prj_info(root: ET.Element, tender: StructuredTender) -> None:
    prj = ET.SubElement(root, "PrjInfo")
    _sub_text(prj, "NamePrj", tender.title)
    _sub_text(prj, "Cur", tender.currency)


def _build_boq_bkdn(boq_info: ET.Element, kind: str, length: int) -> None:
    bkdn = ET.SubElement(boq_info, "BoQBkdn")
    _sub_text(bkdn, "Type", kind)
    _sub_text(bkdn, "Length", str(length))
    _sub_text(bkdn, "Num", "Yes")


def _build_totals(boq_info: ET.Element, priced_lv: PricedLV) -> None:
    """The BoQInfo/Totals block from the PricedLV money rules.

    Total/TotalNet: the Angebotssumme netto (Eventualpositionen excluded);
    TotalNet applies a blanket Nachlass when one is recorded; VAT parts
    follow umsatzsteuer_percent HALF_UP to the cent.
    """
    totals = ET.SubElement(boq_info, "Totals")
    vat = priced_lv.umsatzsteuer_percent
    total_net = priced_lv.nettosumme_nach_nachlass
    vat_amount = priced_lv.umsatzsteuer
    _sub_text(totals, "Total", _format_decimal(priced_lv.nettosumme, 2))
    _sub_text(totals, "VAT", _format_decimal(vat, 2))
    _sub_text(totals, "TotalNet", _format_decimal(total_net, 2))
    vat_part = ET.SubElement(totals, "VATPart")
    vat_part.set("VATPcnt", _format_decimal(vat, 2))
    _sub_text(vat_part, "TotalNetPart", _format_decimal(total_net, 2))
    _sub_text(vat_part, "VATAmount", _format_decimal(vat_amount, 2))
    _sub_text(totals, "VATAmount", _format_decimal(vat_amount, 2))
    _sub_text(totals, "TotalGross", _format_decimal(priced_lv.bruttosumme, 2))


def _open_ctgy(
    parent: ET.Element,
    open_bodies: dict[tuple[str, ...], ET.Element],
    node: HierarchyNode,
) -> ET.Element:
    """Open one BoQCtgy (RNoPart + LblTx) and return its BoQBody."""
    ctgy = ET.SubElement(parent, "BoQCtgy")
    ctgy.set("RNoPart", node.code)
    lbl = ET.SubElement(ctgy, "LblTx")
    span = ET.SubElement(lbl, "span")
    span.text = node.bezeichnung
    body = ET.SubElement(ctgy, "BoQBody")
    open_bodies[node.path] = body
    return body


def _build_item(pos: Position, pp: PricedPosition | None) -> ET.Element:
    """Build one DA86 <Item> from a Position (and optional price)."""
    item = ET.Element("Item")
    item.set("RNoPart", pos.ordinal + (pos.index or ""))

    _sub_text(item, "Qty", _format_decimal(pos.quantity, places=3))
    _sub_text(item, "QU", pos.unit)
    if pp is not None:
        _sub_text(item, "UP", _format_decimal(pp.unit_price, places=2))
        _sub_text(item, "IT", _format_decimal(line_total(pos.quantity, pp.unit_price), 2))

    description = ET.SubElement(item, "Description")
    complete = ET.SubElement(description, "CompleteText")
    if pos.langtext:
        detail = ET.SubElement(complete, "DetailTxt")
        text_el = ET.SubElement(detail, "Text")
        span = ET.SubElement(text_el, "span")
        span.text = pos.langtext
    outline = ET.SubElement(complete, "OutlineText")
    outl_txt = ET.SubElement(outline, "OutlTxt")
    text_outl = ET.SubElement(outl_txt, "TextOutlTxt")
    span = ET.SubElement(text_outl, "span")
    span.text = pos.kurztext
    if pos.lb_reference:
        _sub_text(description, "StLNo", pos.lb_reference)

    return item


def _sub_text(parent: ET.Element, tag: str, text: str) -> ET.Element:
    """Add a child element with text content."""
    el = ET.SubElement(parent, tag)
    el.text = text
    return el
