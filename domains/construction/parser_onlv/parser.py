"""Deterministic ÖNORM A 2063 .ONLV XML parser.

Pure stdlib XML — no ML, no LLM, no external parsing libraries.
Produces a validated ``StructuredTender`` plus an ``ExtractionResult``.

ÖNORM A 2063 XML element mapping
---------------------------------
Root:       <ONLV version="A2063" sprachcode="de">
Header:     <Kopf> → <Bezeichnung>, <Auftraggeber>, <Währung>
Groups:     <Hauptgruppen>/<Hauptgruppe Nr="01" Bezeichnung="...">
              → <Obergruppen>/<Obergruppe Nr="01" ...>
                → <Leistungsgruppen>/<Leistungsgruppe Nr="01" ...>
                  → <Unterleistungsgruppen>/<Unterleistungsgruppe Nr="01" ...>
Positions:  <Positionen>/<Position Nr="01" Positionsart="..." ZPos="1">
              <Kurztext>, <Langtext>, <Menge>, <Einheit>,
              <LBRef>, <Basis>, <ZuschlagProzent>
"""

from __future__ import annotations

import dataclasses
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, DecimalException
from pathlib import Path
from typing import Any
from urllib.parse import quote

from spec.contracts.base import KURZTEXT_MAX_LEN, Citation, new_id
from spec.contracts.extraction import (
    ExtractedField,
    ExtractionResult,
    SourceFormat,
)
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    PositionOrigin,
    PriceStatus,
    StructuredTender,
)

from .dialects import DialectInfo, ONLVDialect, detect_dialect
from .errors import (
    ONLVContractEscalationError,
    ONLVFieldError,
    ONLVMalformedError,
    ONLVSchemaError,
    ONLVUnsupportedDialectError,
)
from .normalize import normalize_onlv_document
from .secure_xml import fromstring_secure

# ---------------------------------------------------------------------------
# XPath helpers
# ---------------------------------------------------------------------------


def _xpath_for(element: ET.Element, ancestors: list[ET.Element]) -> str:
    """Build a human-readable XPath-like locator for an XML element."""
    parts: list[str] = []
    for anc in ancestors:
        tag = anc.tag
        nr = anc.get("Nr", "")
        parts.append(f"{tag}[@Nr='{nr}']" if nr else tag)
    tag = element.tag
    nr = element.get("Nr", "")
    parts.append(f"{tag}[@Nr='{nr}']" if nr else tag)
    return "/" + "/".join(parts)


def _child_text(parent: ET.Element, tag: str) -> str | None:
    """Return stripped text of a child element, or ``None``."""
    el = parent.find(tag)
    if el is None or el.text is None:
        return None
    return el.text.strip()


# ---------------------------------------------------------------------------
# Quantity parsing (Austrian comma -> Decimal, scale enforced by contract)
# ---------------------------------------------------------------------------


def _parse_decimal(raw: str) -> Decimal:
    """Parse an ÖNORM numeric string (Austrian comma) into a ``Decimal``."""
    import re as _re

    s = _re.sub(r"[\s'\u00a0]", "", raw.strip())
    if not s:
        raise ValueError("empty numeric string")
    last_comma = s.rfind(",")
    last_dot = s.rfind(".")
    if last_comma >= 0 and last_dot >= 0:
        # German convention 1.234,567 vs Anglo 1,234.567 — decided by which
        # separator appears LAST (the decimal separator wins).
        s = s.replace(".", "").replace(",", ".") if last_comma > last_dot else s.replace(",", "")
    elif last_comma >= 0:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except (DecimalException, ValueError) as exc:
        raise ValueError(f"not a valid number: {raw!r}") from exc


def _decimal_places(value: Decimal) -> int | None:
    """Number of fractional digits of a finite ``Decimal``, or ``None`` for a
    non-finite value (NaN/Infinity).

    ``_parse_decimal`` accepts strings such as ``"Infinity"``/``"NaN"`` which
    yield Decimal specials; their ``as_tuple().exponent`` is a string literal
    (``'n'``/``'N'``/``'F'``) rather than an int. Callers treat ``None`` as a
    contract conflict (a non-finite quantity is escalated, never fabricated)
    instead of crashing on the unsupported ``-exponent`` arithmetic.
    """
    if not value.is_finite():
        return None
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):
        return None
    return max(0, -exponent)


# ---------------------------------------------------------------------------
# Item-type mapping
# ---------------------------------------------------------------------------

_POSITIONSART_MAP: dict[str, ItemType] = {
    "Grundposition": ItemType.GRUNDPOSITION,
    "Eventualposition": ItemType.EVENTUALPOSITION,
    "Zuschlagsposition": ItemType.ZUSCHLAGSPOSITION,
    "Pauschalposition": ItemType.PAUSCHALPOSITION,
}


def _resolve_positionsart(raw: str, xpath: str) -> ItemType:
    """Map an ÖNORM Positionsart string to the ItemType enum.

    Unknown values raise ``ONLVFieldError`` — never silently default.
    """
    normalised = raw.strip()
    if normalised not in _POSITIONSART_MAP:
        raise ONLVFieldError(
            "item_type",
            xpath,
            f"unknown Positionsart {normalised!r}; expected one of {sorted(_POSITIONSART_MAP)}",
        )
    return _POSITIONSART_MAP[normalised]


# ---------------------------------------------------------------------------
# Position element parser — returns kwargs dict for contract Position
# ---------------------------------------------------------------------------


