"""INGEST NORMALIZATION / ADAPTER layer for real-world ÖNORM A 2063 (.onlv) variants.

Runs INSIDE ``parse_onlv`` — BEFORE the strict real-A2063 parser — and converts
the known real-world representations (documented in (field validation) into the canonical shape the FROZEN
contracts (``spec/contracts``) accept. ``spec/contracts`` is never touched;
all messiness stays contained in this adapter.

Lossless, meaning-preserving transforms ONLY:

  N1  Z-marking (C2/C10/E1): the real ``herkunftskennzeichen`` element /
      ``stichwort``-only / no-``langtext`` Z representation is mapped to the
      internal Z concept. Two sub-transforms:
        * ``<langtext><p>…</p>…</langtext>`` (the real ABK8-LV block form) is
          flattened to a plain string — the strict parser only reads direct
          text, so it would otherwise misread the present langtext as empty;
        * a Z position whose langtext is genuinely ABSENT carries its present
          ``stichwort`` into ``langtext`` (the frozen contract requires a
          non-blank langtext for ``is_z_position=True``). The carried text is
          the file's own text — never invented. If neither langtext nor
          stichwort exists, nothing is fabricated: the strict parser's
          Z-langtext escalation still fires.
  N2  Quantities 2dp → 3dp (C5): lossless scale-up (8.50 → 8.500). Only values
      with ≤ 2 decimal places are scaled; 3dp passes through, >3dp / non-
      numeric values are left untouched so the strict parser still escalates.
  N3  Folgepositionen inherit from their Grundtext base (E2): a folgeposition
      whose own ``stichwort``/``langtext``/``einheit``/``lvmenge`` is absent
      inherits the value from the same ``grundtextnr``'s ``grundtext`` element
      — the ÖNORM shared-text semantic. Only ABSENT fields are filled, never
      present values overwritten. If the base carries no value either, nothing
      is fabricated: the strict parser still escalates (absent quantity).
  N4  Origin marker / "+" (E4): representation nuance. ``herkunftskennzeichen``
      tokens are whitespace-canonicalized (" Z " → "Z") and every value ("Z",
      "+", …) passes through losslessly — the marker is never dropped by the
      adapter. (The frozen contract still only models ``Z`` via
      ``is_z_position``; that limitation is an orchestrator decision, not
      papered over here.)
  N5  Empty kurztext (E6): the XSD ``stichwort.group`` alternative
      ``stichwort-kurz`` (+ optional ``stichwort-luecke``) is mapped to the
      canonical ``stichwort`` when ``stichwort`` is absent, and a
      folgeposition may inherit a kurztext (N3). A kurztext that is STILL
      empty after all lossless transforms escalates as a clean TYPED
      ``ONLVContractEscalationError`` — never a raw pydantic leak.

HARD SAFETY LINE (non-negotiable): the adapter may ONLY perform lossless,
meaning-preserving transforms. It NEVER fabricates or alters a price, quantity,
or text. Anything requiring fabrication (missing mandatory price, absent
quantity, non-numeric / >3dp lvmenge, corrupt structure) is left untouched and
still escalates loudly in the strict parser.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator

from .errors import ONLVContractEscalationError

# ---------------------------------------------------------------------------
# Tiny namespace-agnostic helpers (kept local: importing the parser's private
# helpers would create an import cycle — the parser imports this module).
# ---------------------------------------------------------------------------


def _local_name(tag: str) -> str:
    """Strip the ``{namespace}`` prefix from an XML tag."""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _child_ns(parent: ET.Element, name: str) -> ET.Element | None:
    """First direct child with the given local element name, or None."""
    for c in parent:
        if _local_name(c.tag) == name:
            return c
    return None


def _children_ns(parent: ET.Element, name: str) -> list[ET.Element]:
    """All direct children with the given local element name."""
    return [c for c in parent if _local_name(c.tag) == name]


def _text_of(el: ET.Element | None) -> str:
    """Direct text of an element, stripped, or ``""`` when absent."""
    if el is None or el.text is None:
        return ""
    return el.text.strip()


# ---------------------------------------------------------------------------
# N1 — langtext canonicalization (block <p> form -> plain string)
# ---------------------------------------------------------------------------

#: Inline elements inside a ``langtext``/``<p>`` block that carry no text of
#: their own but mark a line break (<br/>).
_BREAK_ELEMENTS = {"br"}


def _inline_text(el: ET.Element) -> str:
    """All text of an element's subtree, with <br/> mapped to a newline.

    Formatting-only markers (al/bl/blo/rw/b/u/i …) contribute their own text
    (usually none) and are otherwise dropped — they are bid/estimator form
    fields the frozen contract's plain-string langtext cannot represent. The
    actual text content is preserved verbatim.
    """
    parts: list[str] = []
    if el.text:
        parts.append(el.text)
    for child in el:
        if _local_name(child.tag) in _BREAK_ELEMENTS:
            parts.append("\n")
        else:
            parts.append(_inline_text(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _flatten_langtext(langtext_el: ET.Element) -> None:
    """Canonicalize ``<langtext><p>…</p>…</langtext>`` into direct text.

    The strict parser reads only direct element text (``_text_ns``), so a
    langtext whose content lives in ``<p>`` children is misread as empty —
    the dominant real-world Z-Positionen convention (ABK8-LV). Flattening is
    lossless: paragraph boundaries become newlines, inline text is preserved.
    A langtext that already carries direct text is left untouched.
    """
    if langtext_el.text and langtext_el.text.strip():
        return  # already in canonical (direct-text) form
    p_els = _children_ns(langtext_el, "p")
    if not p_els:
        return  # nothing to flatten (truly empty langtext stays as-is)
    paragraphs = [_inline_text(p).strip() for p in p_els]
    flat = "\n".join(part for part in paragraphs if part)
    # Canonical form: plain text, no children — exactly what _text_ns reads.
    for child in list(langtext_el):
        langtext_el.remove(child)
    langtext_el.text = flat


# ---------------------------------------------------------------------------
# N2 — quantities: 2dp -> 3dp (lossless scale-up)
# ---------------------------------------------------------------------------

#: Plain decimal, dot or comma separator, 0..2 decimal places. Anything else
#: (3dp, >3dp, non-numeric, exponent, grouped thousands) is left untouched so
#: the strict parser handles it (accept 3dp / escalate the rest).
_LVMENGE_2DP = re.compile(r"^\s*([+-]?\d+)(?:([.,])(\d{1,2}))?\s*$")


def _scale_lvmenge_to_3dp(el: ET.Element) -> None:
    """Losslessly scale a ≤2dp lvmenge to exactly 3dp in place (8.50 → 8.500)."""
    raw = el.text or ""
    m = _LVMENGE_2DP.match(raw)
    if m is None:
        return  # already 3dp, or not a plain ≤2dp decimal — never touch
    int_part, sep, dec = m.group(1), m.group(2), m.group(3)
    dec = (dec or "").ljust(3, "0")
    el.text = f"{int_part}{sep or '.'}{dec}"


# ---------------------------------------------------------------------------
# N4 — herkunftskennzeichen canonicalization (whitespace nuance)
# ---------------------------------------------------------------------------


def _canonical_hk(hk_el: ET.Element | None) -> None:
    """Trim whitespace around the origin marker (" Z " → "Z"). Values pass
    through losslessly; unknown values are never dropped or coerced."""
    if hk_el is not None and hk_el.text:
        hk_el.text = hk_el.text.strip()


# ---------------------------------------------------------------------------
# N5 — kurztext representation (stichwort-kurz -> stichwort)
# ---------------------------------------------------------------------------


def _canonical_kurztext(pe: ET.Element) -> None:
    """Map the XSD ``stichwort-kurz`` alternative into ``stichwort``.

    The XSD ``stichwort.group`` is a choice: either ``stichwort`` (1..60) or
    ``stichwort-kurz`` (1..50) + ``stichwort-luecke`` (0..10). The strict
    parser reads only ``stichwort``; the real Wienerbelgor-Wand file writes
    the kurztext as ``stichwort-kurz``. Only fills when ``stichwort`` is
    absent; ``stichwort-luecke`` (a bidder gap marker, all-empty in real
    data) is left untouched — never concatenated into the text.
    """
    if _child_ns(pe, "stichwort") is not None:
        return  # canonical carrier already present
    kurz = _child_ns(pe, "stichwort-kurz")
    if kurz is None:
        return
    text = (kurz.text or "").strip()
    if not text:
        return
    st = pe.makeelement("stichwort", {})
    st.text = text
    index = list(pe).index(kurz)
    pe.insert(index, st)  # same position as the kurz element had


# ---------------------------------------------------------------------------
# N3 — folgeposition inheritance from the grundtext base
# ---------------------------------------------------------------------------

#: Leaf fields a folgeposition may inherit from its grundtext base when absent.
_INHERITABLE_FIELDS = ("stichwort", "langtext", "einheit", "lvmenge")


def _inherit_from_grundtext(gtnr_el: ET.Element) -> None:
    """Fill ABSENT leaf fields of folgepositionen from the group's base.

    Source: the ``grundtext`` element of the same ``grundtextnr`` — the ÖNORM
    shared-base semantic (its langtext is the group's common text; per the
    official XSD the base may also carry einheit/lvmenge in real files).
    Only absent (missing-or-blank) leaf values are filled; present values are
    NEVER overwritten. If the base carries nothing either, the leaf is left
    untouched and the strict parser still escalates (no fabrication).
    """
    grundtext = _child_ns(gtnr_el, "grundtext")
    if grundtext is None:
        return
    base: dict[str, str] = {
        field: _text_of(_child_ns(grundtext, field)) for field in _INHERITABLE_FIELDS
    }
    if not any(base.values()):
        return  # base carries nothing inheritable
    for leaf in gtnr_el:
        if _local_name(leaf.tag) != "folgeposition":
            continue  # ungeteiltepositionen are standalone; never inherit
        pe = _child_ns(leaf, "pos-eigenschaften")
        if pe is None:
            continue
        for field in _INHERITABLE_FIELDS:
            if _text_of(_child_ns(pe, field)):
                continue  # present value — never overwrite
            value = base[field]
            if not value:
                continue
            existing = _child_ns(pe, field)
            if existing is not None:
                existing.text = value  # blank element -> canonical value
                continue
            child = pe.makeelement(field, {})
            child.text = value
            _insert_canonical(pe, child, field)


def _insert_canonical(pe: ET.Element, child: ET.Element, field: str) -> None:
    """Insert an inherited field at the canonical XSD position (stichwort →
    langtext → …), appending others at the end."""
    index = _CANONICAL_ORDER.get(field, len(pe))
    pe.insert(index, child)


#: XSD group order for the inherited fields (stichwort.group then langtext).
_CANONICAL_ORDER = {"stichwort": 0, "langtext": 1}


# ---------------------------------------------------------------------------
# N5 — typed escalation for a kurztext that is still empty
# ---------------------------------------------------------------------------


def _kurztext_conflicts(
    root: ET.Element, source_document_id: str
) -> ONLVContractEscalationError | None:
    """Build a TYPED escalation for every position whose kurztext is empty
    after all lossless normalization — the E6 fix. Never a raw pydantic leak.

    Returns None when every position carries a kurztext. One conflict entry
    is emitted (deduped like the parser's own conflict collection), carrying
    the count and the first offending location.
    """
    first_loc: str | None = None
    count = 0
    for gtnr in root.iter():
        if _local_name(gtnr.tag) != "grundtextnr":
            continue
        for leaf in gtnr:
            if _local_name(leaf.tag) not in ("folgeposition", "ungeteilteposition"):
                continue
            pe = _child_ns(leaf, "pos-eigenschaften")
            if pe is None:
                continue
            if _text_of(_child_ns(pe, "stichwort")):
                continue
            count += 1
            if first_loc is None:
                first_loc = _xpath_for_position(gtnr, leaf)
    if not count:
        return None
    return ONLVContractEscalationError(
        source_document_id=source_document_id,
        conflicts=[
            {
                "field": "Position.kurztext",
                "observed": "<empty>",
                "expected": "non-blank kurztext, 1..60 chars (frozen contract)",
                "evidence": (
                    f"real A2063 position carries no kurztext after lossless "
                    f"normalization (no stichwort, no stichwort-kurz, no "
                    f"inheritable base value) — {count} position(s), "
                    f"first at {first_loc}; fabricating a kurztext is forbidden"
                ),
            }
        ],
    )


def _xpath_for_position(gtnr: ET.Element, leaf: ET.Element) -> str:
    """Best-effort XPath-like locator for a leaf: ``grundtextnr[@nr]`` plus
    the leaf tag/attribute."""
    ftnr = leaf.get("ftnr")
    return (
        f"/onlv/.../positionen/grundtextnr[@nr='{gtnr.get('nr') or ''}']/"
        f"{_local_name(leaf.tag)}" + (f"[@ftnr='{ftnr}']" if ftnr else "")
    )


# ---------------------------------------------------------------------------
# Structured walk (mirrors the strict parser's _scan_real traversal so the
# normalization sees exactly the same grundtextnr leaves the parser does).
# ---------------------------------------------------------------------------


def _iter_grundtextnr(root: ET.Element) -> Iterator[ET.Element]:
    """Yield every ``grundtextnr`` element of a real A2063 document."""
    body = _child_ns(root, "entwurfs-lv")
    if body is None:
        body = _child_ns(root, "ausschreibungs-lv")
    if body is None:
        return
    for gliederung in body:
        if _local_name(gliederung.tag) not in ("gliederung-hg", "gliederung-og", "gliederung-lg"):
            continue
        lg_container = _child_ns(gliederung, "lg-liste")
        if lg_container is None:
            lg_container = gliederung
        for lg_el in _children_ns(lg_container, "lg"):
            ulg_container = _child_ns(lg_el, "ulg-liste")
            if ulg_container is None:
                ulg_container = lg_el
            for ulg_el in _children_ns(ulg_container, "ulg"):
                posn = _child_ns(ulg_el, "positionen")
                if posn is None:
                    continue
                yield from _children_ns(posn, "grundtextnr")


def _iter_leaves(gtnr: ET.Element) -> Iterator[ET.Element]:
    """Yield every leaf (folgeposition/ungeteilteposition) of a grundtextnr."""
    for leaf in gtnr:
        if _local_name(leaf.tag) in ("folgeposition", "ungeteilteposition"):
            yield leaf


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def normalize_onlv_document(root: ET.Element, source_document_id: str | None = None) -> ET.Element:
    """Normalize a parsed XML tree in place (lossless; see module docstring).

    A no-op for non-real-A2063 documents (e.g. the legacy ``<ONLV>`` dialect
    the T09 exporter writes) — real-world-variant handling only. May raise
    ``ONLVContractEscalationError`` (N5: a kurztext that is still empty after
    every lossless transform) — the only typed error this layer emits.
    """
    if _local_name(root.tag) != "onlv":
        return root

    # -- N4: canonicalize origin markers (whitespace nuance) ---------------
    for hk_el in root.iter():
        if _local_name(hk_el.tag) == "herkunftskennzeichen":
            _canonical_hk(hk_el)

    # -- N5 representation + N1 langtext canonicalization + N3 inheritance --
    for gtnr in _iter_grundtextnr(root):
        grundtext = _child_ns(gtnr, "grundtext")
        if grundtext is not None:
            lt = _child_ns(grundtext, "langtext")
            if lt is not None:
                _flatten_langtext(lt)
        for leaf in _iter_leaves(gtnr):
            pe = _child_ns(leaf, "pos-eigenschaften")
            if pe is None:
                continue
            _canonical_kurztext(pe)  # N5: stichwort-kurz -> stichwort
            lt = _child_ns(pe, "langtext")
            if lt is not None:
                _flatten_langtext(lt)  # N1: <p> block form -> plain string
        _inherit_from_grundtext(gtnr)  # N3: fill absent fields from base

    # -- N2: quantities 2dp -> 3dp (lossless) ------------------------------
    for lv in root.iter():
        if _local_name(lv.tag) == "lvmenge":
            _scale_lvmenge_to_3dp(lv)

    # -- N1: Z position whose text lives only in stichwort ------------------
    # Carry the PRESENT text (the file's own stichwort) into langtext so the
    # frozen rule "a Z-Position requires a non-blank langtext" holds without
    # inventing anything. If the position has no text at all, it is left
    # untouched: the strict parser's Z-langtext escalation still fires.
    for gtnr in _iter_grundtextnr(root):
        for leaf in _iter_leaves(gtnr):
            pe = _child_ns(leaf, "pos-eigenschaften")
            if pe is None:
                continue
            hk_text = _text_of(_child_ns(pe, "herkunftskennzeichen"))
            if hk_text != "Z":
                continue
            if _text_of(_child_ns(pe, "langtext")):
                continue  # langtext present — nothing to carry
            stichwort = _text_of(_child_ns(pe, "stichwort"))
            if not stichwort:
                continue  # nothing present to carry — strict parser escalates
            lt = _child_ns(pe, "langtext")
            if lt is None:
                lt = pe.makeelement("langtext", {})
                pe.append(lt)
            lt.text = stichwort

    # -- N5: typed outcome for a kurztext still empty (never a raw leak) ----
    escalation = _kurztext_conflicts(root, source_document_id or "<unknown>")
    if escalation is not None:
        raise escalation

    return root


__all__ = ["normalize_onlv_document"]
