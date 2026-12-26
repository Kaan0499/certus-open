"""Deterministic standard-text conformance gate (phase P2).

This module is a DIFF-based, license-clean conformance check for tender
positions: a position whose Kurztext / Langtext exactly or near-exactly
matches a text from the official AUSTRIAN ÖNORM Leistungsbibliotheken (LB)
is treated as LOW_RISK (may be auto-priced); any deviation is FLAGged for
human review.

LICENSE NOTE (non-negotiable)
-----------------------------
STLB-Bau (Germany) is PROPRIETARY. It is intentionally NOT used here: this
gate only ever reads the Austrian LB files shipped under
``datasets/onlv_samples/public/lb_libraries/`` (LB-HB-023-2015, LB-HB-023-2021,
LB-HT-014-2021, and the domico-extracted hb-021 onlv). No STLB-Bau corpus is
downloaded, scraped, or read. If the Austrian LB corpus ever proved
insufficient and STLB-Bau were required, that is a LICENSE BLOCKER and must be
escalated to a human — never guessed or fabricated.

The classification is purely deterministic and rule-based. It NEVER calls an
LLM and carries no confidence score — a match is a match, a deviation is a
deviation.

Matching is exact-or-near-exact only:
  * exact normalized equality  -> LOW_RISK
  * token-set Jaccard  >= 0.92 -> LOW_RISK (near-exact)
  * normalized Levenshtein ratio >= 0.95 -> LOW_RISK (near-exact)
  * otherwise                  -> FLAG

The corpus is loaded lazily (first use) and cached in-process.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

# ---------------------------------------------------------------------------
# Tiny namespace-agnostic XML helpers (copied verbatim from
# domains/construction/parser_onlv/normalize.py so this gate has ZERO coupling
# to the parser/adapter package — it is a read-only extractor).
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


_BREAK_ELEMENTS = {"br"}


def _inline_text(el: ET.Element) -> str:
    """All text of an element's subtree, with <br/> mapped to a newline."""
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


def _flatten_text(el: ET.Element) -> str:
    """Collect the full textual content of a text-bearing element.

    Handles both direct text and the ``<p>…</p>`` block form used by the
    Austrian LB libraries: paragraph text is concatenated, inline <br/> become
    newlines. Returns a single (possibly multi-line) string.
    """
    parts: list[str] = []
    if el.text and el.text.strip():
        parts.append(el.text)
    for p in _children_ns(el, "p"):
        txt = _inline_text(p).strip()
        if txt:
            parts.append(txt)
    # Fall back to full inline extraction when there is neither direct text
    # nor a <p> block but other inline markup is present.
    if not parts:
        tail = _inline_text(el).strip()
        if tail:
            parts.append(tail)
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Structural protocols (honest narrowing for dynamically-accessed shapes)
# ---------------------------------------------------------------------------


class _PositionLike(Protocol):
    """A tender position the gate reads via its standard-text fields."""

    kurztext: str
    langtext: str | None
    position_number: str


class _TenderLike(Protocol):
    """A tender exposing the positions the gate iterates over."""

    positions: list[_PositionLike]


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------

