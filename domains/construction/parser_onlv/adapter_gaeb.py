"""GAEB ADAPTER (A2) — maps GAEB tender documents into the internal model.

Part of the dialect-adapter layer (see normalize.py for the pattern): runs
inside ``parse_onlv`` for every detected GAEB dialect and converts the
source into the canonical shape the FROZEN contracts accept.
``spec/contracts`` is never touched; all GAEB messiness stays contained
here. Three container dialects share one mapping core:

  GAEB XML     ``<GAEB xmlns="http://www.gaeb.de/GAEB_DA_XML/DA83|DA86/3.2">``
               (Award/Offer > BoQ > BoQBody > BoQCtgy* > Itemlist > Item)
  GAEB 2000    fixed-format phase files (``#begin[GAEB]`` blocks, ANSI)
  GAEB 90      fixed-format phase files (line records, ANSI)

Lossless, meaning-preserving transforms ONLY (G-N*, documented in
DIALECT_ADAPTER_REPORT.md):

G-N1  Unit representation: trailing abbreviation punctuation is dropped
         ("Psch." → "Psch") and whitespace trimmed — same class of
         canonicalization as N4. Known alias spellings then map onto the
         canonical ÖNORM-style unit through the matcher-side registry
         (units.py: "m2"/"qm" → "m²", "Std." → "h", "Psch" → "PA"); a
         canonical unit that exceeds the frozen 4-char alphabet uses the
         tender short form ("pauschal" → "PA"). Unknown spellings pass
         through verbatim — never guessed. Any unit still outside 1..4
         chars escalates.
  G-N2  Currency representation: symbol/word forms ("€", "Euro") map to the
        ISO code the frozen CurrencyCode demands ("EUR"). Absent currency
        defaults to EUR exactly like the A2063 path; an unrecognizable
        currency escalates.
  G-N3  Kurztext whitespace: GAEB outline text may wrap over lines; internal
        whitespace/newlines collapse to single spaces (all words preserved,
        order preserved). Still-empty or >60-char kurztext escalates.
  G-N4  Quantity scale: ≤2dp values scale to exactly 3dp (mirror of N2).
        Non-numeric / >3dp values escalate.
  G-N5  Ordinal width: GAEB item numbers are commonly 3-4 chars ("0010")
        while the frozen OenormCode holds exactly 2. Positions get a
        deterministic document-order ordinal within their group; the
        ORIGINAL item number is preserved verbatim in the citation clause.
        More than 99 items in one group cannot be numbered and escalates.

HARD SAFETY LINE (non-negotiable, identical to normalize.py): the adapter
NEVER fabricates a price, quantity, or text. A GAEB quantity explicitly
marked "to be defined by bidder" (``<QtyTBD>Yes``, ``[FrMenge]J``, the
GAEB-90 ``X`` flag) states NO quantity — those documents escalate typed
(``ONLVContractEscalationError``) instead of inventing 0.000.
"""

from __future__ import annotations

import dataclasses
import re
import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

from spec.contracts.base import KURZTEXT_MAX_LEN, Citation
from spec.contracts.extraction import ExtractedField, ExtractionResult, SourceFormat
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    PriceStatus,
    StructuredTender,
)

from .errors import ONLVContractEscalationError, ONLVFieldError, ONLVSchemaError
from .normalize import _inline_text
from .parser import ONLVParseResult, _decimal_places, _parse_decimal
from .units import normalize_unit

# ---------------------------------------------------------------------------
# Intermediate document model (container-agnostic)
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class GaebGroup:
    """One ULG-level group (LG owner + ULG code/title) in source order."""

    lg_nr: str
    lg_title: str
    ulg_nr: str
    ulg_title: str


@dataclasses.dataclass
class GaebItem:
    """One GAEB item with raw source values (unmapped, for provenance)."""

    group_index: int
    src_ordinal: str  # original RNoPart / OZ, kept verbatim
    kurztext: str
    langtext: str | None
    qty_raw: str | None  # stated quantity text, None when absent
    qty_tbd: bool  # source explicitly defers quantity to bidder
    unit_src: str
    lb_reference: str | None = None
    ordinal: str = ""  # assigned 2-char contract ordinal (G-N5)


@dataclasses.dataclass
class GaebDocument:
    """Container-agnostic GAEB document produced by the dialect parsers."""

    source_document_id: str
    version_label: str  # e.g. "GAEB-DA83-3.2", "GAEB-2000-P83"
    title: str
    auftraggeber: str | None
    currency_raw: str | None  # None = not stated (defaults to EUR)
    groups: list[GaebGroup]
    items: list[GaebItem]
    structural_conflicts: list[dict]