def _parse_position_element(
    pos_el: ET.Element,
    xpath: str,
    source_document_id: str,
) -> dict[str, Any]:
    """Extract all fields from a <Position> XML element.

    Returns a dict suitable for ``Position(**kwargs)``.
    The caller must inject the four-level group path and ordinal.
    """
    # -- Mandatory short fields -------------------------------------------
    raw_kurztext = _child_text(pos_el, "Kurztext")
    if raw_kurztext is None:
        raise ONLVFieldError("kurztext", xpath, "<Kurztext> is mandatory")
    if len(raw_kurztext) > KURZTEXT_MAX_LEN:
        raise ONLVFieldError(
            "kurztext",
            xpath,
            f"<Kurztext> is {len(raw_kurztext)} chars, "
            f"exceeds ÖNORM limit of {KURZTEXT_MAX_LEN}: {raw_kurztext!r}",
        )
    if "\n" in raw_kurztext or "\r" in raw_kurztext:
        raise ONLVFieldError(
            "kurztext",
            xpath,
            "<Kurztext> must be a single line; use <Langtext> for detail",
        )

    raw_menge = _child_text(pos_el, "Menge")
    if raw_menge is None:
        raise ONLVFieldError("quantity", xpath, "<Menge> is mandatory")
    try:
        quantity = _parse_decimal(raw_menge)
    except ValueError as exc:
        raise ONLVFieldError("quantity", xpath, str(exc)) from exc

    raw_einheit = _child_text(pos_el, "Einheit")
    if raw_einheit is None:
        raise ONLVFieldError("unit", xpath, "<Einheit> is mandatory")
    unit = raw_einheit.strip()

    # -- Positionsart ----------------------------------------------------
    raw_art = pos_el.get("Positionsart")
    if raw_art is None:
        raise ONLVFieldError("item_type", xpath, "Positionsart attribute is mandatory")
    item_type = _resolve_positionsart(raw_art, xpath)

    # -- Optional fields -------------------------------------------------
    raw_langtext = _child_text(pos_el, "Langtext")
    raw_lbref = _child_text(pos_el, "LBRef")
    raw_basis = _child_text(pos_el, "Basis")
    raw_zuschlag_pct = _child_text(pos_el, "ZuschlagProzent")

    # -- Z-Position detection --------------------------------------------
    zpos_attr = pos_el.get("ZPos", "").strip()
    is_z_position = zpos_attr in ("1", "true", "True", "TRUE")

    # -- Origin marker (herkunftskennzeichen, E4) -------------------------
    # The T09 exporter writes '+' as a Herkunft attribute ("Z" is already
    # carried by ZPos="1"). Values outside the XSD's closed enumeration
    # {'+', 'Z'}, or a marker contradicting the ZPos flag, are typed field
    # errors — never dropped and never coerced.
    raw_herkunft = (pos_el.get("Herkunft") or "").strip() or None
    origin: PositionOrigin | None = None
    if raw_herkunft is not None and raw_herkunft not in ("+", "Z"):
        raise ONLVFieldError(
            "origin",
            xpath,
            f"unknown Herkunft marker {raw_herkunft!r}; expected '+' or 'Z' "
            f"(XSD herkunftskennzeichen.type closed enumeration)",
        )
    if raw_herkunft == "+" and is_z_position:
        raise ONLVFieldError(
            "origin",
            xpath,
            "Herkunft='+' (Ergänzungsposition) contradicts ZPos='1' (Z-Position)",
        )
    if raw_herkunft == "Z":
        # The marker is the file's own statement: an explicit 'Z' without
        # the boolean flag still means a Z-Position.
        is_z_position = True
        origin = PositionOrigin.Z_POSITION
    elif raw_herkunft == "+":
        origin = PositionOrigin.ERGAENZUNG

    # -- Zuschlagsposition surcharge basis -------------------------------
    zuschlag_basis: str | None = None
    zuschlag_percent: Decimal | None = None
    if item_type is ItemType.ZUSCHLAGSPOSITION:
        if raw_basis is None or not raw_basis.strip():
            raise ONLVFieldError(
                "zuschlag_basis",
                xpath,
                "Zuschlagsposition requires a <Basis> element",
            )
        zuschlag_basis = raw_basis.strip()
        if raw_zuschlag_pct is not None:
            try:
                zuschlag_percent = _parse_decimal(raw_zuschlag_pct)
            except ValueError as exc:
                raise ONLVFieldError("zuschlag_percent", xpath, str(exc)) from exc

    # -- Citation --------------------------------------------------------
    citation = Citation(
        source_document_id=source_document_id,
        clause=xpath,
    )

    # -- Build kwargs dict -----------------------------------------------
    result: dict[str, Any] = {
        "kurztext": raw_kurztext,
        "quantity": quantity,
        "unit": unit,
        "item_type": item_type,
        "is_z_position": is_z_position,
        "origin": origin,
        "citation": citation,
    }
    if raw_langtext:
        result["langtext"] = raw_langtext
    if raw_lbref:
        result["lb_reference"] = raw_lbref.strip()
    if zuschlag_basis:
        result["zuschlag_basis"] = zuschlag_basis
    if zuschlag_percent is not None:
        result["zuschlag_percent"] = zuschlag_percent

    return result


# ---------------------------------------------------------------------------
# Hierarchy + Position extraction from nested groups
# ---------------------------------------------------------------------------

_GROUP_ORDER: list[tuple[str, str, HierarchyLevel]] = [
    ("Hauptgruppen", "Hauptgruppe", HierarchyLevel.HAUPTGRUPPE),
    ("Obergruppen", "Obergruppe", HierarchyLevel.OBERGRUPPE),
    ("Leistungsgruppen", "Leistungsgruppe", HierarchyLevel.LEISTUNGSGRUPPE),
    ("Unterleistungsgruppen", "Unterleistungsgruppe", HierarchyLevel.UNTERLEISTUNGSGRUPPE),
]


def _walk_hierarchy(
    parent_el: ET.Element,
    ancestors: list[ET.Element],
    path_so_far: tuple[str, ...],
    source_document_id: str,
    nodes: list[HierarchyNode],
    positions_raw: list[tuple[tuple[str, ...], ET.Element]],
) -> None:
    """Recursively walk the ÖNORM group hierarchy.

    For each nesting level, we look for the corresponding container tag
    (e.g. ``<Hauptgruppen>`` inside the root, ``<Obergruppen>`` inside
    a ``<Hauptgruppe>``, etc.).
    """
    for container_tag, elem_tag, level in _GROUP_ORDER:
        container = parent_el.find(container_tag)
        if container is None:
            continue
        for grp_el in container:
            if grp_el.tag != elem_tag:
                continue

            nr = grp_el.get("Nr")
            if nr is None:
                raise ONLVSchemaError(
                    f"<{elem_tag}> at {_xpath_for(grp_el, ancestors)} is missing the Nr attribute"
                )
            nr = nr.strip()

            bezeichnung = grp_el.get("Bezeichnung", "").strip()
            if not bezeichnung:
                bezeichnung = _child_text(grp_el, "Bezeichnung") or ""
            bezeichnung_display = bezeichnung[:KURZTEXT_MAX_LEN] or f"Level {level}"

            current_path = (*path_so_far, nr)
            citation = Citation(
                source_document_id=source_document_id,
                clause=_xpath_for(grp_el, ancestors),
            )

            nodes.append(
                HierarchyNode(
                    level=level,
                    path=current_path,
                    bezeichnung=bezeichnung_display,
                    citation=citation,
                )
            )

            # At ULG level (4), collect position elements
            if level is HierarchyLevel.UNTERLEISTUNGSGRUPPE:
                pos_container = grp_el.find("Positionen")
                if pos_container is not None:
                    for pos_el in pos_container:
                        if pos_el.tag == "Position":
                            positions_raw.append((current_path, pos_el))

            # Recurse ONE level deeper: the next group level lives inside
            # this element (not at the same level).
            _walk_single_level(
                grp_el,
                [*ancestors, grp_el],
                current_path,
                source_document_id,
                nodes,
                positions_raw,
            )
            break  # only one nesting level per container tag
        else:
            continue
        break  # found and processed the container — stop searching this level


