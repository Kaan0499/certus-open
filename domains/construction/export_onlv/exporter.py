"""T09: Export a StructuredTender (optionally with PricedLV prices) to ONLV XML.

This is the INVERSE of T01 parser_onlv. The same XML structure, element names,
and attributes are produced. Pure stdlib xml.etree.ElementTree.

NOTE: T07 compliance gate is applied by the ORCHESTRATOR before export.
The write path is additionally self-gated (defense in depth): a priced
.ONLV is only written when a passed ComplianceReport is attached — the
orchestrator's gate is a convention, this check is the invariant.

Invariants preserved:
- Quantities: exactly 3dp (no rounding, stored as-is from contract).
- Kurztext: verbatim (no truncation, no modification).
- Z-Position flag: ZPos="1" attribute on Position element.
- All four item types: Positionsart attribute.
- 5-level hierarchy: HG/OG/LG/ULG rebuilt from HierarchyNode list.
- PricedLV unit_price: written into <Einheitspreis> element.
- PricedLV sums: an LV-level <Summen> block closes the document
  (Nettosumme/Eventualsumme/NettosummeNachNachlass/Umsatzsteuer/Bruttosumme,
  Eventualpositionen excluded from the Angebotssumme per the frozen money
  rules; NettosummeNachNachlass only when a blanket Nachlass is recorded).
- Zuschlag Basis: written verbatim (a Z prefix is preserved so a
  Zuschlagsposition on a Z-Position round-trips).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from spec.contracts.compliance import ComplianceReport
from spec.contracts.priced import PricedLV, PricedPosition
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    PositionOrigin,
    StructuredTender,
)


class ExportGateNotPassedError(Exception):
    """The write path refused a priced .ONLV export.

    Raised by ``export_onlv(..., source=...)`` when a PricedLV is written
    without a passed ComplianceReport attached. The orchestrator applies the
    T07 gate; this error is the exporter's own defense in depth so a direct
    caller cannot write a non-compliant bid file.
    """


# ---------------------------------------------------------------------------
# Austrian number formatting (Decimal -> ONLV string)
# ---------------------------------------------------------------------------


def _format_decimal(value: Decimal, places: int = 3) -> str:
    """Format a Decimal to ONLV string: Austrian comma, no thousands separator.

    Examples:
        Decimal("250.000") -> "250,000"
        Decimal("12.50")   -> "12,50"
        Decimal("1.000")   -> "1,000"
    """
    quantized = value.quantize(Decimal(10) ** -places)
    s = str(quantized)
    s = s.replace(".", ",")
    return s


# ---------------------------------------------------------------------------
# Positionart mapping (ItemType -> XML attribute value)
# ---------------------------------------------------------------------------

_POSITIONSART_MAP: dict[ItemType, str] = {
    ItemType.GRUNDPOSITION: "Grundposition",
    ItemType.EVENTUALPOSITION: "Eventualposition",
    ItemType.ZUSCHLAGSPOSITION: "Zuschlagsposition",
    ItemType.PAUSCHALPOSITION: "Pauschalposition",
}


# ---------------------------------------------------------------------------
# Hierarchy tree builder
# ---------------------------------------------------------------------------


class _HierarchyTree:
    """Build a nested dict from flat HierarchyNode list for XML generation."""

    def __init__(self, hierarchy: Hierarchy) -> None:
        self._nodes = {n.path: n for n in hierarchy.nodes}

    def roots(self) -> list[HierarchyNode]:
        return [n for n in self._nodes.values() if n.level is HierarchyLevel.HAUPTGRUPPE]

    def children(self, parent_path: tuple[str, ...]) -> list[HierarchyNode]:
        return [n for n in self._nodes.values() if n.parent_path == parent_path]

    def node_for(self, path: tuple[str, ...]) -> HierarchyNode | None:
        return self._nodes.get(path)


# ---------------------------------------------------------------------------
# Core export
# ---------------------------------------------------------------------------


def export_onlv(
    tender: StructuredTender,
    priced_lv: PricedLV | None = None,
    source: str | Path | None = None,
    *,
    export_report: ComplianceReport | None = None,
) -> str:
    """Export a StructuredTender (optionally with prices) to ONLV XML string.

    Args:
        tender: The parsed tender to serialize.
        priced_lv: Optional priced positions. If provided, <Einheitspreis>
            elements are written alongside each position's data.
        source: Optional file path to write the XML to. If None, only the
            string is returned.
        export_report: Compliance evidence for the write gate. Required to
            write a priced bid file (see below).

    Returns:
        The ONLV XML as a string.

    Raises:
        ExportGateNotPassedError: when ``source`` is given, ``priced_lv`` is
            given, and the write gate is not proven passed (no
            ``export_report`` attached, or its ``export_blocked`` is True).

    Note:
        THE WRITE GATE. The T07 compliance gate is applied by the
        ORCHESTRATOR before export; this function enforces it a second time
        at the write itself (defense in depth): a priced .ONLV is only
        written when ``export_report`` is a passed ComplianceReport. Pure
        string serialization (``source=None``) is ungated — it writes
        nothing. An unpriced export (``priced_lv=None``) is not a bid file
        and is not gated.
    """
    # Build price lookup if priced_lv provided
    price_map: dict[str, PricedPosition] = {}
    if priced_lv is not None:
        for pp in priced_lv.positions:
            price_map[pp.position_number] = pp

    # -- Root element ------------------------------------------------------
    root = ET.Element("ONLV")
    # FINDING B (fixed): write the version attribute ONLY when declared.
    # Normalising ``None -> "A2063"`` here made R8 report a spurious
    # 'onlv_version mismatch' on the next round-trip (re-parse read
    # "A2063" while the source tender had None). Preserving None
    # symmetrically (attribute absent -> parser reads None) keeps R8 in
    # agreement for both declared and undeclared versions.
    if tender.onlv_version:
        root.set("version", tender.onlv_version)
    root.set("sprachcode", "de")

    # -- Header (Kopf) -----------------------------------------------------
    kopf = ET.SubElement(root, "Kopf")
    _sub_text(kopf, "Bezeichnung", tender.title)
    if tender.auftraggeber:
        _sub_text(kopf, "Auftraggeber", tender.auftraggeber)
    _sub_text(kopf, "Waehrung", tender.currency)

    # -- Group hierarchy (Hauptgruppen -> ... -> Unterleistungsgruppen) ------
    tree = _HierarchyTree(tender.hierarchy)

    # Build a map: ULG path -> list of positions
    ulg_positions: dict[tuple[str, ...], list[Position]] = defaultdict(list)
    for pos in tender.positions:
        ulg_positions[pos.group_path].append(pos)

    hg_container = ET.SubElement(root, "Hauptgruppen")
    for hg in tree.roots():
        hg_el = _build_group_element(hg)
        hg_container.append(hg_el)

        og_children = tree.children(hg.path)
        if og_children:
            og_container = ET.SubElement(hg_el, "Obergruppen")
            for og in og_children:
                og_el = _build_group_element(og)
                og_container.append(og_el)

                lg_children = tree.children(og.path)
                if lg_children:
                    lg_container = ET.SubElement(og_el, "Leistungsgruppen")
                    for lg in lg_children:
                        lg_el = _build_group_element(lg)
                        lg_container.append(lg_el)

                        ulg_children = tree.children(lg.path)
                        if ulg_children:
                            ulg_container = ET.SubElement(lg_el, "Unterleistungsgruppen")
                            for ulg in ulg_children:
                                ulg_el = _build_group_element(ulg)
                                ulg_container.append(ulg_el)

                                # Positions under this ULG
                                positions = ulg_positions.get(ulg.path, [])
                                if positions:
                                    pos_container = ET.SubElement(ulg_el, "Positionen")
                                    for pos in sorted(positions, key=lambda p: p.ordinal):
                                        pos_el = _build_position_element(pos, price_map)
                                        pos_container.append(pos_el)

    # -- LV-level sums (Angebotssumme) ---------------------------------------
    # Written only for a priced export (an unpriced LV has no sums to state)
    # and only from the frozen PricedLV money rules - never recomputed here.
    if priced_lv is not None:
        summen = ET.SubElement(root, "Summen")
        _sub_text(summen, "Nettosumme", _format_decimal(priced_lv.nettosumme, places=2))
        _sub_text(summen, "Eventualsumme", _format_decimal(priced_lv.eventual_summe, places=2))
        if priced_lv.nachlass_percent is not None:
            _sub_text(
                summen,
                "NettosummeNachNachlass",
                _format_decimal(priced_lv.nettosumme_nach_nachlass, places=2),
            )
        _sub_text(summen, "Umsatzsteuer", _format_decimal(priced_lv.umsatzsteuer, places=2))
        _sub_text(summen, "Bruttosumme", _format_decimal(priced_lv.bruttosumme, places=2))

    # -- Serialize to string ------------------------------------------------
    ET.indent(root, space="  ")
    xml_bytes = ET.tostring(root, encoding="unicode", xml_declaration=False)
    xml_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_bytes + "\n"

    # -- Write to file if requested -----------------------------------------
    if source is not None:
        _assert_export_gate(priced_lv, export_report)
        path = Path(source)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(xml_str, encoding="utf-8")

    return xml_str


def _assert_export_gate(
    priced_lv: PricedLV | None,
    export_report: ComplianceReport | None,
) -> None:
    """The exporter's own gate: never write a priced bid file without proof
    the T07 compliance gate passed. The orchestrator's gate is convention;
    this check makes it an invariant of the write path."""
    if priced_lv is None:
        return
    if export_report is None:
        raise ExportGateNotPassedError(
            "export refused: no ComplianceReport attached; a priced .ONLV "
            "may only be written after the T07 compliance gate passed"
        )
    if export_report.export_blocked:
        raise ExportGateNotPassedError(
            "export refused: the attached ComplianceReport is "
            "export_blocked (any KO violation blocks the write)"
        )


# ---------------------------------------------------------------------------
# Element builders
# ---------------------------------------------------------------------------


def _sub_text(parent: ET.Element, tag: str, text: str) -> ET.Element:
    """Add a child element with text content."""
    el = ET.SubElement(parent, tag)
    el.text = text
    return el


def _sub_container(parent: ET.Element, tag: str) -> ET.Element:
    """Add a container element (no text, just children)."""
    return ET.SubElement(parent, tag)


def _build_group_element(node: HierarchyNode) -> ET.Element:
    """Build an HG/OG/LG/ULG XML element from a HierarchyNode."""
    tag_map = {
        HierarchyLevel.HAUPTGRUPPE: "Hauptgruppe",
        HierarchyLevel.OBERGRUPPE: "Obergruppe",
        HierarchyLevel.LEISTUNGSGRUPPE: "Leistungsgruppe",
        HierarchyLevel.UNTERLEISTUNGSGRUPPE: "Unterleistungsgruppe",
    }
    tag = tag_map[node.level]
    el = ET.Element(tag)
    el.set("Nr", node.code)
    el.set("Bezeichnung", node.bezeichnung)
    return el


def _build_position_element(
    pos: Position,
    price_map: dict[str, PricedPosition],
) -> ET.Element:
    """Build a <Position> XML element from a Position (and optional price)."""
    el = ET.Element("Position")
    el.set("Nr", pos.ordinal)

    # FINDING A (fixed): write the Positionsindex (Idx attribute) when set.
    # The T01 parser reconstructs a position number as
    # group_path + ordinal + index, so an indexed position (01.01.01.01.01A)
    # only round-trips when Idx is serialised. Previously the index was
    # silently dropped and R8 (round-trip) reported the mismatch.
    if pos.index:
        el.set("Idx", pos.index)

    # Positionsart
    art = _POSITIONSART_MAP.get(pos.item_type, "Grundposition")
    el.set("Positionsart", art)

    # Z-Position flag
    if pos.is_z_position:
        el.set("ZPos", "1")

    # Origin marker (E4): '+' (Ergänzungsposition) must survive the round
    # trip. The contract models 'Z' via ZPos, but '+' has no boolean of its
    # own — an Ergänzungsposition is NOT freely formulated — so the marker
    # round-trips as its own attribute, which the T01 legacy parser reads
    # back (the real-A2063 grammar carries it in <herkunftskennzeichen>).
    if pos.origin is PositionOrigin.ERGAENZUNG:
        el.set("Herkunft", "+")

    # Child elements
    _sub_text(el, "Kurztext", pos.kurztext)

    if pos.langtext:
        _sub_text(el, "Langtext", pos.langtext)

    _sub_text(el, "Menge", _format_decimal(pos.quantity, places=3))
    _sub_text(el, "Einheit", pos.unit)

    # LB reference (not for Z-Positionen)
    if pos.lb_reference:
        _sub_text(el, "LBRef", pos.lb_reference)

    # Zuschlag basis: verbatim reference to the surcharged position. The
    # Z prefix is preserved — the T01 parser validates the basis against the
    # tender's position numbers, so a Zuschlagsposition on a Z-Position must
    # carry the Z-prefixed number to round-trip.
    if pos.zuschlag_basis:
        _sub_text(el, "Basis", pos.zuschlag_basis)

    if pos.zuschlag_percent is not None:
        _sub_text(el, "ZuschlagProzent", _format_decimal(pos.zuschlag_percent, places=2))

    # Unit price from PricedLV (if available)
    pp = price_map.get(pos.position_number)
    if pp is not None:
        _sub_text(el, "Einheitspreis", _format_decimal(pp.unit_price, places=2))

    return el