# ---------------------------------------------------------------------------
# Shared mapping core (frozen-contract mapping + typed escalation)
# ---------------------------------------------------------------------------

#: G-N2: currency symbol/word -> ISO 4217 (CurrencyCode ^[A-Z]{3}$).
_CURRENCY_MAP = {"€": "EUR", "eur": "EUR", "Euro": "EUR", "EURO": "EUR"}

#: G-N1: trailing abbreviation punctuation dropped from units.
_UNIT_TRAILING_PUNCT = re.compile(r"[\s.,;:]+$")

#: G-N1: canonical units (units.py) that exceed the frozen 4-char
#: UnitOfMeasure alphabet map onto the OENORM A 2063 tender short form
#: (the Position.unit alphabet: m2, m3, STK, PA).
_TENDER_UNIT: dict[str, str] = {"pauschal": "PA"}

_QTY_TBD_TEXTS = {"yes", "j", "ja", "true", "x"}


def _map_currency(raw: str | None) -> tuple[str | None, dict | None]:
    """Map a raw GAEB currency to ISO; returns (iso, conflict)."""
    if raw is None or not raw.strip():
        return "EUR", None  # not stated — same default as the A2063 path
    text = raw.strip()
    if re.fullmatch(r"[A-Z]{3}", text):
        return text, None
    mapped = _CURRENCY_MAP.get(text)
    if mapped:
        return mapped, None
    return None, {
        "field": "StructuredTender.currency",
        "observed": text,
        "expected": "ISO 4217 code / € / Euro (frozen CurrencyCode ^[A-Z]{3}$)",
        "evidence": (
            f"GAEB currency {text!r} is not an ISO code and not a known "
            f"symbol/word form; refusing to guess the currency"
        ),
    }


def _map_unit(unit_src: str) -> tuple[str, dict | None]:
    """Map a raw GAEB unit (G-N1) to the contract form; returns (unit, conflict).

    Known alias spellings canonicalize through the matcher-side unit registry
    (units.py); unknown spellings pass through verbatim (never guessed —
    only empty or still-overlong units escalate).
    """
    text = _UNIT_TRAILING_PUNCT.sub("", unit_src.strip())
    if not text:
        return "", {
            "field": "Position.unit",
            "observed": "<empty>",
            "expected": "UnitOfMeasure 1..4 chars (frozen contract)",
            "evidence": (
                f"GAEB item states no unit (QU {unit_src!r}); the frozen "
                f"UnitOfMeasure requires 1..4 chars"
            ),
        }
    canonical = normalize_unit(text)
    mapped = _TENDER_UNIT.get(canonical, canonical) if canonical is not None else text
    if len(mapped) > 4:
        return text, {
            "field": "Position.unit",
            "observed": text,
            "expected": "UnitOfMeasure 1..4 chars (frozen contract)",
            "evidence": (
                f"GAEB unit {unit_src!r} exceeds 4 chars even after "
                f"trailing-punctuation and alias canonicalization; the frozen "
                f"UnitOfMeasure cannot represent it"
            ),
        }
    return mapped, None


def _map_quantity(item: GaebItem) -> tuple[Decimal | None, dict | None]:
    """Map a GAEB quantity (G-N4) to a 3dp Decimal; returns (qty, conflict).

    ``qty_tbd`` items state NO quantity — escalating is the safety line,
    never fabricating 0.000.
    """
    if item.qty_tbd:
        return None, {
            "field": "Position.quantity",
            "observed": "<to-be-defined-by-bidder>",
            "expected": "numeric quantity (frozen contract)",
            "evidence": (
                f"GAEB item {item.src_ordinal!r} explicitly defers the "
                f"quantity to the bidder (QtyTBD/FrMenge/X flag); the source "
                f"states no number and fabricating 0.000 is forbidden"
            ),
        }
    if item.qty_raw is None or not item.qty_raw.strip():
        return None, {
            "field": "Position.quantity",
            "observed": "<empty>",
            "expected": "numeric quantity (frozen contract)",
            "evidence": (
                f"GAEB item {item.src_ordinal!r} states no quantity; "
                f"mapping to 0.000 would fabricate one"
            ),
        }
    try:
        qty = _parse_decimal(item.qty_raw)
    except ValueError:
        return None, {
            "field": "Position.quantity",
            "observed": item.qty_raw,
            "expected": "numeric quantity, <= 3 decimals (frozen contract)",
            "evidence": f"GAEB quantity {item.qty_raw!r} is not numeric",
        }
    places = _decimal_places(qty)
    if places is None or places > 3:
        return None, {
            "field": "Position.quantity",
            "observed": item.qty_raw,
            "expected": "numeric quantity, <= 3 decimals (frozen contract)",
            "evidence": (
                f"GAEB quantity {item.qty_raw!r} is not numeric or has more "
                f"than 3 decimal places; the frozen Quantity cannot represent it"
            ),
        }
    # G-N4: lossless scale-up of <=2dp values to exactly 3dp (mirror of N2).
    if places < 3:
        qty = qty.quantize(Decimal("0.001"))
    return qty, None