def _walk_single_level(
    parent_el: ET.Element,
    ancestors: list[ET.Element],
    path_so_far: tuple[str, ...],
    source_document_id: str,
    nodes: list[HierarchyNode],
    positions_raw: list[tuple[tuple[str, ...], ET.Element]],
) -> None:
    """Process exactly one nesting level and recurse for the next."""
    for container_tag, elem_tag, level in _GROUP_ORDER:
        container = parent_el.find(container_tag)
        if container is None:
            continue
        for grp_el in container:
            if grp_el.tag != elem_tag:
                continue

            nr = grp_el.get("Nr")
            if nr is None:
                raise ONLVSchemaError(
                    f"<{elem_tag}> at {_xpath_for(grp_el, ancestors)} is missing the Nr attribute"
                )
            nr = nr.strip()

            bezeichnung = grp_el.get("Bezeichnung", "").strip()
            if not bezeichnung:
                bezeichnung = _child_text(grp_el, "Bezeichnung") or ""
            bezeichnung_display = bezeichnung[:KURZTEXT_MAX_LEN] or f"Level {level}"

            current_path = (*path_so_far, nr)
            citation = Citation(
                source_document_id=source_document_id,
                clause=_xpath_for(grp_el, ancestors),
            )

            nodes.append(
                HierarchyNode(
                    level=level,
                    path=current_path,
                    bezeichnung=bezeichnung_display,
                    citation=citation,
                )
            )

            # At ULG level, collect position elements
            if level is HierarchyLevel.UNTERLEISTUNGSGRUPPE:
                pos_container = grp_el.find("Positionen")
                if pos_container is not None:
                    for pos_el in pos_container:
                        if pos_el.tag == "Position":
                            positions_raw.append((current_path, pos_el))

            # Recurse: the next group level is nested inside this element.
            # Find which level index we are at and try the next one.
            next_levels = [(ct, et, lv) for ct, et, lv in _GROUP_ORDER if lv > level]
            if next_levels:
                next_ct, next_et, next_lv = next_levels[0]
                next_container = grp_el.find(next_ct)
                if next_container is not None:
                    _process_level(
                        next_container,
                        next_et,
                        next_lv,
                        grp_el,
                        [*ancestors, grp_el],
                        current_path,
                        source_document_id,
                        nodes,
                        positions_raw,
                    )


def _process_level(
    container: ET.Element,
    elem_tag: str,
    level: HierarchyLevel,
    parent_el: ET.Element,
    ancestors: list[ET.Element],
    path_so_far: tuple[str, ...],
    source_document_id: str,
    nodes: list[HierarchyNode],
    positions_raw: list[tuple[tuple[str, ...], ET.Element]],
) -> None:
    """Process elements of one hierarchy level and recurse for the next."""
    for grp_el in container:
        if grp_el.tag != elem_tag:
            continue

        nr = grp_el.get("Nr")
        if nr is None:
            raise ONLVSchemaError(
                f"<{elem_tag}> at {_xpath_for(grp_el, ancestors)} is missing the Nr attribute"
            )
        nr = nr.strip()

        bezeichnung = grp_el.get("Bezeichnung", "").strip()
        if not bezeichnung:
            bezeichnung = _child_text(grp_el, "Bezeichnung") or ""
        bezeichnung_display = bezeichnung[:KURZTEXT_MAX_LEN] or f"Level {level}"

        current_path = (*path_so_far, nr)
        citation = Citation(
            source_document_id=source_document_id,
            clause=_xpath_for(grp_el, ancestors),
        )

        nodes.append(
            HierarchyNode(
                level=level,
                path=current_path,
                bezeichnung=bezeichnung_display,
                citation=citation,
            )
        )

        # At ULG level, collect position elements
        if level is HierarchyLevel.UNTERLEISTUNGSGRUPPE:
            pos_container = grp_el.find("Positionen")
            if pos_container is not None:
                for pos_el in pos_container:
                    if pos_el.tag == "Position":
                        positions_raw.append((current_path, pos_el))
            continue  # ULG has no deeper group levels

        # Find the next group level for this nesting depth
        next_level_map = {
            HierarchyLevel.HAUPTGRUPPE: ("Obergruppen", "Obergruppe", HierarchyLevel.OBERGRUPPE),
            HierarchyLevel.OBERGRUPPE: (
                "Leistungsgruppen",
                "Leistungsgruppe",
                HierarchyLevel.LEISTUNGSGRUPPE,
            ),
            HierarchyLevel.LEISTUNGSGRUPPE: (
                "Unterleistungsgruppen",
                "Unterleistungsgruppe",
                HierarchyLevel.UNTERLEISTUNGSGRUPPE,
            ),
        }
        if level in next_level_map:
            nxt_ct, nxt_et, nxt_lv = next_level_map[level]
            nxt_container = grp_el.find(nxt_ct)
            if nxt_container is not None:
                _process_level(
                    nxt_container,
                    nxt_et,
                    nxt_lv,
                    grp_el,
                    [*ancestors, grp_el],
                    current_path,
                    source_document_id,
                    nodes,
                    positions_raw,
                )


# ---------------------------------------------------------------------------
# Top-level group walk
# ---------------------------------------------------------------------------


def _walk_groups(
    root: ET.Element,
    source_document_id: str,
) -> tuple[list[HierarchyNode], list[tuple[tuple[str, ...], ET.Element]]]:
    """Walk <Hauptgruppen> -> ... -> <Positionen> and return nodes + raw positions."""
    nodes: list[HierarchyNode] = []
    positions_raw: list[tuple[tuple[str, ...], ET.Element]] = []

    hg_container = root.find("Hauptgruppen")
    if hg_container is None:
        raise ONLVSchemaError("missing <Hauptgruppen> element")

    for hg_el in hg_container:
        if hg_el.tag != "Hauptgruppe":
            continue

        nr = hg_el.get("Nr")
        if nr is None:
            raise ONLVSchemaError(
                f"<Hauptgruppe> at {_xpath_for(hg_el, [])} is missing the Nr attribute"
            )
        nr = nr.strip()

        bezeichnung = hg_el.get("Bezeichnung", "").strip()
        if not bezeichnung:
            bezeichnung = _child_text(hg_el, "Bezeichnung") or ""
        bezeichnung_display = bezeichnung[:KURZTEXT_MAX_LEN] or "HG"

        current_path = (nr,)
        citation = Citation(
            source_document_id=source_document_id,
            clause=_xpath_for(hg_el, []),
        )

        nodes.append(
            HierarchyNode(
                level=HierarchyLevel.HAUPTGRUPPE,
                path=current_path,
                bezeichnung=bezeichnung_display,
                citation=citation,
            )
        )

        # Process Obergruppen inside this Hauptgruppe
        og_container = hg_el.find("Obergruppen")
        if og_container is not None:
            _process_level(
                og_container,
                "Obergruppe",
                HierarchyLevel.OBERGRUPPE,
                hg_el,
                [hg_el],
                current_path,
                source_document_id,
                nodes,
                positions_raw,
            )

    return nodes, positions_raw


# ---------------------------------------------------------------------------
# REAL ÖNORM A 2063 grammar (lowercase namespaced <onlv>, official XSD)
# ---------------------------------------------------------------------------

#: Namespace prefix shared by every official A2063 edition (2009/2011/2015/2021).
_REAL_NS_PREFIX = "http://www.oenorm.at/schema/A2063/"

#: Real pzzv branch -> contract ItemType (best-effort semantic mapping;
#: the real taxonomy is orthogonal to the contract's, see WS-1 report).
_REAL_PZZV_TO_ITEM: dict[str, ItemType] = {
    "normalposition": ItemType.GRUNDPOSITION,
    "normalposition_einer_variante": ItemType.GRUNDPOSITION,
    "wahlposition": ItemType.EVENTUALPOSITION,
    "eventualposition": ItemType.EVENTUALPOSITION,
}


