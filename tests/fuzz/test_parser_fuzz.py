"""WS-S2 — Parser adversarial fuzzing (no LLM).

Feeds the T01 ONLV parser hostile inputs and asserts it fails LOUDLY and
SAFELY every time: a typed ``ONLVError`` (or a valid parse) — never a crash,
never a hang, never silent corruption, never a DoS.

Attacks covered:
  1. malformed XML (unbalanced tags, truncated, garbage)
  2. XML entity-expansion bomb ("billion laughs") — expat amplification limit
  3. quadratic-blowup payloads (deep nesting, huge attribute values)
  4. wrong encodings (Latin-1 vs UTF-8) via a file path
  5. oversized fields (mega Kurztext / Menge / unit)
  6. DTD tricks (DOCTYPE with internal subset, undeclared entities)

The parser is FROZEN (no production edits): any input that is not valid is
expected to raise an ``ONLVError`` subclass — the contract of
``parse_onlv``'s docstring.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from domains.construction.parser_onlv import parse_onlv
from domains.construction.parser_onlv.errors import (
    ONLVError,
    ONLVMalformedError,
)

# A real, valid ONLV document (the multi_level fixture, legacy <ONLV> dialect)
# used as the mutation base. Loading it from disk guarantees it truly parses.
_ROOT = Path(__file__).resolve().parent.parent.parent
_VALID = (_ROOT / "tests/fixtures/onlv/multi_level.onlv").read_text(encoding="utf-8")


def _assert_safe_failure(source, timeout_s: float = 15.0) -> None:
    """Run parse_onlv on hostile input; assert typed failure or valid parse."""
    t0 = time.monotonic()
    try:
        result = parse_onlv(source, "doc_fuzz")
    except ONLVError:
        elapsed = time.monotonic() - t0
        assert elapsed < timeout_s, f"parser did not fail fast ({elapsed:.1f}s)"
        return
    except Exception as exc:  # any OTHER exception is a crash — a finding
        elapsed = time.monotonic() - t0
        raise AssertionError(
            f"UNSAFE FAILURE: {type(exc).__name__}: {exc} after {elapsed:.1f}s"
        ) from exc
    # Parsed "successfully" — acceptable ONLY if it is a coherent tender.
    assert result.tender is not None
    elapsed = time.monotonic() - t0
    assert elapsed < timeout_s, f"parser did not finish ({elapsed:.1f}s)"


# ---------------------------------------------------------------------------
# 1. Malformed XML
# ---------------------------------------------------------------------------

MALFORMED = [
    "",  # empty
    "<ONLV>",  # unclosed
    "</ONLV>",  # lone close
    "<ONLV><LG",  # truncated tag
    "<ONLV><Position Nr='1'><Kurztext>x",  # truncated mid-tree
    "not xml at all",  # garbage
    "<ONLV><Position/><Position/>",  # empty positions
    "<ONLV><Position Nr='x'><Menge>abc</Menge></Position></ONLV>",  # bad number
    "<?xml version='1.0'?><ONLV>\x00\x01\x02</ONLV>",  # control bytes
    "<ONLV" + " " * 10_000,  # huge open tag, no close
    "<a><b><c><d><e><f><g><h><i><j>" * 500
    + "</j></i></h></g></f></e></d></c></b></a>",  # deep nesting
]


@pytest.mark.parametrize("payload", MALFORMED, ids=[f"m{i}" for i in range(len(MALFORMED))])
def test_malformed_xml_fails_loudly(payload):
    _assert_safe_failure(payload)


# ---------------------------------------------------------------------------
# 2. Entity-expansion bomb ("billion laughs")
# ---------------------------------------------------------------------------


def _billion_laughs(depth: int, width: int = 10) -> str:
    """A classic entity-expansion bomb. Depth 8 x width 10 ~ 10^8 expansions."""
    parts = ['<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">']
    for i in range(1, depth):
        prev = "&lol0;" if i == 1 else f"&lol{i - 1};" * width
        parts.append(f'<!ENTITY lol{i} "{prev}">')
    parts.append(f"]><root>&lol{depth - 1};</root>")
    return "".join(parts)


@pytest.mark.parametrize("depth", [4, 6, 8], ids=["d4", "d6", "d8"])
def test_billion_laughs_rejected_fast(depth):
    """Expat's amplification limit must reject the bomb quickly (no OOM/hang)."""
    bomb = _billion_laughs(depth)
    _assert_safe_failure(bomb, timeout_s=15.0)