def _map_kurztext(item: GaebItem) -> tuple[str, dict | None]:
    """Map GAEB outline text (G-N3) to the contract Kurztext."""
    text = re.sub(r"\s+", " ", item.kurztext).strip()
    if not text:
        return "", {
            "field": "Position.kurztext",
            "observed": "<empty>",
            "expected": f"non-blank kurztext, 1..{KURZTEXT_MAX_LEN} chars (frozen contract)",
            "evidence": (
                f"GAEB item {item.src_ordinal!r} carries no outline/short "
                f"text; fabricating a kurztext is forbidden"
            ),
        }
    if len(text) > KURZTEXT_MAX_LEN:
        return text, {
            "field": "Position.kurztext",
            "observed": f"{len(text)} chars",
            "expected": f"1..{KURZTEXT_MAX_LEN} chars (frozen contract)",
            "evidence": (
                f"GAEB kurztext starts {text[:40]!r} and exceeds "
                f"{KURZTEXT_MAX_LEN} chars; truncating would alter text"
            ),
        }
    return text, None


def _build_gaeb_tender(doc: GaebDocument) -> ONLVParseResult:
    """Map a :class:`GaebDocument` into the FROZEN contract, escalating
    every conflict with evidence (same discipline as the A2063 path)."""
    sid = doc.source_document_id
    conflicts: list[dict] = list(doc.structural_conflicts)

    # -- G-N5: deterministic 2-char ordinals per group (document order) ----
    per_group: dict[int, int] = {}
    for item in doc.items:
        per_group[item.group_index] = per_group.get(item.group_index, 0) + 1
    overflow_reported = False
    counters: dict[int, int] = {}
    for item in doc.items:
        counters[item.group_index] = counters.get(item.group_index, 0) + 1
        if per_group[item.group_index] > 99:
            if not overflow_reported:
                g = doc.groups[item.group_index]
                conflicts.append(
                    {
                        "field": "Position.ordinal",
                        "observed": f"{per_group[item.group_index]} items",
                        "expected": "OenormCode ^[A-Z0-9]{2}$ (frozen contract)",
                        "evidence": (
                            f"GAEB group LG {g.lg_nr!r}/ULG {g.ulg_nr!r} holds "
                            f"{per_group[item.group_index]} items; a 2-char "
                            f"ordinal cannot number more than 99"
                        ),
                    }
                )
                overflow_reported = True
            continue
        item.ordinal = f"{counters[item.group_index]:02d}"

    # -- Field mappings with deduped conflict collection -------------------
    currency, cur_conflict = _map_currency(doc.currency_raw)
    if cur_conflict:
        conflicts.append(cur_conflict)

    seen_unit: set[str] = set()
    seen_qty: set[str] = set()
    seen_kurz: set[str] = set()
    mapped_units: dict[int, str] = {}
    mapped_qtys: dict[int, Decimal] = {}
    mapped_kurz: dict[int, str] = {}

    for idx, item in enumerate(doc.items):
        unit, c = _map_unit(item.unit_src)
        if c is None:
            mapped_units[idx] = unit
        elif unit not in seen_unit:
            seen_unit.add(unit)
            conflicts.append(c)

        qty, c = _map_quantity(item)
        key = "<tbd>" if item.qty_tbd else (item.qty_raw or "<empty>")
        if c is None and qty is not None:
            mapped_qtys[idx] = qty
        elif c is not None and key not in seen_qty:
            seen_qty.add(key)
            conflicts.append(c)

        kurz, c = _map_kurztext(item)
        key = kurz[:60] or "<empty>"
        if c is None:
            mapped_kurz[idx] = kurz
        elif key not in seen_kurz:
            seen_kurz.add(key)
            conflicts.append(c)

    if conflicts:
        raise ONLVContractEscalationError(source_document_id=sid, conflicts=conflicts)

    if not doc.items:
        raise ONLVSchemaError(f"no GAEB items found in {sid}")

    if not doc.title:
        raise ONLVFieldError(
            "title",
            "/gaeb/PrjInfo/NamePrj",
            f"no project title in GAEB document {sid}",
        )

    # -- Hierarchy: synthesized HG/OG "00" (A2063-path precedent) ----------
    nodes: list[HierarchyNode] = [
        HierarchyNode(level=HierarchyLevel.HAUPTGRUPPE, path=("00",), bezeichnung="HG 00"),
        HierarchyNode(level=HierarchyLevel.OBERGRUPPE, path=("00", "00"), bezeichnung="OG 00"),
    ]
    seen_lg: set[str] = set()
    seen_ulg: set[tuple[str, str]] = set()
    for g in doc.groups:
        if g.lg_nr not in seen_lg:
            seen_lg.add(g.lg_nr)
            nodes.append(
                HierarchyNode(
                    level=HierarchyLevel.LEISTUNGSGRUPPE,
                    path=("00", "00", g.lg_nr),
                    bezeichnung=g.lg_title[:KURZTEXT_MAX_LEN] or f"LG {g.lg_nr}",
                )
            )
        if (g.lg_nr, g.ulg_nr) not in seen_ulg:
            seen_ulg.add((g.lg_nr, g.ulg_nr))
            nodes.append(
                HierarchyNode(
                    level=HierarchyLevel.UNTERLEISTUNGSGRUPPE,
                    path=("00", "00", g.lg_nr, g.ulg_nr),
                    bezeichnung=g.ulg_title[:KURZTEXT_MAX_LEN] or f"ULG {g.ulg_nr}",
                )
            )

    positions: list[Position] = []
    for idx, item in enumerate(doc.items):
        g = doc.groups[item.group_index]
        pos = Position(
            hauptgruppe="00",
            obergruppe="00",
            leistungsgruppe=g.lg_nr,
            unterleistungsgruppe=g.ulg_nr,
            ordinal=item.ordinal,
            index=None,
            kurztext=mapped_kurz[idx],
            langtext=item.langtext,
            quantity=mapped_qtys[idx],
            unit=mapped_units[idx],
            item_type=ItemType.GRUNDPOSITION,
            is_z_position=False,
            lb_reference=item.lb_reference,
            citation=Citation(
                source_document_id=sid,
                clause=(
                    f"/gaeb/BoQ/BoQBody/BoQCtgy[@RNoPart='{g.lg_nr}']"
                    f"/BoQCtgy[@RNoPart='{g.ulg_nr}']"
                    f"/Itemlist/Item[@RNoPart='{item.src_ordinal}']"
                ),
            ),
        )
        positions.append(pos)

    tender = StructuredTender(
        title=doc.title,
        auftraggeber=doc.auftraggeber,
        source_document_id=sid,
        currency=currency or "EUR",
        price_status=PriceStatus.UNPRICED,
        hierarchy=Hierarchy(nodes=nodes),
        positions=positions,
        onlv_version=doc.version_label,
    )

    fields: list[ExtractedField[Any]] = [
        ExtractedField(
            name="title",
            value=tender.title,
            confidence=1.0,
            citation=Citation(source_document_id=sid, clause="/gaeb/PrjInfo/NamePrj"),
            extractor="parser_onlv",
        )
    ]
    if tender.auftraggeber:
        fields.append(
            ExtractedField(
                name="auftraggeber",
                value=tender.auftraggeber,
                confidence=1.0,
                citation=Citation(source_document_id=sid, clause="/gaeb/Award/OWN/Address/Name1"),
                extractor="parser_onlv",
            )
        )
    extraction = ExtractionResult(
        source_document_id=sid,
        source_format=SourceFormat.ONLV,
        fields=fields,
        extractor="parser_onlv",
        payload={"tender": tender.model_dump(mode="json")},
    )
    return ONLVParseResult(tender=tender, extraction=extraction)