def _local_name(tag: str) -> str:
    """Strip the ``{namespace}`` prefix from an XML tag."""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _ns(tag: str) -> str:
    """Return the namespace of a namespaced tag, or ``""``."""
    if tag.startswith("{") and "}" in tag:
        return tag[1:].split("}", 1)[0]
    return ""


def _is_real_a2063_root(tag: str) -> bool:
    """True for a real A2063 root: local name ``onlv`` in the A2063 namespace."""
    return _local_name(tag) == "onlv" and _ns(tag).startswith(_REAL_NS_PREFIX)


def _children_ns(parent: ET.Element, name: str) -> list[ET.Element]:
    """All direct children with the given local element name (any namespace)."""
    return [c for c in parent if _local_name(c.tag) == name]


def _child_ns(parent: ET.Element, name: str) -> ET.Element | None:
    """First direct child with the given local element name, or None."""
    for c in parent:
        if _local_name(c.tag) == name:
            return c
    return None


def _text_ns(el: ET.Element | None) -> str | None:
    """Stripped text of an element, or None."""
    if el is None or el.text is None:
        return None
    text = el.text.strip()
    return text or None


@dataclasses.dataclass
class RealA2063Position:
    """One real leaf position (folgeposition / ungeteilteposition).

    Fields are raw real-data values, unnormalized, for the structural scan.
    """

    lg_nr: str
    ulg_nr: str
    gtnr_nr: str  # grundtextnr nr (ordinal in contract terms)
    ftnr: str | None  # folgetext position letter (index in contract terms)
    stichwort: str  # Kurztext, <= 60 chars per XSD text60
    langtext: str | None
    einheit: str
    lvmenge: str
    pzzv: str | None  # branch element of <pzzv>, e.g. "normalposition"
    herkunftskennzeichen: str | None  # "Z", "+", or None


@dataclasses.dataclass
class RealA2063Scan:
    """Structural scan of a real A2063 file (ground-truth validation).

    Produced by ``scan_real_a2063`` — the parser reading reality, before any
    frozen-contract constraints are applied.
    """

    source_document_id: str
    onlv_version: str | None  # namespace date, e.g. "2021-03-01"
    programmsystem: str | None
    title: str | None
    title_element: str | None  # "vorhaben" | "lvbezeichnung" | None
    auftraggeber: str | None
    currency: str
    body_element: str | None  # "entwurfs-lv" | "ausschreibungs-lv"
    lgs: list[tuple[str, str]]  # (nr, ueberschrift)
    ulgs: list[tuple[str, str, str]]  # (owner_lg_nr, nr, ueberschrift) — real codes, alphanumeric
    positions: list[RealA2063Position]

    @property
    def position_count(self) -> int:
        return len(self.positions)

    @property
    def ulg_codes(self) -> set[str]:
        return {u[1] for u in self.ulgs}


def scan_real_a2063(
    source: str | Path,
    source_document_id: str | None = None,
) -> RealA2063Scan:
    """Read a real ÖNORM A 2063 file structurally, without contract mapping.

    This is the ground-truth reading path: it accepts the BOM-prefixed,
    lowercase, namespaced ``<onlv>`` root and the official
    ``entwurfs-lv / gliederung-lg / lg / ulg / positionen / grundtextnr``
    structure. No frozen-contract invariant is applied — a scan succeeds even
    for files whose real codes (e.g. alphanumeric ULG) the contract cannot
    represent.
    """
    raw, sid = _load_xml_source(source, source_document_id)
    root = fromstring_secure(raw)
    if not _is_real_a2063_root(root.tag):
        raise ONLVSchemaError(f"expected a real A2063 <onlv> root, got <{root.tag}>")
    return _scan_real(root, sid)


def _load_xml_source(
    source: str | Path,
    source_document_id: str | None,
) -> tuple[str, str]:
    """Decode a path or string to XML text (BOM tolerant) + a document id."""
    if isinstance(source, Path):
        raw_bytes = source.read_bytes()
        if source_document_id is None:
            source_document_id = f"onlv_{quote(source.stem, safe='')}"
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ONLVMalformedError(f"file {source} is not valid UTF-8: {exc}") from exc
    else:
        text = source
    if source_document_id is None:
        source_document_id = new_id("onlv")
    text = text.removeprefix("\ufeff")
    return text, source_document_id


