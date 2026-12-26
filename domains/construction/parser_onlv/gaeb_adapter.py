"""GAEB FALLBACK ADAPTER (X31/D31/D81/P81 XML) — Wave 2b.

Not every contracting authority sends .ONLV; many deliver GAEB dialects. The
validated trunk (``parser.parse_onlv`` + ``adapter_gaeb``) covers real A2063,
the legacy ``<ONLV>`` export, GAEB DA-XML (DA83/DA86) and the GAEB 90/2000
FIXED-FORMAT phase files. GAEB 2000-era XML shapes (X31/D31/D81/P81: a
``<GAEB>`` root with ``<GAEBInfo>``, ``<Boq>/<BoqBody>/<BoqCtgyItem>``
categories and ``<Itemlist>/<Item>`` entries carrying ``Qtly``/``QU``/
``ShortText``/``DspItemDesc``) share the ``<GAEB>`` root with DA-XML but NOT
its structure: the trunk's dialect router cannot tell them apart and would
send them to the DA-XML parser, which finds no ``Award/BoQ`` and dies with a
misleading "no GAEB items" error. This module is the typed fallback.

Element paths mapped (local names, any namespace — X31/D31/D81/P81 variants):

    <GAEB>                      root (``GAEB_DA_XML`` ns → trunk delegation)
      <GAEBInfo @Version>       version label ("GAEB-X31" …)
      <PrjInfo><NamePrj>        title  (fallbacks: LblPrj/Name, Boq/BoqInfo)
      <PrjInfo><Cur>            currency (fallback: Boq/BoqInfo/Cur)
      <Award|Offer>/<Boq>       tender container (also root-level <Boq>)
        <BoqBody>               body (categories walked directly if absent)
          <BoqCtgyItem>         category, nests via inner <BoqBody> (max 2
            @RNoPart | <ItemRNo>  levels; code → frozen 2-char OenormCode,
            <LblTx>               deeper nesting is a structural conflict)
            <Itemlist>
              <Item @RNoPart | <ItemRNo>
                <Qtly> | <Qty>        quantity (Austrian comma accepted)
                <QtyTBD>              "Ja/Yes/X" → quantity deferred to bidder
                <QU> | <Unit>         unit
                <ShortText>           kurztext (fallback: DspItemDesc)
                <DspItemDesc>         langtext (paragraph blocks flattened)
              </Item>

Everything maps into the shared intermediate ``GaebDocument`` model and is
built by ``adapter_gaeb._build_gaeb_tender``, so the internal parsed
structure (frozen-contract ``StructuredTender`` + ``ExtractionResult``) is
EXACTLY what the ONLV/GAEB trunk produces — same escalation discipline
(``ONLVFieldError`` / ``ONLVContractEscalationError``), never silent garbage.
Unknown/unsupported shapes raise the package's typed errors.

``parse_with_fallback`` is the one-shot ingest entry point. Fallback
precedence (documented contract):

1. GAEB-shaped (``looks_like_gaeb``) → ``parse_gaeb``: ``GAEB_DA_XML``-
   namespaced documents delegate to the trunk DA-XML parser, everything else
   walks THIS module's X31/D31/D81/P81 paths. A GAEB-shaped file missing
   required parts fails TYPED here — it is never re-routed, because a second
   interpretation of GAEB content would be a guess.
2. Everything else → ``parser.parse_onlv``: real A2063 / legacy ``<ONLV>`` /
   GAEB 2000 + GAEB 90 fixed formats / typed ``<onlb>`` rejection / typed
   unknown-root error. Garbage fails typed (``ONLVMalformedError``).

The sniff runs FIRST because X31/D31/D81/P81 share the ``<GAEB>`` root with
DA-XML: the trunk router would fail such a document with the DA-XML parser's
misleading "no items" error before the right walker ever sees it.

Pure stdlib XML via ``secure_xml`` (XXE-safe) — no new dependencies.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from spec.contracts.base import new_id

from .adapter_gaeb import (
    _QTY_TBD_TEXTS,
    GaebDocument,
    GaebItem,
    _build_gaeb_tender,
    _ensure_group,
    _flatten_text_block,
    parse_gaeb_xml,
)
from .errors import ONLVSchemaError
from .parser import ONLVParseResult, parse_onlv
from .secure_xml import fromstring_secure

#: How far the cheap structural sniff reads.
_SNIFF_WINDOW = 65536

_FIRST_TAG_RE = re.compile(r"<([A-Za-z_][\w.\-]*)")
_SCHEMA_HINT_RE = re.compile(r"\b(?:X31|D31|D81|P81)\b")
_GROUP_CODE_RE = re.compile(r"[A-Z0-9]{2}")

#: Title element chains, first non-empty flattened text wins.
_TITLE_CHAINS: tuple[tuple[str, ...], ...] = (
    ("PrjInfo", "NamePrj"),
    ("PrjInfo", "LblPrj"),
    ("PrjInfo", "Name"),
    ("Boq", "BoqInfo", "LblBoq"),
    ("Boq", "BoqInfo", "Name"),
    ("BoQ", "BoQInfo", "Name"),
)


def _local(tag: str) -> str:
    """Strip the ``{namespace}`` prefix from an XML tag."""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _first(parent: ET.Element | None, *names: str) -> ET.Element | None:
    """First direct child whose local tag is one of ``names``, or None."""
    if parent is None:
        return None
    for child in parent:
        if _local(child.tag) in names:
            return child
    return None


def _descend(parent: ET.Element | None, *names: str) -> ET.Element | None:
    """Walk a descendant chain by local names (any namespace)."""
    cur = parent
    for name in names:
        cur = _first(cur, name)
    return cur


def _children(parent: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in parent if _local(child.tag) == name]


def _text_of(el: ET.Element | None) -> str:
    if el is None or el.text is None:
        return ""
    return el.text.strip()


# ---------------------------------------------------------------------------
# Structural sniffing
# ---------------------------------------------------------------------------


def _first_element_tag(window: str) -> str | None:
    """The first real element's tag, skipping XML decl / comments / doctype."""
    pos = 0
    while True:
        lt = window.find("<", pos)
        if lt < 0:
            return None
        if window.startswith("<?", lt) or window.startswith("<!", lt):
            gt = window.find(">", lt)
            if gt < 0:
                return None
            pos = gt + 1
            continue
        match = _FIRST_TAG_RE.match(window, lt)
        return match.group(1) if match else None