# ---------------------------------------------------------------------------
# GAEB XML dialect parser (DA83 / DA86 DA-XML)
# ---------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _child(parent: ET.Element | None, *names: str) -> ET.Element | None:
    """First descendant chain match by local names (any namespace)."""
    cur = parent
    for name in names:
        if cur is None:
            return None
        cur = next((c for c in cur if _local(c.tag) == name), None)
    return cur


def _children(parent: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in parent if _local(c.tag) == name]


def _text_of(el: ET.Element | None) -> str:
    if el is None or el.text is None:
        return ""
    return el.text.strip()


def _flatten_text_block(container: ET.Element | None) -> str:
    """Flatten a GAEB text block (<p>/<span>/<br/> children, any layout)
    into plain text — mirror of normalize N1 (paragraphs -> newlines).
    Content may live in ``<p>`` paragraphs OR directly in the container
    (e.g. ``<TextOutlTxt><span>…</span></TextOutlTxt>``)."""
    if container is None:
        return ""
    parts = [_inline_text(p) for p in _children(container, "p")]
    if not parts:
        joined = _inline_text(container)
        if joined.strip():
            return joined.strip()
    return "\n".join(part.strip() for part in parts if part.strip())


def _collect_gaeb_xml_doc(root: ET.Element, source_document_id: str) -> GaebDocument:
    """Walk a namespaced ``<GAEB>`` DA-XML document into the intermediate model.

    Split from :func:`parse_gaeb_xml` so real-data tests can assert on the
    dialect-level parse (raw items) even when the frozen-contract mapping
    escalates (e.g. real outline texts longer than the 60-char Kurztext).
    """
    ns = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""
    version_label = "GAEB-XML"
    m = re.search(r"GAEB_DA_XML/(DA\d+)/([\d.]+)", ns)
    if m:
        version_label = f"GAEB-{m.group(1)}-{m.group(2)}"

    award = _child(root, "Award")
    if award is None:
        award = _child(root, "Offer")
    title = _text_of(_child(root, "PrjInfo", "NamePrj"))
    if not title:
        title = _text_of(_child(award, "BoQ", "BoQInfo", "Name"))
    if not title:
        title = _text_of(_child(root, "PrjInfo", "LblPrj"))

    auftraggeber = _text_of(_child(award, "OWN", "Address", "Name1")) or None
    currency_raw = (
        _text_of(_child(root, "PrjInfo", "Cur"))
        or _text_of(_child(award, "AwardInfo", "Cur"))
        or None
    )

    doc = GaebDocument(
        source_document_id=source_document_id,
        version_label=version_label,
        title=title,
        auftraggeber=auftraggeber,
        currency_raw=currency_raw,
        groups=[],
        items=[],
        structural_conflicts=[],
    )

    boq_body = _child(award, "BoQ", "BoQBody")
    if boq_body is not None:
        _walk_xml_body(
            boq_body,
            doc,
            depth=0,
            lg_nr="",
            lg_title="",
            ulg_nr="",
            ulg_title="",
            group_index=None,
        )
    return doc