def _scan_real(root: ET.Element, source_document_id: str) -> RealA2063Scan:
    """Walk the real A2063 tree and return the raw structural scan."""
    ns = _ns(root.tag)

    onlv_version: str | None = None
    if ns.startswith(_REAL_NS_PREFIX):
        onlv_version = ns[len(_REAL_NS_PREFIX) :] or None

    programmsystem = None
    md = _child_ns(root, "metadaten")
    if md is not None:
        programmsystem = _text_ns(_child_ns(md, "programmsystem"))

    title: str | None = None
    title_element: str | None = None
    auftraggeber: str | None = None
    currency = "EUR"
    body_element: str | None = None

    lgs: list[tuple[str, str]] = []
    ulgs: list[tuple[str, str, str]] = []
    positions: list[RealA2063Position] = []

    # A real A2063 file carries its body in exactly one of these containers:
    # ``entwurfs-lv`` (Entwurfs-LV, the common manufacturer template) or
    # ``ausschreibungs-lv`` (Ausschreibungs-LV, the bid document — used by the
    # real MUSTER-BAUDER file). Both share the same kenndaten/gliederung-*
    # structure.
    body = _child_ns(root, "entwurfs-lv")
    body_element = "entwurfs-lv"
    if body is None:
        body = _child_ns(root, "ausschreibungs-lv")
        body_element = "ausschreibungs-lv"
    if body is not None:
        kenndaten = _child_ns(body, "kenndaten")
        if kenndaten is not None:
            vorhaben_text = _text_ns(_child_ns(kenndaten, "vorhaben"))
            lvbezeichnung_text = _text_ns(_child_ns(kenndaten, "lvbezeichnung"))
            title = vorhaben_text or lvbezeichnung_text
            if vorhaben_text:
                title_element = "vorhaben"
            elif lvbezeichnung_text:
                title_element = "lvbezeichnung"
            ag = _child_ns(kenndaten, "auftraggeber")
            if ag is not None:
                firma = _child_ns(ag, "firma")
                if firma is not None:
                    auftraggeber = _text_ns(_child_ns(firma, "name"))
            wkz = _text_ns(_child_ns(kenndaten, "wkz"))
            if wkz:
                currency = wkz

        # Real files nest: gliederung-lg > lg-liste > lg > ulg-liste > ulg
        # > positionen > grundtextnr > (grundtext | folgeposition* |
        # ungeteilteposition*). The -liste containers are used consistently
        # in the official XSD structure and every real sample.
        for gliederung_name in ("gliederung-hg", "gliederung-og", "gliederung-lg"):
            gliederung = _child_ns(body, gliederung_name)
            if gliederung is None:
                continue
            lg_container = _child_ns(gliederung, "lg-liste")
            if lg_container is None:
                lg_container = gliederung
            for lg_el in _children_ns(lg_container, "lg"):
                lg_nr = (lg_el.get("nr") or "").strip()
                lg_eig = _child_ns(lg_el, "lg-eigenschaften")
                lg_title = ""
                if lg_eig is not None:
                    lg_title = _text_ns(_child_ns(lg_eig, "ueberschrift")) or ""
                lgs.append((lg_nr, lg_title))

                ulg_container = _child_ns(lg_el, "ulg-liste")
                if ulg_container is None:
                    ulg_container = lg_el
                for ulg_el in _children_ns(ulg_container, "ulg"):
                    ulg_nr = (ulg_el.get("nr") or "").strip()
                    ulg_eig = _child_ns(ulg_el, "ulg-eigenschaften")
                    ulg_title = ""
                    if ulg_eig is not None:
                        ulg_title = _text_ns(_child_ns(ulg_eig, "ueberschrift")) or ""
                    ulgs.append((lg_nr, ulg_nr, ulg_title))

                    posn = _child_ns(ulg_el, "positionen")
                    if posn is None:
                        continue
                    for gtnr in _children_ns(posn, "grundtextnr"):
                        gtnr_nr = (gtnr.get("nr") or "").strip()
                        for leaf in gtnr:
                            leaf_tag = _local_name(leaf.tag)
                            if leaf_tag not in ("folgeposition", "ungeteilteposition"):
                                # grundtext is the shared base text, not a leaf
                                continue
                            pe = _child_ns(leaf, "pos-eigenschaften")
                            if pe is None:
                                continue
                            stichwort = _text_ns(_child_ns(pe, "stichwort")) or ""
                            langtext = _text_ns(_child_ns(pe, "langtext"))
                            einheit = _text_ns(_child_ns(pe, "einheit")) or ""
                            # Keep the RAW value: an absent lvmenge stays "" so
                            # the contract-mapping phase can escalate it instead
                            # of silently fabricating quantity 0.000.
                            lvmenge = _text_ns(_child_ns(pe, "lvmenge")) or ""
                            pzzv_el = _child_ns(pe, "pzzv")
                            pzzv = None
                            if pzzv_el is not None:
                                for branch in pzzv_el:
                                    if branch.tag:
                                        pzzv = _local_name(branch.tag)
                                        break
                            herk = _text_ns(_child_ns(pe, "herkunftskennzeichen"))
                            ftnr = (leaf.get("ftnr") or "").strip() or None
                            positions.append(
                                RealA2063Position(
                                    lg_nr=lg_nr,
                                    ulg_nr=ulg_nr,
                                    gtnr_nr=gtnr_nr,
                                    ftnr=ftnr,
                                    stichwort=stichwort,
                                    langtext=langtext,
                                    einheit=einheit,
                                    lvmenge=lvmenge,
                                    pzzv=pzzv,
                                    herkunftskennzeichen=herk,
                                )
                            )

    return RealA2063Scan(
        source_document_id=source_document_id,
        onlv_version=onlv_version,
        programmsystem=programmsystem,
        title=title,
        auftraggeber=auftraggeber,
        currency=currency,
        body_element=body_element,
        title_element=title_element,
        lgs=lgs,
        ulgs=ulgs,
        positions=positions,
    )


#: Real code pattern: length-2 keystring [A-Z0-9]{2} (ontypdef.xsd),
#: identical to the orchestrator-widened OenormCode. Any code the XSD itself
#: rejects (empty, 1-char, 3-char, lowercase, symbols) still escalates.
_REAL_CODE_PATTERN = re.compile(r"^[A-Z0-9]{2}$")
_REAL_INDEX_PATTERN = re.compile(r"^[A-Z]$")