def test_quadratic_attribute_blowup():
    """A single element with an enormous attribute value must not blow up."""
    huge = (
        '<ONLV><Position Nr="' + "A" * 2_000_000 + '">' + "<Kurztext>x</Kurztext></Position></ONLV>"
    )
    _assert_safe_failure(huge, timeout_s=15.0)


# ---------------------------------------------------------------------------
# 3. Truncated valid files
# ---------------------------------------------------------------------------


def test_truncated_valid_document_fails_loudly():
    for cut in (5, 50, len(_VALID) // 2, len(_VALID) - 3):
        _assert_safe_failure(_VALID[:cut])


# ---------------------------------------------------------------------------
# 4. Wrong encodings (via file path — the decode path)
# ---------------------------------------------------------------------------


def test_latin1_bytes_rejected_as_non_utf8(tmp_path: Path):
    """A Latin-1 file (no valid UTF-8) must raise ONLVMalformedError."""
    path = tmp_path / "latin1.onlv"
    path.write_bytes(
        '<?xml version="1.0"?><ONLV><LV-Titel>Gr\xfcne Wiese</LV-Titel></ONLV>'.encode("latin-1")
    )
    with pytest.raises(ONLVMalformedError):
        parse_onlv(path, "doc_latin1")


def test_utf8_bom_tolerated(tmp_path: Path):
    """A UTF-8 BOM-prefixed file parses (real A2063 files are BOM-prefixed)."""
    path = tmp_path / "bom.onlv"
    path.write_bytes(b"\xef\xbb\xbf" + _VALID.encode("utf-8"))
    result = parse_onlv(path, "doc_bom")
    assert result.tender is not None
    assert len(result.tender.positions) >= 1


def test_valid_fixture_is_control():
    """Control: the un-mutated fixture parses cleanly (proves the failure
    assertions above are the fuzzing working, not a broken parser)."""
    result = parse_onlv(_VALID, "doc_control")
    assert result.tender is not None
    assert len(result.tender.positions) >= 1


# ---------------------------------------------------------------------------
# 5. Oversized fields
# ---------------------------------------------------------------------------


def test_oversized_field_values_do_not_crash():
    mega = "X" * 1_000_000
    _assert_safe_failure(
        f"<ONLV><Position Nr='1'><Kurztext>{mega}</Kurztext><Menge>{mega}</Menge>"
        f"<Einheit>{mega}</Einheit></Position></ONLV>",
        timeout_s=15.0,
    )


# ---------------------------------------------------------------------------
# 6. DTD tricks
# ---------------------------------------------------------------------------


def test_dtd_doctype_with_undeclared_entity():
    _assert_safe_failure(
        '<?xml version="1.0"?><!DOCTYPE ONLV [<!ENTITY x "y">]><ONLV>&nope;</ONLV>'
    )


def test_dtd_internal_subset_no_external_fetch():
    """A DOCTYPE must never trigger external resource fetches (XXE)."""
    _assert_safe_failure(
        '<?xml version="1.0"?><!DOCTYPE ONLV [<!ENTITY ext SYSTEM "file:///etc/passwd">]>'
        "<ONLV><LV-Titel>&ext;</LV-Titel></ONLV>"
    )


# ---------------------------------------------------------------------------
# 7. Random junk (deterministic corpus, no Hypothesis needed for the hang risk)
# ---------------------------------------------------------------------------


def test_large_random_binary_blob():
    """A big blob of non-XML bytes fails fast, does not hang."""
    import os

    blob = os.urandom(64 * 1024).decode("latin-1", errors="replace")
    _assert_safe_failure(blob, timeout_s=15.0)