def parse_gaeb_xml(root: ET.Element, source_document_id: str) -> ONLVParseResult:
    """Parse a namespaced ``<GAEB>`` DA-XML document into the internal model."""
    return _build_gaeb_tender(_collect_gaeb_xml_doc(root, source_document_id))


def _ensure_group(doc: GaebDocument, lg_nr: str, lg_title: str, ulg_nr: str, ulg_title: str) -> int:
    """Append the group unless an identical (lg, ulg) pair exists; return index."""
    idx = next(
        (i for i, g in enumerate(doc.groups) if g.lg_nr == lg_nr and g.ulg_nr == ulg_nr), None
    )
    if idx is None:
        doc.groups.append(
            GaebGroup(
                lg_nr=lg_nr,
                lg_title=lg_title,
                ulg_nr=ulg_nr,
                ulg_title=ulg_title,
            )
        )
        idx = len(doc.groups) - 1
    elif not doc.groups[idx].ulg_title and ulg_title:
        doc.groups[idx].ulg_title = ulg_title
    return idx


def _walk_xml_body(
    body: ET.Element,
    doc: GaebDocument,
    depth: int,
    lg_nr: str,
    lg_title: str,
    ulg_nr: str,
    ulg_title: str,
    group_index: int | None,
) -> None:
    """Recursive BoQBody walk: BoQCtgy categories nest, Itemlists hold items.

    A level-1 category only RECORDS its code/title (``pending`` context); a
    group node materializes when a level-2 category or an Itemlist actually
    appears beneath it — no phantom groups for childless categories.
    """
    for child in body:
        tag = _local(child.tag)
        if tag == "BoQCtgy":
            code = (child.get("RNoPart") or "").strip()
            label = re.sub(r"\s+", " ", _flatten_text_block(_child(child, "LblTx"))).strip()
            if depth == 0:
                new_lg, new_lg_title, new_ulg, new_ulg_title = code, label, "", ""
                new_group_index: int | None = None
            elif depth == 1:
                new_lg, new_lg_title, new_ulg, new_ulg_title = lg_nr, lg_title, code, label
                dup = any(g.lg_nr == new_lg and g.ulg_nr == new_ulg for g in doc.groups)
                if dup:
                    doc.structural_conflicts.append(
                        {
                            "field": "Hierarchy.code",
                            "observed": code,
                            "expected": "unique category codes among siblings",
                            "evidence": (
                                f"duplicate GAEB category code {code!r} under LG "
                                f"{new_lg!r}; the frozen hierarchy keys groups by "
                                f"code and cannot represent both"
                            ),
                        }
                    )
                    continue
                new_group_index = _ensure_group(doc, new_lg, new_lg_title, new_ulg, new_ulg_title)
            else:
                doc.structural_conflicts.append(
                    {
                        "field": "Hierarchy.depth",
                        "observed": f"BoQCtgy nesting depth {depth + 1}",
                        "expected": "max 2 category levels (frozen HG/OG/LG/ULG model)",
                        "evidence": (
                            f"GAEB category {code!r} nests deeper than 2 levels "
                            f"(under LG {lg_nr!r}/ULG {ulg_nr!r}); the frozen "
                            f"four-level hierarchy cannot place it"
                        ),
                    }
                )
                continue
            inner = _child(child, "BoQBody")
            if inner is not None:
                _walk_xml_body(
                    inner,
                    doc,
                    depth + 1,
                    new_lg,
                    new_lg_title,
                    new_ulg or ulg_nr,
                    new_ulg_title or ulg_title,
                    new_group_index,
                )
        elif tag == "Itemlist":
            cur = group_index
            if cur is None:
                # Items without a level-2 category: synthesize ULG "00"
                # (root-level items synthesize LG "00" as well).
                eff_lg, eff_lg_title = (lg_nr or "00"), lg_title
                cur = _ensure_group(doc, eff_lg, eff_lg_title, "00", "")
            for item_el in _children(child, "Item"):
                _collect_xml_item(item_el, doc, cur)
        # Remark: project-level note, not a tender position (see report §mapping).