def _parse_real_document(
    root: ET.Element,
    source_document_id: str,
) -> ONLVParseResult:
    """Map a real A2063 document into the FROZEN contract, escalating conflicts.

    Real structures that the frozen contract cannot represent (a code the
    widened ``OenormCode`` still rejects - e.g. empty, 1-char, 3-char or
    lowercase - or a Z-Position whose text lives only in ``stichwort`` while
    the contract demands a non-blank ``langtext``) raise
    ``ONLVContractEscalationError`` with exact evidence instead of fabricating
    data. Alphanumeric codes the XSD itself accepts ([A-Z0-9]{2}) now import
    as-is per the orchestrator-approved widening (correction-wave Task A).
    """
    scan = _scan_real(root, source_document_id)

    # -- Collect every contract conflict before building anything ---------
    conflicts: list[dict] = []
    seen_lg: set[str] = set()
    seen_ulg: set[str] = set()
    seen_gtnr: set[str] = set()
    seen_unit: set[str] = set()
    seen_menge: set[str] = set()
    seen_hk: set[str] = set()
    seen_z_no_langtext = False

    def _check_group_code(field: str, code: str, seen: set[str]) -> None:
        """Escalate a group code the frozen OenormCode cannot hold."""
        # NOTE: empty codes must ALSO escalate — a missing nr attribute would
        # otherwise bypass these checks and leak a raw pydantic ValidationError
        # from HierarchyNode(...) instead of a typed escalation.
        if _REAL_CODE_PATTERN.match(code) or code in seen:
            return
        seen.add(code)
        if field == "Position.leistungsgruppe":
            evidence = (
                "real A2063 lgnr is not a two-character alphanumeric code; "
                "the frozen contract's OenormCode cannot represent it"
            )
        else:
            evidence = (
                "real A2063 ulgnr.type = keystring [A-Z0-9]{2} (ontypdef.xsd): "
                "the code is schema-valid but cannot map into the frozen "
                "contract field"
            )
        conflicts.append(
            {
                "field": field,
                "observed": code or "<empty>",
                "expected": r"OenormCode ^[A-Z0-9]{2}$ (frozen contract)",
                "evidence": f"{evidence} code={code!r}",
            }
        )

    # Group codes — including POSITIONLESS groups. Empty LG/ULG groups are
    # legal in the real XSD; a code on such a group must escalate too, not
    # leak a raw pydantic ValidationError from HierarchyNode(...) in the
    # no-conflict path. Position-borne codes are covered here as well (every
    # position hangs under one of these scanned groups).
    for lg_nr, _lg_title in scan.lgs:
        _check_group_code("Position.leistungsgruppe", lg_nr, seen_lg)
    for _lg_nr, ulg_nr, _ulg_title in scan.ulgs:
        _check_group_code("Position.unterleistungsgruppe", ulg_nr, seen_ulg)

    for p in scan.positions:
        if not _REAL_CODE_PATTERN.match(p.gtnr_nr) and p.gtnr_nr not in seen_gtnr:
            seen_gtnr.add(p.gtnr_nr)
            conflicts.append(
                {
                    "field": "Position.ordinal",
                    "observed": p.gtnr_nr or "<empty>",
                    "expected": r"OenormCode ^[A-Z0-9]{2}$ (frozen contract)",
                    "evidence": (
                        f"real grundtextnr nr={p.gtnr_nr!r} is not a two-character "
                        f"alphanumeric ordinal; the frozen Position.ordinal cannot represent it"
                    ),
                }
            )
        if p.ftnr and not _REAL_INDEX_PATTERN.match(p.ftnr):
            conflicts.append(
                {
                    "field": "Position.index",
                    "observed": p.ftnr,
                    "expected": r"OenormIndex ^[A-Z]$ (frozen contract)",
                    "evidence": (
                        f"real folgeposition ftnr={p.ftnr!r} is not a single "
                        f"letter; the frozen Position.index cannot represent it"
                    ),
                }
            )
        # einheit: UnitOfMeasure requires 1..4 chars, but the real XSD makes
        # einheit optional (general-description positions carry none) and real
        # values can exceed 4 chars. Both would leak a raw pydantic
        # ValidationError from Position(...) in the no-conflict path — the
        # 4-char cap is itself a frozen contract assumption real data may
        # contradict, so escalate with evidence instead of leaking.
        if (not p.einheit or len(p.einheit) > 4) and p.einheit not in seen_unit:
            seen_unit.add(p.einheit)
            conflicts.append(
                {
                    "field": "Position.unit",
                    "observed": p.einheit or "<empty>",
                    "expected": "UnitOfMeasure 1..4 chars (frozen contract)",
                    "evidence": (
                        f"real A2063 einheit {p.einheit!r} is empty or exceeds "
                        f"4 chars; the frozen UnitOfMeasure cannot represent it"
                    ),
                }
            )
        # lvmenge: an ABSENT element is a conflict too — mapping it to 0.000
        # would fabricate a quantity the source never stated. A non-numeric
        # value would leak a raw ValueError from _parse_decimal, and >3
        # decimals a raw pydantic error from Quantity — escalate all three.
        if not p.lvmenge:
            if p.lvmenge not in seen_menge:
                seen_menge.add(p.lvmenge)
                conflicts.append(
                    {
                        "field": "Position.quantity",
                        "observed": "<empty>",
                        "expected": "numeric lvmenge (frozen contract)",
                        "evidence": (
                            "real A2063 position states no lvmenge; mapping to "
                            "0.000 would fabricate a quantity, so this is escalated"
                        ),
                    }
                )
        else:
            try:
                _qty = _parse_decimal(p.lvmenge)
            except ValueError:
                _qty = None
            places = _decimal_places(_qty) if _qty is not None else None
            if (places is None or places > 3) and (p.lvmenge not in seen_menge):
                seen_menge.add(p.lvmenge)
                conflicts.append(
                    {
                        "field": "Position.quantity",
                        "observed": p.lvmenge,
                        "expected": "numeric lvmenge, <= 3 decimals (frozen contract)",
                        "evidence": (
                            f"real A2063 lvmenge {p.lvmenge!r} is not numeric or "
                            f"has more than 3 decimal places; the frozen "
                            f"Quantity cannot represent it"
                        ),
                    }
                )
        # herkunftskennzeichen: the official XSD defines it as a CLOSED
        # enumeration of exactly {"+", "Z"} (ontypdef.xsd, editions
        # 2011/2015/2021). A value outside that set is schema-invalid real
        # data — escalate with evidence instead of silently dropping the
        # marker (E4's failure mode: a dropped marker silently changes the
        # document's meaning on round-trip).
        if p.herkunftskennzeichen not in (None, "Z", "+") and p.herkunftskennzeichen not in seen_hk:
            seen_hk.add(p.herkunftskennzeichen)
            conflicts.append(
                {
                    "field": "Position.origin",
                    "observed": p.herkunftskennzeichen,
                    "expected": "herkunftskennzeichen in {'+', 'Z'} (XSD ontypdef.xsd)",
                    "evidence": (
                        f"real A2063 herkunftskennzeichen {p.herkunftskennzeichen!r} is "
                        f"outside the official XSD closed enumeration {{'+', 'Z'}}; "
                        f"dropping it would silently change the document's meaning"
                    ),
                }
            )
        if (
            p.herkunftskennzeichen == "Z"
            and not (p.langtext and p.langtext.strip())
            and not seen_z_no_langtext
        ):
            seen_z_no_langtext = True
            conflicts.append(
                {
                    "field": "Position.langtext (Z-Positionen)",
                    "observed": "empty langtext",
                    "expected": "non-blank langtext (frozen contract rule)",
                    "evidence": (
                        "real A2063 Z-Position carries its text in stichwort; "
                        "langtext is optional (XSD minOccurs=0) and is empty in "
                        "this file — the frozen contract requires a non-blank "
                        "langtext for is_z_position=True"
                    ),
                }
            )
    if conflicts:
        raise ONLVContractEscalationError(
            source_document_id=source_document_id,
            conflicts=conflicts,
        )

    # The no-positions guard comes AFTER conflict collection: a positionless
    # file whose group codes cannot map into the frozen contract (e.g. an
    # empty ULG carrying an alphanumeric code) must escalate with evidence,
    # not die on a generic schema error that would mask the real conflict.
    if not scan.positions:
        raise ONLVSchemaError(
            f"no real A2063 positions (folgeposition/ungeteilteposition) "
            f"found in {source_document_id}"
        )

    # -- No conflicts: build the StructuredTender ------------------------
    if not scan.title:
        raise ONLVFieldError(
            "title",
            f"/onlv/{scan.body_element or 'entwurfs-lv'}/kenndaten/vorhaben",
            "no project title (vorhaben/lvbezeichnung) in the real A2063 file",
        )
    title_clause = (
        f"/onlv/{scan.body_element or 'entwurfs-lv'}/kenndaten/{scan.title_element or 'vorhaben'}"
    )

    nodes: list[HierarchyNode] = []

    # Real files nest lg -> ulg -> positionen and carry no hg/og groups. The
    # frozen contract demands four declared group levels, so the missing HG/OG
    # levels are synthesized deterministically ("00" placeholders) — declared
    # as real nodes so Hierarchy._check_tree's parent-ancestry invariant holds
    # for every LG/ULG node below.
    nodes.append(
        HierarchyNode(
            level=HierarchyLevel.HAUPTGRUPPE,
            path=("00",),
            bezeichnung="HG 00",
        )
    )
    nodes.append(
        HierarchyNode(
            level=HierarchyLevel.OBERGRUPPE,
            path=("00", "00"),
            bezeichnung="OG 00",
        )
    )

    for lg_nr, lg_title in scan.lgs:
        nodes.append(
            HierarchyNode(
                level=HierarchyLevel.LEISTUNGSGRUPPE,
                path=("00", "00", lg_nr),
                bezeichnung=lg_title[:KURZTEXT_MAX_LEN] or f"LG {lg_nr}",
            )
        )

    # ULG nodes come from the real (lg, ulg) nesting present in the file,
    # deduped — ULG numbering restarts per LG in real LVs, so resolving a ULG
    # code through a global owner map would collide (code "01" under LG "01"
    # AND LG "02" is legal). This loop only runs when every code passed the
    # numeric pattern checks above (no conflicts).
    ulg_nodes: dict[tuple[str, str], str] = {}
    for lg_nr, ulg_nr, ulg_title in scan.ulgs:
        ulg_nodes[(lg_nr, ulg_nr)] = ulg_title
    for p in scan.positions:
        ulg_nodes.setdefault((p.lg_nr, p.ulg_nr), "")
    for (lg_nr, ulg_nr), ulg_title in ulg_nodes.items():
        nodes.append(
            HierarchyNode(
                level=HierarchyLevel.UNTERLEISTUNGSGRUPPE,
                path=("00", "00", lg_nr, ulg_nr),
                bezeichnung=ulg_title[:KURZTEXT_MAX_LEN] or f"ULG {ulg_nr}",
            )
        )

    hierarchy = Hierarchy(nodes=nodes)
    positions: list[Position] = []

    for p in scan.positions:
        if len(p.stichwort) > KURZTEXT_MAX_LEN:
            raise ONLVFieldError(
                "kurztext",
                f"/onlv/.../positionen/grundtextnr[@nr='{p.gtnr_nr}']",
                f"stichwort is {len(p.stichwort)} chars, exceeds ÖNORM limit of {KURZTEXT_MAX_LEN}",
            )
        # Conflict-free here: any non-conforming ftnr/gtnr already escalated
        # above, so the remaining values are contract-valid by construction.
        idx = p.ftnr
        # Conflict-free here: lvmenge is non-empty and numeric with <= 3
        # decimals (any other case escalated above), so this parse is safe.
        qty = _parse_decimal(p.lvmenge)
        item_type = _REAL_PZZV_TO_ITEM.get(p.pzzv or "normalposition", ItemType.GRUNDPOSITION)
        is_z = p.herkunftskennzeichen == "Z"
        # Origin marker (E4): conflict-free means herkunftskennzeichen is
        # None / "Z" / "+" (any other value escalated above). '+' is an
        # Ergänzungsposition (library supplement) — NOT a Z-Position — so
        # is_z stays False and the marker itself becomes the contract's
        # origin field, preserving it for the T09 round-trip.
        if p.herkunftskennzeichen == "Z":
            origin: PositionOrigin | None = PositionOrigin.Z_POSITION
        elif p.herkunftskennzeichen == "+":
            origin = PositionOrigin.ERGAENZUNG
        else:
            origin = None
        pos = Position(
            hauptgruppe="00",
            obergruppe="00",
            leistungsgruppe=p.lg_nr,
            unterleistungsgruppe=p.ulg_nr,
            ordinal=p.gtnr_nr,
            index=idx,
            kurztext=p.stichwort,
            langtext=p.langtext,
            quantity=qty,
            unit=p.einheit,
            item_type=item_type,
            is_z_position=is_z,
            origin=origin,
            lb_reference=None,
            citation=Citation(
                source_document_id=source_document_id,
                clause=(
                    f"/onlv/{scan.body_element or 'entwurfs-lv'}/gliederung-lg"
                    f"/lg[@nr='{p.lg_nr}']"
                    f"/ulg[@nr='{p.ulg_nr}']/positionen/grundtextnr"
                    f"[@nr='{p.gtnr_nr}']"
                ),
            ),
        )
        positions.append(pos)

    tender = StructuredTender(
        title=scan.title,
        auftraggeber=scan.auftraggeber,
        source_document_id=source_document_id,
        currency=scan.currency,
        price_status=PriceStatus.UNPRICED,
        hierarchy=hierarchy,
        positions=positions,
        onlv_version=scan.onlv_version,
    )

    extraction = ExtractionResult(
        source_document_id=source_document_id,
        source_format=SourceFormat.ONLV,
        fields=[
            ExtractedField(
                name="title",
                value=tender.title,
                confidence=1.0,
                citation=Citation(
                    source_document_id=source_document_id,
                    clause=title_clause,
                ),
                extractor="parser_onlv",
            )
        ],
        extractor="parser_onlv",
        payload={"tender": tender.model_dump(mode="json")},
    )
    return ONLVParseResult(tender=tender, extraction=extraction)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class ONLVParseResult:
    """Result of parsing an .ONLV file.

    Attributes:
        tender: The validated StructuredTender.
        extraction: An ExtractionResult with one ExtractedField per parsed
            value, each carrying a Citation with the source XPath.
    """

    def __init__(self, tender: StructuredTender, extraction: ExtractionResult) -> None:
        self.tender = tender
        self.extraction = extraction