def looks_like_gaeb(text: str) -> bool:
    """Cheap structural GAEB sniff (container facts only, no content claims).

    True when the first element is a ``<GAEB>`` root, or when the head of
    the document carries at least two independent GAEB markers (gaeb.de
    namespace, ``<GAEB``/``<GAEBInfo`` element, ``<Boq``/``<BoQ`` container,
    X31/D31/D81/P81 schema hint next to a GAEB marker). An .ONLV document
    never matches, so sniffing never misroutes the ONLV path.
    """
    if not text:
        return False
    window = text[:_SNIFF_WINDOW]
    if _first_element_tag(window) == "GAEB":
        return True
    markers = 0
    if "gaeb.de" in window:
        markers += 1
    if "<GAEB" in window:
        markers += 1
    if "<Boq" in window or "<BoQ" in window:
        markers += 1
    if markers and "GAEB" in window and _SCHEMA_HINT_RE.search(window):
        markers += 1
    return markers >= 2


# ---------------------------------------------------------------------------
# X31/D31/D81/P81 XML walking
# ---------------------------------------------------------------------------


def _group_code(raw: str) -> str:
    """Normalize a category code to the frozen OenormCode alphabet.

    A two-character alphanumeric code is kept verbatim; anything longer is
    truncated to its first two characters (same prefix rule as the GAEB 2000
    parser's ``oz[:l1_len]``); empty/garbage falls back to ``"00"``. Raw
    codes survive in the citation clauses via the item ordinals.
    """
    code = raw.strip().upper()
    if _GROUP_CODE_RE.fullmatch(code):
        return code
    if _GROUP_CODE_RE.fullmatch(code[:2]):
        return code[:2]
    return "00"


def _boq_container(root: ET.Element) -> ET.Element | None:
    """The ``<Boq>``/``<BoQ>`` tender container (root-, Award- or Offer-level)."""
    for chain in ((), ("Award",), ("Offer",)):
        boq = _first(_descend(root, *chain), "Boq", "BoQ")
        if boq is not None:
            return boq
    return None