def _collect_xml_item(item_el: ET.Element, doc: GaebDocument, group_index: int) -> None:
    """Map one GAEB XML <Item> into the intermediate model (raw values)."""
    src_ordinal = (item_el.get("RNoPart") or "").strip()
    qty_el = _child(item_el, "Qty")
    tbd_el = _child(item_el, "QtyTBD")
    qty_tbd = tbd_el is not None and _text_of(tbd_el).lower() in _QTY_TBD_TEXTS
    qty_raw = _text_of(qty_el) or None
    unit_src = _text_of(_child(item_el, "QU"))

    detail = _flatten_text_block(
        _child(item_el, "Description", "CompleteText", "DetailTxt", "Text")
    )
    outline = _flatten_text_block(
        _child(item_el, "Description", "CompleteText", "OutlineText", "OutlTxt", "TextOutlTxt")
    )
    stl = _child(item_el, "Description", "StLNo")
    lb_ref = _text_of(stl) or None

    doc.items.append(
        GaebItem(
            group_index=group_index,
            src_ordinal=src_ordinal,
            kurztext=outline,
            langtext=detail or None,
            qty_raw=qty_raw,
            qty_tbd=qty_tbd,
            unit_src=unit_src,
            lb_reference=lb_ref,
        )
    )


# ---------------------------------------------------------------------------
# GAEB 2000 fixed-format parser (.p83 phase files)
# ---------------------------------------------------------------------------

_BLOCK_RE = re.compile(r"^#begin\[(.+?)\]\s*(.*)$")
_END_RE = re.compile(r"^#end\[.*?\].*$")
_ENTRY_RE = re.compile(r"^\[(.+?)\](.*)\[end\]\s*$")


def _parse_p83_blocks(text: str) -> dict:
    """Parse ``#begin[X]`` blocks into nested dicts with __entries__/__blocks__."""
    root: dict = {"__name__": "GAEB", "__entries__": {}, "__blocks__": []}
    stack = [root]
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _BLOCK_RE.match(line)
        if m:
            block: dict[str, Any] = {"__name__": m.group(1), "__entries__": {}, "__blocks__": []}
            stack[-1]["__blocks__"].append(block)
            stack.append(block)
            continue
        if _END_RE.match(line):
            if len(stack) > 1:
                stack.pop()
            continue
        m = _ENTRY_RE.match(line)
        if m:
            key, value = m.group(1), m.group(2).strip()
            stack[-1]["__entries__"].setdefault(key, value)
    return root


def _rtf_unwrap(text: str) -> str:
    """Strip the RTF wrapper GAEB 2000 puts around text (``{\\rtf1…}``).

    Representation-only: the plain text content is preserved verbatim;
    ``\\par`` becomes a newline. No word, digit or punctuation is altered.
    """
    t = text.strip()
    if t.startswith("{\\rtf1"):
        t = t[len("{\\rtf1") :]
        t = t.removesuffix("}")
    return t.replace("\\par", "\n").strip()


def _blocks_named(block: dict, name: str) -> list[dict]:
    return [b for b in block.get("__blocks__", []) if b["__name__"] == name]


def _entry(block: dict[str, Any], key: str) -> str:
    return str(block.get("__entries__", {}).get(key, ""))


