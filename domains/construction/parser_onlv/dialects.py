"""DIALECT DETECTION for the ONLV ingest path (dialect-adapter layer).

Runs BEFORE any strict parsing and classifies the source into one of the
known ONLV-family / GAEB dialects from the raw bytes — root element +
namespace for XML dialects, format markers for the non-XML GAEB
fixed-format dialects. Detection is read-only sniffing: it never alters
the data and never guesses content, it only names the container.

Dialects:
  A2063_ONLV   official ÖNORM A 2063 XML — lowercase ``<onlv>`` root in the
               ``http://www.oenorm.at/schema/A2063/<date>`` namespace.
  LEGACY_ONLV  Certus's own exported dialect — uppercase no-namespace
               ``<ONLV>`` root (T09 writer / synthetic corpus).
  GAEB_XML     GAEB DA-XML — ``<GAEB>`` root in a
               ``http://www.gaeb.de/GAEB_DA_XML/...`` namespace (DA83/DA86).
  GAEB_2000    GAEB 2000 fixed-format phase files (``#begin[GAEB]`` blocks,
               ANSI/latin-1 text) — ``.p83`` etc.
  GAEB_90      GAEB 90 fixed-format phase files (line records with trailing
               sequence numbers, ANSI/latin-1 text) — ``.d83`` etc.
  ONLB_LIBRARY official ``<onlb>`` Leistungsbibliothek (LB text library) —
               recognized but deliberately NOT mapped to a tender.
  UNKNOWN      anything else — the caller raises its usual schema error.

The detector also reports the byte encoding it had to use to read the
sniffing window, so the fixed-format adapters can decode the full file the
same way instead of re-guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

#: Official ÖNORM A 2063 namespace prefix (version date appended).
A2063_NS_PREFIX = "http://www.oenorm.at/schema/A2063/"

#: GAEB DA-XML namespace prefix (datadirectory/version appended).
GAEB_NS_PREFIX = "http://www.gaeb.de/GAEB_DA_XML/"


class ONLVDialect(str, Enum):
    """Container dialects the ingest path can recognize."""

    A2063_ONLV = "a2063-onlv"
    LEGACY_ONLV = "legacy-onlv"
    GAEB_XML = "gaeb-xml"
    GAEB_2000 = "gaeb-2000"
    GAEB_90 = "gaeb-90"
    ONLB_LIBRARY = "onlb-library"
    UNKNOWN = "unknown"


@dataclass
class DialectInfo:
    """Result of dialect detection (container facts only, never content)."""

    dialect: ONLVDialect
    encoding: str  # encoding used to decode the sniff window
    root_tag: str | None = None  # local root element name (XML dialects)
    namespace: str | None = None  # root namespace URI (XML dialects)
    detail: str = ""  # human-readable evidence for the decision


#: First "real" element in an XML document: skips the declaration, comments
#: and whitespace before the root tag, then captures the element name and,
#: when present, the default namespace declaration.
_ROOT_TAG_RE = re.compile(
    r"<([A-Za-z_][\w.\-]*)"  # element name
    r"((?:\s+[\w:\-]+\s*=\s*\"[^\"]*\")*)"  # attribute run (double-quoted)
    r"\s*/?>",
)

_XMLNS_RE = re.compile(r'xmlns\s*=\s*"([^"]*)"')

#: GAEB 2000 phase file marker (first meaningful token of the file).
_GAEB2000_MARKER = "#begin[GAEB]"

#: GAEB 90 line record: 2-char type at column 0, 6-digit sequence number at
#: end of line (e.g. ``21OZ...  000001``). Verified against real D83 output.
_GAEB90_LINE_RE = re.compile(r"^\d{2}.*\d{6}\s*$")


def _decode_sniff(data: bytes) -> tuple[str, str]:
    """Decode the sniffing window, BOM-aware, tolerant for non-XML text.

    Returns ``(text, encoding_name)``. UTF-8 family first (strict), then
    cp1252 — the ANSI codepage every real GAEB 90/2000 phase file uses.
    """
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace"), "utf-8-sig"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace"), "utf-16"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "cp1252"


def _classify_xml_root(root_tag: str | None, namespace: str | None) -> ONLVDialect:
    """Map a sniffed XML root + namespace onto a dialect."""
    if root_tag is None:
        return ONLVDialect.UNKNOWN
    if root_tag == "onlv" and namespace and namespace.startswith(A2063_NS_PREFIX):
        return ONLVDialect.A2063_ONLV
    if root_tag == "onlv":
        # lowercase <onlv> outside the official namespace is still the
        # A2063 grammar shape; treat it as the official dialect so the
        # strict parser's own root check produces its precise error.
        return ONLVDialect.A2063_ONLV
    if root_tag == "ONLV":
        return ONLVDialect.LEGACY_ONLV
    if root_tag == "GAEB":
        return ONLVDialect.GAEB_XML
    if root_tag == "onlb":
        return ONLVDialect.ONLB_LIBRARY
    return ONLVDialect.UNKNOWN


def _looks_like_gaeb90(text: str) -> bool:
    """Heuristic for GAEB 90 fixed-format: most non-empty lines are 2-char
    record types followed by payload and a 6-digit sequence number."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 3:
        return False
    hits = sum(1 for ln in lines if _GAEB90_LINE_RE.match(ln))
    return hits >= max(3, int(len(lines) * 0.8))


def detect_dialect(data: bytes) -> DialectInfo:
    """Classify raw source bytes into an :class:`ONLVDialect`.

    Purely structural sniffing on the head of the document — no content is
    interpreted, nothing is fabricated. See module docstring for the
    dialect list.
    """
    window = data[:65536]
    text, encoding = _decode_sniff(window)
    stripped = text.lstrip()

    # -- Non-XML GAEB fixed formats ---------------------------------------
    if stripped.startswith(_GAEB2000_MARKER):
        return DialectInfo(
            dialect=ONLVDialect.GAEB_2000,
            encoding=encoding,
            detail="starts with '#begin[GAEB]' (GAEB 2000 phase-file blocks)",
        )
    if _looks_like_gaeb90(stripped):
        return DialectInfo(
            dialect=ONLVDialect.GAEB_90,
            encoding=encoding,
            detail="line records with 2-char types + 6-digit sequence numbers",
        )

    # -- XML family --------------------------------------------------------
    root_tag: str | None = None
    namespace: str | None = None
    pos = 0
    while True:
        lt = text.find("<", pos)
        if lt < 0:
            break
        if text.startswith("<?", lt) or text.startswith("<!", lt):
            # skip declaration / comment before the root element
            gt = text.find(">", lt)
            if gt < 0:
                break
            pos = gt + 1
            continue
        m = _ROOT_TAG_RE.match(text, lt)
        if m is not None:
            root_tag = m.group(1)
            xmlns = _XMLNS_RE.search(m.group(2) or "")
            if xmlns:
                namespace = xmlns.group(1)
        break

    dialect = _classify_xml_root(root_tag, namespace)
    detail = f"root <{root_tag or '?'}>" + (f' xmlns="{namespace}"' if namespace else "")
    return DialectInfo(
        dialect=dialect, encoding=encoding, root_tag=root_tag, namespace=namespace, detail=detail
    )


__all__ = [
    "A2063_NS_PREFIX",
    "GAEB_NS_PREFIX",
    "DialectInfo",
    "ONLVDialect",
    "detect_dialect",
]