def _version_label(root: ET.Element) -> str:
    info = _first(root, "GAEBInfo")
    version = ""
    if info is not None:
        version = (info.get("Version") or info.get("Vers") or "").strip()
        version = version or _text_of(_first(info, "Vers", "Version"))
    return f"GAEB-{version}" if version else "GAEB-XML"


def _title_of(root: ET.Element) -> str:
    for chain in _TITLE_CHAINS:
        text = _flatten_text_block(_descend(root, *chain))
        if text:
            return text
    return ""


def _auftraggeber_of(root: ET.Element) -> str | None:
    for chain in (("Award", "OWN", "Address", "Name1"), ("OWN", "Address", "Name1")):
        text = _text_of(_descend(root, *chain))
        if text:
            return text
    return None


def _currency_of(root: ET.Element) -> str | None:
    for chain in (("PrjInfo", "Cur"), ("Boq", "BoqInfo", "Cur")):
        text = _text_of(_descend(root, *chain))
        if text:
            return text
    return None


def _collect_item(item_el: ET.Element, doc: GaebDocument, group_index: int) -> None:
    """Map one X31/D31/D81/P81 ``<Item>`` into the shared intermediate model.

    Raw source values only — the frozen-contract mapping (3dp quantities,
    60-char kurztext, 2-char ordinals, typed escalation) is shared with the
    trunk via ``adapter_gaeb._build_gaeb_tender``.
    """
    src_ordinal = (item_el.get("RNoPart") or "").strip() or _text_of(
        _first(item_el, "ItemRNo", "RNoPart")
    )
    tbd_el = _first(item_el, "QtyTBD")
    qty_tbd = tbd_el is not None and _text_of(tbd_el).lower() in _QTY_TBD_TEXTS
    qty_raw = _text_of(_first(item_el, "Qtly", "Qty")) or None
    unit_src = _text_of(_first(item_el, "QU", "Unit"))

    short = _flatten_text_block(_first(item_el, "ShortText"))
    detail = _flatten_text_block(_first(item_el, "DspItemDesc", "LangText", "DetailTxt"))
    # ShortText is the outline text; DspItemDesc the detail. When only the
    # detail exists it doubles as the kurztext (nothing is fabricated).
    if short:
        kurztext, langtext = short, detail
    else:
        kurztext, langtext = detail, ""

    doc.items.append(
        GaebItem(
            group_index=group_index,
            src_ordinal=src_ordinal or "<missing ItemRNo>",
            kurztext=kurztext,
            langtext=langtext or None,
            qty_raw=qty_raw,
            qty_tbd=qty_tbd,
            unit_src=unit_src,
        )
    )


def _walk_body(
    body: ET.Element,
    doc: GaebDocument,
    depth: int,
    lg_nr: str,
    lg_title: str,
    ulg_nr: str,
    ulg_title: str,
    group_index: int | None,
) -> None:
    """Recursive BoqBody walk (same discipline as the trunk DA-XML walker).

    Categories nest via an inner ``<BoqBody>`` (canonical GAEB) or directly
    (tolerated); childless categories never become phantom groups; items
    without a level-2 category synthesize ULG "00".
    """
    for child in body:
        tag = _local(child.tag)
        if tag in ("BoqCtgyItem", "BoQCtgy"):
            code_raw = (child.get("RNoPart") or "").strip() or _text_of(
                _first(child, "ItemRNo", "RNoPart")
            )
            label = _flatten_text_block(_first(child, "LblTx", "LblBoq", "LblTxt"))
            if depth == 0:
                new_lg, new_lg_title, new_ulg, new_ulg_title = _group_code(code_raw), label, "", ""
                new_index = None
            elif depth == 1:
                new_lg, new_lg_title, new_ulg, new_ulg_title = (
                    lg_nr,
                    lg_title,
                    _group_code(code_raw),
                    label,
                )
                new_index = _ensure_group(doc, new_lg, new_lg_title, new_ulg, new_ulg_title)
            else:
                doc.structural_conflicts.append(
                    {
                        "field": "Hierarchy.depth",
                        "observed": f"BoqCtgyItem nesting depth {depth + 1}",
                        "expected": "max 2 category levels (frozen HG/OG/LG/ULG model)",
                        "evidence": (
                            f"GAEB category {code_raw!r} nests deeper than 2 levels "
                            f"(under LG {lg_nr!r}/ULG {ulg_nr!r}); the frozen "
                            f"four-level hierarchy cannot place it"
                        ),
                    }
                )
                continue
            # Canonical GAEB nests categories via an inner body container; a
            # category without one is recursed into DIRECTLY (its children
            # are nested categories and Itemlists at the next depth).
            inner = _first(child, "BoqBody", "BoQBody")
            container = inner if inner is not None else child
            _walk_body(
                container,
                doc,
                depth + 1,
                new_lg,
                new_lg_title,
                new_ulg or ulg_nr,
                new_ulg_title or ulg_title,
                new_index,
            )
        elif tag in ("Itemlist", "ItemList"):
            cur = group_index
            if cur is None:
                eff_lg = lg_nr or "00"
                cur = _ensure_group(doc, eff_lg, lg_title, "00", "")
            for item_el in _children(child, "Item"):
                _collect_item(item_el, doc, cur)