def parse_gaeb_2000(text: str, source_document_id: str) -> ONLVParseResult:
    """Parse a GAEB 2000 phase file (``#begin[GAEB]`` blocks) into the model."""
    root = _parse_p83_blocks(text)
    # The file's own ``#begin[GAEB]`` block becomes the single child of the
    # synthetic root — descend into it so lookups start at GAEB level.
    if len(root["__blocks__"]) == 1 and root["__blocks__"][0]["__name__"] == "GAEB":
        root = root["__blocks__"][0]

    prj = next(iter(_blocks_named(root, "PrjInfo")), {})
    vergabe = next(iter(_blocks_named(root, "Vergabe")), {})
    lv = next(iter(_blocks_named(vergabe, "LV")), {})
    ag = next(iter(_blocks_named(vergabe, "AG")), {})
    ag_adresse = next(iter(_blocks_named(ag, "Adresse")), {})
    lv_info = next(iter(_blocks_named(lv, "LVInfo")), {})

    dp = _entry(vergabe, "DP") or "83"
    version_label = f"GAEB-2000-P{dp}"

    # Level lengths from LVGlied ([Typ]LVStufe/[Laenge]n); default 2,2,3.
    lengths = []
    for glied in _blocks_named(lv_info, "LVGlied"):
        try:
            lengths.append(int(_entry(glied, "Laenge") or 0))
        except ValueError:
            continue
    l1_len = lengths[0] if lengths and lengths[0] else 2
    l2_len = lengths[1] if len(lengths) > 1 and lengths[1] else 2

    doc = GaebDocument(
        source_document_id=source_document_id,
        version_label=version_label,
        title=_entry(prj, "Name") or _entry(prj, "Bez") or _entry(lv_info, "Name"),
        auftraggeber=_entry(ag_adresse, "Name1") or None,
        currency_raw=_entry(prj, "Wae") or _entry(prj, "WaeBez") or None,
        groups=[],
        items=[],
        structural_conflicts=[],
    )

    def walk(
        bereich: dict,
        depth: int,
        lg_nr: str,
        lg_title: str,
        ulg_nr: str,
        ulg_title: str,
        group_index: int | None,
    ) -> None:
        oz = _entry(bereich, "OZ").strip()
        bez = re.sub(r"\s+", " ", _entry(bereich, "BezTx")).strip()
        if depth == 0:
            lg_nr, lg_title, ulg_nr, ulg_title = oz[:l1_len] or "00", bez, "", ""
            group_index = None
        elif depth == 1:
            ulg_nr, ulg_title = oz[l1_len : l1_len + l2_len] or "00", bez
            group_index = _ensure_group(doc, lg_nr, lg_title, ulg_nr, ulg_title)
        else:
            doc.structural_conflicts.append(
                {
                    "field": "Hierarchy.depth",
                    "observed": f"LVBereich nesting depth {depth + 1}",
                    "expected": "max 2 category levels (frozen HG/OG/LG/ULG model)",
                    "evidence": (
                        f"GAEB 2000 LVBereich OZ={oz!r} nests deeper than 2 "
                        f"levels; the frozen four-level hierarchy cannot place it"
                    ),
                }
            )
            return
        positions_here = _blocks_named(bereich, "Position")
        cur = group_index
        if cur is None and positions_here:
            # Positions directly under a level-1 area: synthesize ULG "00".
            cur = _ensure_group(doc, lg_nr, lg_title, "00", "")
        if cur is not None:
            for pos in positions_here:
                _collect_p83_position(pos, doc, cur)
        for child_bereich in _blocks_named(bereich, "LVBereich"):
            walk(child_bereich, depth + 1, lg_nr, lg_title, ulg_nr, ulg_title, group_index)

    for bereich in _blocks_named(lv, "LVBereich"):
        walk(bereich, 0, "", "", "", "", None)

    return _build_gaeb_tender(doc)


def _collect_p83_position(pos: dict, doc: GaebDocument, group_index: int) -> None:
    oz = _entry(pos, "OZ").strip()
    menge = _entry(pos, "Menge")
    frmenge = _entry(pos, "FrMenge").strip().upper()
    me = _entry(pos, "ME")
    beschreibung = next(iter(_blocks_named(pos, "Beschreibung")), {})

    doc.items.append(
        GaebItem(
            group_index=group_index,
            src_ordinal=oz or "<missing OZ>",
            kurztext=_rtf_unwrap(_entry(beschreibung, "Kurztext")),
            langtext=_rtf_unwrap(_entry(beschreibung, "Langtext")) or None,
            qty_raw=menge or None,
            qty_tbd=frmenge in _QTY_TBD_TEXTS,
            unit_src=me,
        )
    )