def parse_onlv(
    source: str | Path,
    source_document_id: str | None = None,
) -> ONLVParseResult:
    """Parse an ÖNORM A 2063 / GAEB tender file into a StructuredTender.

    Dialect-agnostic ingest: the container dialect is detected from the raw
    bytes (root element + namespace, or GAEB fixed-format markers — see
    ``dialects.detect_dialect``) and routed to the matching adapter:

    * real-world A2063 grammar (lowercase namespaced ``<onlv xmlns=...>``
      root, often UTF-8-BOM-prefixed, ``entwurfs-lv`` / ``gliederung-lg`` /
      ``lg`` / ``ulg`` / ``positionen`` / ``grundtextnr`` structure);
    * the legacy exported ``<ONLV>`` dialect the T09 exporter writes (kept
      so Certus's own round-trip path and the synthetic corpus keep
      working);
    * GAEB DA-XML (DA83/DA86) and GAEB 90/2000 fixed-format phase files via
      the A2 adapter (adapter_gaeb.py);
    * ``<onlb>`` Leistungsbibliotheken are recognized and rejected with a
      typed error (a text library is not a tender — never fabricated).

    Args:
        source: File path or raw XML string.
        source_document_id: Identifier for the source artifact.  If ``None``
            a generated ID is used.

    Returns:
        An ``ONLVParseResult`` containing the ``StructuredTender`` and an
        ``ExtractionResult`` with grounded ``ExtractedField`` entries.

    Raises:
        ONLVMalformedError: File is truncated, corrupt, or not valid XML.
        ONLVSchemaError: XML structure does not match a known ONLV layout.
        ONLVFieldError: A specific field value violates an ÖNORM invariant.
        ONLVUnsupportedDialectError: The file is a recognized but unmapped
            dialect (e.g. an ``<onlb>`` LB library).
        ONLVContractEscalationError: The structure cannot map into the
            FROZEN contract without fabricating data (an absent
            lvmenge/einheit, a bidder-deferred GAEB quantity, a code outside
            the XSD's own [A-Z0-9]{2} keystring pattern, a Z-Position
            without langtext, a kurztext empty after normalization). Never
            fabricates data; the orchestrator owns any contract change.

    Note:
        Real-world A2063 variants are normalized BEFORE the strict parse by
        the ingest normalization / adapter layer (normalize.py, N1–N5);
        GAEB documents go through the A2 adapter (adapter_gaeb.py, G-N*).
        Lossless only — see normalize.py.
    """
    # -- Dialect detection on the raw bytes (before any decode) ----------
    data = source.encode("utf-8") if isinstance(source, str) else source.read_bytes()
    info = detect_dialect(data)

    if info.dialect in (
        ONLVDialect.GAEB_XML,
        ONLVDialect.GAEB_2000,
        ONLVDialect.GAEB_90,
    ):
        return _parse_gaeb_document(info, data, source, source_document_id)
    if info.dialect is ONLVDialect.ONLB_LIBRARY:
        raise ONLVUnsupportedDialectError(
            dialect="onlb-library",
            detail=(
                "the file is an <onlb> Leistungsbibliothek (LB text "
                "library), not a tender document; mapping it to a "
                "StructuredTender would fabricate a tender that was never "
                "in the source. Resolve LB references via the library or "
                "parse a self-contained .onlv instead."
            ),
        )

    # -- Load XML (BOM tolerant, shared with scan_real_a2063) ------------
    raw, source_document_id = _load_xml_source(source, source_document_id)
    root = fromstring_secure(raw)

    # -- Ingest normalization / adapter layer ----------------------------
    # Runs BEFORE the strict parser: converts known real-world A2063
    # variants (Z-Positionen whose langtext is a <p> block, stichwort-only Z
    # positions, 2dp lvmenge, folgeposition inheritance, stichwort-kurz,
    # origin-marker whitespace) into the canonical shape the FROZEN
    # contracts accept. Lossless only — anything requiring fabrication still
    # escalates here or in the strict parser below. No-op for the legacy
    # <ONLV> dialect. See normalize.py.
    root = normalize_onlv_document(root, source_document_id)

    # -- Dispatch on root element ---------------------------------------
    if _local_name(root.tag) == "onlv":
        # Real ÖNORM A 2063 grammar (namespaced, lowercase root).
        return _parse_real_document(root, source_document_id)
    if root.tag == "ONLV":
        # Legacy exported dialect (T09 writer / synthetic corpus).
        return _parse_legacy_document(root, source_document_id)
    raise ONLVSchemaError(
        f"expected root element <onlv> (A2063) or <ONLV> (legacy), got <{root.tag}>"
    )