def parse_gaeb(text: str, source_document_id: str | None = None) -> ONLVParseResult:
    """Parse a GAEB XML document into the internal parsed tender structure.

    X31/D31/D81/P81 shapes walk this module's element paths (see module
    docstring); ``GAEB_DA_XML``-namespaced documents delegate to the trunk
    DA-XML adapter. The result is the SAME structure the ONLV parser
    returns — ``ONLVParseResult`` with a frozen-contract ``StructuredTender``.

    Raises:
        ONLVMalformedError: Not valid XML or a DTD/XXE attempt.
        ONLVSchemaError: Root is not ``<GAEB>``, or the document carries no
            ``<Boq>``/``<BoQ>`` tender structure, or no items at all.
        ONLVFieldError: A field value violates an ÖNORM invariant.
        ONLVContractEscalationError: A structure the frozen contract cannot
            represent (identical escalation discipline to the trunk).
    """
    root = fromstring_secure(text.removeprefix("\ufeff"))
    if _local(root.tag) != "GAEB":
        raise ONLVSchemaError(f"expected a <GAEB> root element, got <{root.tag}>")
    if source_document_id is None:
        source_document_id = new_id("onlv")

    namespace = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""
    if namespace.startswith("http://www.gaeb.de/GAEB_DA_XML/"):
        # DA83/DA86 DA-XML: the validated trunk adapter owns this shape.
        return parse_gaeb_xml(root, source_document_id)

    boq = _boq_container(root)
    if boq is None:
        raise ONLVSchemaError(
            "GAEB document carries no <Boq>/<BoQ> tender structure "
            f"(root children: {[_local(c.tag) for c in root]})"
        )

    doc = GaebDocument(
        source_document_id=source_document_id,
        version_label=_version_label(root),
        title=_title_of(root),
        auftraggeber=_auftraggeber_of(root),
        currency_raw=_currency_of(root),
        groups=[],
        items=[],
        structural_conflicts=[],
    )
    body_el = _first(boq, "BoqBody", "BoQBody")
    body = body_el if body_el is not None else boq
    _walk_body(body, doc, depth=0, lg_nr="", lg_title="", ulg_nr="", ulg_title="", group_index=None)
    return _build_gaeb_tender(doc)


def parse_with_fallback(text: str, source_document_id: str | None = None) -> ONLVParseResult:
    """Parse tender text as ONLV, with the GAEB adapter as the typed fallback.

    Precedence (documented contract, see module docstring):

    1. ``looks_like_gaeb(text)`` → :func:`parse_gaeb` — GAEB XML shapes
       (X31/D31/D81/P81 here, ``GAEB_DA_XML`` delegated to the trunk). A
       GAEB-shaped file missing required parts fails TYPED, never re-routed.
    2. otherwise → ``parser.parse_onlv`` — real A2063 / legacy ``<ONLV>`` /
       GAEB 2000 + GAEB 90 fixed formats / typed ``<onlb>`` rejection.
    """
    if looks_like_gaeb(text):
        return parse_gaeb(text, source_document_id)
    return parse_onlv(text, source_document_id)


__all__ = ["looks_like_gaeb", "parse_gaeb", "parse_with_fallback"]