# ---------------------------------------------------------------------------
# GAEB 90 fixed-format parser (.d83 phase files)
# ---------------------------------------------------------------------------


def parse_gaeb_90(text: str, source_document_id: str) -> ONLVParseResult:
    """Parse a GAEB 90 phase file (line records) into the model.

    Record layout (verified against real D83 output): 2-char record type,
    type-specific payload columns, 6-digit sequence number in the last six
    columns of every line. Record 21: OZ in cols 2..9, flag region cols
    11..22 (bidder-quantity ``X``), 11-digit implied-3dp quantity in cols
    23..33, unit from col 34.
    """
    title = ""
    proj_name = ""
    auftraggeber = ""
    currency_raw: str | None = None
    version_label = "GAEB-90-D83"

    groups: list[GaebGroup] = []
    items: list[GaebItem] = []

    stack: list[tuple[str, str]] = []  # (oz, title) for open categories
    cur_item: GaebItem | None = None

    def group_index_for(oz: str) -> int:
        """Materialize the (lg, ulg) group for an item OZ — lazily, so
        childless categories never become phantom hierarchy nodes. Titles
        come from the currently open category stack (record 12)."""
        l1 = oz[:2] or "00"
        l2 = oz[2:4] if len(oz) > 2 else "00"
        idx = next((i for i, g in enumerate(groups) if g.lg_nr == l1 and g.ulg_nr == l2), None)
        if idx is None:
            lg_title = next((t for o, t in stack if o == l1), "")
            ulg_title = next((t for o, t in stack if o == l1 + l2), "")
            groups.append(GaebGroup(lg_nr=l1, lg_title=lg_title, ulg_nr=l2, ulg_title=ulg_title))
            idx = len(groups) - 1
        return idx

    for raw_line in text.splitlines():
        if len(raw_line) < 2:
            continue
        rec = raw_line[:2]
        if rec in ("T0", "T9", "70", "99", "20"):
            continue
        if rec == "00":
            m = re.search(r"(\d{2})L\s", raw_line)
            if m:
                version_label = f"GAEB-90-D{m.group(1)}"
            continue

        # Payload: everything after the record type, before the sequence no.
        payload = raw_line[2 : len(raw_line) - 6].rstrip() if len(raw_line) > 8 else ""

        if rec == "01":
            title = payload[:40].strip() or payload.strip()
        elif rec == "02":
            proj_name = payload.strip()
        elif rec == "03":
            auftraggeber = payload.strip()
        elif rec == "08":
            tokens = payload.split()
            currency_raw = tokens[-1] if tokens else None
        elif rec == "11":
            stack.append((raw_line[2:10].strip(), ""))
        elif rec == "12":
            if stack:
                oz, _t = stack[-1]
                stack[-1] = (oz, payload.strip())
        elif rec == "21":
            oz = raw_line[2:10].strip()
            flags = raw_line[10:22]
            qty_field = raw_line[23:34].strip()
            # GAEB 90 quantities are 11 digits with 3 IMPLIED decimals
            # ("00000001000" = 1.000) — reinsert the decimal point so
            # _parse_decimal sees the stated value, never a 1000x lie.
            if qty_field.isdigit() and len(qty_field) >= 4:
                qty_field = f"{qty_field[:-3]}.{qty_field[-3:]}"
            unit_src = raw_line[34 : len(raw_line) - 6].rstrip() if len(raw_line) > 40 else ""
            cur_item = GaebItem(
                group_index=group_index_for(oz),
                src_ordinal=oz,
                kurztext="",
                langtext=None,
                qty_raw=qty_field or None,
                qty_tbd="X" in flags,
                unit_src=unit_src,
            )
            items.append(cur_item)
        elif rec == "25":
            if cur_item is not None:
                cur_item.kurztext = payload.strip()
        elif rec == "26":
            if cur_item is not None:
                line_text = payload.strip()
                cur_item.langtext = (
                    (cur_item.langtext + "\n" + line_text) if cur_item.langtext else line_text
                )
        elif rec == "31" and stack:
            stack.pop()

    doc = GaebDocument(
        source_document_id=source_document_id,
        version_label=version_label,
        title=title or proj_name,
        auftraggeber=auftraggeber or None,
        currency_raw=currency_raw,
        groups=groups,
        items=items,
        structural_conflicts=[],
    )
    return _build_gaeb_tender(doc)


__all__ = [
    "GaebDocument",
    "GaebGroup",
    "GaebItem",
    "parse_gaeb_90",
    "parse_gaeb_2000",
    "parse_gaeb_xml",
]