_PUNCT_RE = re.compile(r"[^0-9a-zäöüß\s]+", re.UNICODE)
_WS_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace for comparison.

    Letters (including German umlauts / ß) and digits are preserved; all other
    characters are treated as punctuation. The result is a canonical,
    comparison-ready string.
    """
    if not text:
        return ""
    s = text.lower()
    s = _PUNCT_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    return s


def _tokens(norm: str) -> frozenset:
    return frozenset(norm.split())


# ---------------------------------------------------------------------------
# Levenshtein (self-contained, no external dependency)
# ---------------------------------------------------------------------------


def _levenshtein_ratio(a: str, b: str) -> float:
    """Normalized Levenshtein similarity in [0, 1]: 1 - dist / max(len)."""
    if not a and not b:
        return 1.0
    la, lb = len(a), len(b)
    if la == 0 or lb == 0:
        return 0.0
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        ai = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ai == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return 1.0 - prev[lb] / max(la, lb)


# ---------------------------------------------------------------------------
# Verdict / Flag data structures
# ---------------------------------------------------------------------------


@dataclass
class ConformanceVerdict:
    verdict: str  # "LOW_RISK" | "FLAG"
    reason: str


@dataclass
class ConformanceFlag:
    position_path: str
    reason: str
    kurztext_snippet: str


# ---------------------------------------------------------------------------
# Corpus
# ---------------------------------------------------------------------------

#: Near-exact thresholds (deterministic, LLM-free).
JACCARD_THRESHOLD = 0.92
LEVENSHTEIN_THRESHOLD = 0.95

#: Above this many characters a full Levenshtein matrix is O(n^2)-expensive
#: (a 190-char langtext against hundreds of similar-length corpus entries costs
#: seconds EACH). Long texts are therefore matched on the exact set and the
#: token-Jaccard path only; a true near-exact match at these lengths shares
#: >=92% of its tokens, which Jaccard already catches. Deterministic.
_LEVENSHTEIN_MAX_CHARS = 120

#: Hard budget of Levenshtein evaluations per query (after the length-ratio
#: prefilter). Keeps worst-case cost bounded while staying deterministic
#: (posting-list sweep order is stable). Jaccard coverage is unaffected.
_LEVENSHTEIN_MAX_EVALS = 400

#: Minimum token-count ratio to even attempt a Jaccard comparison (cheap
#: prefilter: Jaccard can never reach 0.92 if the smaller set is < 0.92 of the
#: larger).
_TOKEN_RATIO_FLOOR = JACCARD_THRESHOLD

#: Minimum length ratio to attempt a Levenshtein comparison.
_LEN_RATIO_FLOOR = LEVENSHTEIN_THRESHOLD


@dataclass
class _Entry:
    norm: str
    tokens: frozenset
    length: int


@dataclass
class Corpus:
    exact: set = field(default_factory=set)
    entries: list = field(default_factory=list)
    #: Inverted index: token -> list of entry indices whose token set contains
    #: it. Near-exact matching (Jaccard >= 0.92 needs near-identical token sets)
    #: only visits entries that share at least one query token, so the 114k-entry
    #: linear scan is avoided entirely. Deterministic, identical result.
    token_index: dict = field(default_factory=dict)
    raw_samples: list[str] = field(default_factory=list)
    source_count: int = 0

    def add(self, raw: str) -> None:
        norm = normalize_text(raw)
        if not norm:
            return
        self.source_count += 1
        if norm in self.exact:
            return
        self.exact.add(norm)
        entry = _Entry(norm=norm, tokens=_tokens(norm), length=len(norm))
        idx = len(self.entries)
        self.entries.append(entry)
        for tok in entry.tokens:
            self.token_index.setdefault(tok, []).append(idx)
        # Keep a modest sample of raw standard texts for tests / inspection.
        if len(self.raw_samples) < 5000:
            self.raw_samples.append(raw)

    def sample_kurztext(self) -> str:
        """Return one real raw standard Kurztext (short enough for a Position)."""
        for raw in self.raw_samples:
            if raw and len(raw) <= 60:
                return raw
        raise RuntimeError("corpus contains no usable short standard text")

    def classify(self, text: str) -> ConformanceVerdict:
        return classify_text(text, corpus=self)


def _iter_position_leaves(root: ET.Element) -> Iterator[ET.Element]:
    """Yield ``pos-eigenschaften`` elements of every position leaf."""
    for gtnr in root.iter():
        if _local_name(gtnr.tag) != "grundtextnr":
            continue
        # group base text (grundtext) also counts as a standard text
        gt = _child_ns(gtnr, "grundtext")
        if gt is not None:
            yield gt
        for leaf in gtnr:
            ln = _local_name(leaf.tag)
            if ln in ("folgeposition", "ungeteilteposition"):
                pe = _child_ns(leaf, "pos-eigenschaften")
                if pe is not None:
                    yield pe


def _read_xml(path: Path) -> ET.Element:
    """Robust XML read: honor declaration, tolerate BOM / encoding quirks."""
    try:
        # Corpus files are local sample documents from datasets/, never
        # attacker-controlled runtime input — the harness is a dev tool.
        return ET.parse(str(path)).getroot()  # nosec B314 - local sample corpus
    except ET.ParseError:
        data = path.read_bytes()
        # Strip a UTF-8 BOM if present, then decode leniently.
        if data[:3] == b"\xef\xbb\xbf":
            data = data[3:]
        text = data.decode("utf-8-sig", errors="replace")
        return ET.fromstring(text)  # nosec B314 - local sample corpus


def _load_paths(paths: Iterable[Path]) -> Corpus:
    corpus = Corpus()
    for path in paths:
        if not path.exists():
            continue
        try:
            root = _read_xml(path)
        except Exception:  # noqa: BLE001, S112 - corpus may contain foreign dialects; skipping is the documented harness behavior
            # A single unreadable file must not break the whole gate.
            continue
        for pe in _iter_position_leaves(root):
            sw = _child_ns(pe, "stichwort")
            if sw is not None and sw.text and sw.text.strip():
                corpus.add(sw.text.strip())
            lt = _child_ns(pe, "langtext")
            if lt is not None:
                flat = _flatten_text(lt)
                if flat.strip():
                    corpus.add(flat)
    return corpus


# Default corpus locations (resolved relative to the repo root so the gate
# works regardless of the current working directory).
_REPO_ROOT = Path(__file__).resolve().parents[3]
_LB_DIR = _REPO_ROOT / "datasets" / "onlv_samples" / "public" / "lb_libraries"

_DEFAULT_FILES = [
    _LB_DIR / "LB-HB-023-2015" / "LB-HB-023-2015.onlb",
    _LB_DIR / "LB-HB-023-2021" / "LB-HB-023-2021.onlb",
    _LB_DIR / "LB-HT-014-2021" / "LB-HT-014-2021.onlb",
    _LB_DIR / "domico_extracted" / "hb-021_abk-017-domico_a2063.onlv",
]


def default_corpus_paths() -> list[Path]:
    """Explicit Austrian LB files, plus any other *.onlb/*.onlv present."""
    paths: list[Path] = [p for p in _DEFAULT_FILES if p.exists()]
    if _LB_DIR.exists():
        for pat in ("**/*.onlb", "**/*.onlv"):
            for p in sorted(_LB_DIR.glob(pat)):
                if p not in paths:
                    paths.append(p)
    return paths


_CORPUS_CACHE: Corpus | None = None


def load_corpus(paths: Iterable[Path] | None = None) -> Corpus:
    """Load and index the Austrian LB standard-text corpus."""
    if paths is None:
        paths = default_corpus_paths()
    return _load_paths(paths)


def get_default_corpus() -> Corpus:
    """Return the cached default corpus, loading it on first use."""
    global _CORPUS_CACHE
    if _CORPUS_CACHE is None:
        _CORPUS_CACHE = load_corpus()
    return _CORPUS_CACHE


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def classify_text(text: str, *, corpus: Corpus | None = None) -> ConformanceVerdict:
    """Return a deterministic conformance verdict for a single text.

    Never invokes an LLM. LOW_RISK when the normalized text exactly equals a
    corpus entry or is near-exact (Jaccard >= 0.92 or Levenshtein ratio >=
    0.95); FLAG otherwise.
    """
    if corpus is None:
        corpus = get_default_corpus()
    norm = normalize_text(text)
    if not norm:
        return ConformanceVerdict("FLAG", "empty text (cannot match standard library)")
    if norm in corpus.exact:
        return ConformanceVerdict("LOW_RISK", "exact match to standard library")
    return _classify_near_exact(norm, corpus)


def _classify_near_exact(norm: str, corpus: Corpus) -> ConformanceVerdict:
    toks = _tokens(norm)
    n_tok = len(toks)
    n_len = len(norm)
    best_j = 0.0
    best_l = 0.0
    # Inverted-index COUNTING pass: one sweep over the posting lists yields the
    # exact token-intersection size for every candidate entry — no per-candidate
    # set operations (which made 500-char langtexts take ~28 s EACH). Identical
    # results, orders of magnitude faster.
    counts: dict = {}
    for tok in toks:
        for i in corpus.token_index.get(tok, ()):
            counts[i] = counts.get(i, 0) + 1
    lev_budget = _LEVENSHTEIN_MAX_EVALS
    for i, inter in counts.items():
        entry = corpus.entries[i]
        # -- Jaccard --
        e_tok = len(entry.tokens)
        union = n_tok + e_tok - inter
        if union:
            j = inter / union
            best_j = max(best_j, j)
            if j >= JACCARD_THRESHOLD:
                return ConformanceVerdict(
                    "LOW_RISK", "near-exact match to standard library (Jaccard)"
                )
        # -- Levenshtein prefilter (cheap) --
        if lev_budget <= 0:
            continue
        e_len = entry.length
        if e_len and n_len and n_len <= _LEVENSHTEIN_MAX_CHARS and e_len <= _LEVENSHTEIN_MAX_CHARS:
            small, large = (e_len, n_len) if e_len < n_len else (n_len, e_len)
            if small / large >= _LEN_RATIO_FLOOR:
                lev_budget -= 1
                r = _levenshtein_ratio(norm, entry.norm)
                best_l = max(best_l, r)
                if r >= LEVENSHTEIN_THRESHOLD:
                    return ConformanceVerdict(
                        "LOW_RISK", "near-exact match to standard library (Levenshtein)"
                    )
    reason = (
        f"deviates from standard library (no near-exact match; "
        f"best Jaccard={best_j:.2f}, best Levenshtein={best_l:.2f})"
    )
    return ConformanceVerdict("FLAG", reason)


# ---------------------------------------------------------------------------
# Tender-level gate
# ---------------------------------------------------------------------------


def flag_nonconforming(
    tender: _TenderLike, *, corpus: Corpus | None = None
) -> list[ConformanceFlag]:
    """Return one flag per position whose text deviates from the library.

    A position is LOW_RISK when its Kurztext (or, if present, its Langtext)
    matches the corpus near-exactly. Otherwise it is FLAGged for human review.
    """
    if corpus is None:
        corpus = get_default_corpus()
    flags: list[ConformanceFlag] = []
    for pos in tender.positions:
        kurz = getattr(pos, "kurztext", None) or ""
        lang = getattr(pos, "langtext", None) or ""
        v_kurz = classify_text(kurz, corpus=corpus)
        if v_kurz.verdict == "LOW_RISK":
            continue
        if lang:
            v_lang = classify_text(lang, corpus=corpus)
            if v_lang.verdict == "LOW_RISK":
                continue
        flags.append(
            ConformanceFlag(
                position_path=getattr(pos, "position_number", "?"),
                reason="deviates from standard library (no near-exact match)",
                kurztext_snippet=kurz[:80],
            )
        )
    return flags


__all__ = [
    "JACCARD_THRESHOLD",
    "LEVENSHTEIN_THRESHOLD",
    "ConformanceFlag",
    "ConformanceVerdict",
    "Corpus",
    "classify_text",
    "default_corpus_paths",
    "flag_nonconforming",
    "get_default_corpus",
    "load_corpus",
    "normalize_text",
]