def _parse_gaeb_document(
    info: DialectInfo,
    data: bytes,
    source: str | Path,
    source_document_id: str | None,
) -> ONLVParseResult:
    """Route a detected GAEB dialect into the A2 adapter (adapter_gaeb.py).

    Deferred import: adapter_gaeb maps results through this module's
    ``ONLVParseResult``/``_parse_decimal``, so importing it at module load
    would create a cycle (the same reason normalize.py stays decoupled).
    """
    from .adapter_gaeb import parse_gaeb_90, parse_gaeb_2000, parse_gaeb_xml

    if source_document_id is None:
        if isinstance(source, Path):
            source_document_id = f"onlv_{quote(source.stem, safe='')}"
        else:
            source_document_id = new_id("onlv")
    text = data.decode(info.encoding)
    if info.dialect is ONLVDialect.GAEB_XML:
        root = fromstring_secure(text)
        return parse_gaeb_xml(root, source_document_id)
    if info.dialect is ONLVDialect.GAEB_2000:
        return parse_gaeb_2000(text, source_document_id)
    return parse_gaeb_90(text, source_document_id)


def _parse_legacy_document(
    root: ET.Element,
    source_document_id: str,
) -> ONLVParseResult:
    """Parse the legacy exported ``<ONLV>`` dialect into a StructuredTender.

    Kept verbatim so the T09 exporter round-trip and the synthetic corpus
    keep working unchanged.
    """

    # -- Header ----------------------------------------------------------
    kopf = root.find("Kopf")
    if kopf is None:
        raise ONLVSchemaError("missing <Kopf> header element")

    title = _child_text(kopf, "Bezeichnung")
    if not title:
        raise ONLVFieldError("title", "/ONLV/Kopf/Bezeichnung", "title is mandatory")

    auftraggeber = _child_text(kopf, "Auftraggeber")
    onlv_version = root.get("version", "").strip() or None

    # -- Hierarchy + raw positions ---------------------------------------
    nodes, positions_raw = _walk_groups(root, source_document_id)
    hierarchy = Hierarchy(nodes=nodes)

    # -- Build Position objects (contract validates invariants) ----------
    positions: list[Position] = []
    extraction_fields: list[ExtractedField[Any]] = []

    for group_path, pos_el in positions_raw:
        # Build a full XPath from the group ancestry + position
        xpath = (
            "/ONLV/Hauptgruppen/Hauptgruppe[@Nr='{}']"
            "/Obergruppen/Obergruppe[@Nr='{}']"
            "/Leistungsgruppen/Leistungsgruppe[@Nr='{}']"
            "/Unterleistungsgruppen/Unterleistungsgruppe[@Nr='{}']"
            "/Positionen/Position[@Nr='{}']"
        ).format(*group_path, pos_el.get("Nr", ""))
        pos_kwargs = _parse_position_element(pos_el, xpath, source_document_id)

        # Inject the four-level group path
        pos_kwargs["hauptgruppe"] = group_path[0]
        pos_kwargs["obergruppe"] = group_path[1]
        pos_kwargs["leistungsgruppe"] = group_path[2]
        pos_kwargs["unterleistungsgruppe"] = group_path[3]

        # ordinal from the Nr attribute
        raw_nr = pos_el.get("Nr", "").strip()
        if not raw_nr:
            raise ONLVFieldError("ordinal", xpath, "Position Nr attribute is mandatory")
        pos_kwargs["ordinal"] = raw_nr

        # index from optional Idx attribute
        raw_idx = pos_el.get("Idx", "").strip()
        if raw_idx:
            pos_kwargs["index"] = raw_idx

        pos = Position(**pos_kwargs)
        positions.append(pos)

        # Extraction fields for this position
        extraction_fields.append(
            ExtractedField(
                name=f"position_{pos.position_number}_kurztext",
                value=pos.kurztext,
                confidence=1.0,
                citation=pos.citation,
                extractor="parser_onlv",
            )
        )
        extraction_fields.append(
            ExtractedField(
                name=f"position_{pos.position_number}_quantity",
                value=str(pos.quantity),
                confidence=1.0,
                citation=pos.citation,
                extractor="parser_onlv",
            )
        )
        extraction_fields.append(
            ExtractedField(
                name=f"position_{pos.position_number}_unit",
                value=pos.unit,
                confidence=1.0,
                citation=pos.citation,
                extractor="parser_onlv",
            )
        )

    if not positions:
        raise ONLVSchemaError("no <Position> elements found in the ONLV file")

    # -- StructuredTender ------------------------------------------------
    tender = StructuredTender(
        title=title,
        auftraggeber=auftraggeber,
        source_document_id=source_document_id,
        currency="EUR",
        price_status=PriceStatus.UNPRICED,
        hierarchy=hierarchy,
        positions=positions,
        onlv_version=onlv_version,
    )

    # -- ExtractionResult ------------------------------------------------
    extraction_fields.insert(
        0,
        ExtractedField(
            name="title",
            value=title,
            confidence=1.0,
            citation=Citation(
                source_document_id=source_document_id,
                clause="/ONLV/Kopf/Bezeichnung",
            ),
            extractor="parser_onlv",
        ),
    )
    if auftraggeber:
        extraction_fields.insert(
            1,
            ExtractedField(
                name="auftraggeber",
                value=auftraggeber,
                confidence=1.0,
                citation=Citation(
                    source_document_id=source_document_id,
                    clause="/ONLV/Kopf/Auftraggeber",
                ),
                extractor="parser_onlv",
            ),
        )

    extraction = ExtractionResult(
        source_document_id=source_document_id,
        source_format=SourceFormat.ONLV,
        fields=extraction_fields,
        extractor="parser_onlv",
        payload={"tender": tender.model_dump(mode="json")},
    )

    return ONLVParseResult(tender=tender, extraction=extraction)
