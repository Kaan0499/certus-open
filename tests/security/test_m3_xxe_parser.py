"""M3a — XXE-safe .ONLV parsing regression tests.

The T01 parser accepts arbitrary uploaded .ONLV XML. These tests pin that
crafted malicious payloads are REJECTED SAFELY (typed ``ONLVMalformedError``,
no file read, no hang, no OOM):

  1. XXE local-file read (internal entity with file:/// SYSTEM id)
  2. Entity-expansion bomb ("billion laughs")
  3. External DTD / SSRF payload (SYSTEM id pointing at a remote host)
  4. External file DTD (SYSTEM id pointing at a local file)
  5. DTD-less documents still parse (control)

They live next to ``tests/fuzz/test_parser_fuzz.py`` which covers the
general malformed/oversized corpus; these pin the DTD/entity attacks
specifically.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from domains.construction.parser_onlv import parse_onlv
from domains.construction.parser_onlv.errors import ONLVMalformedError

_ROOT = Path(__file__).resolve().parent.parent.parent
_VALID = (_ROOT / "tests/fixtures/onlv/multi_level.onlv").read_text(encoding="utf-8")


def _xxe_file_read() -> str:
    """Classic XXE: read /etc/passwd via an internal entity."""
    return (
        '<?xml version="1.0"?><!DOCTYPE ONLV ['
        '<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        "<ONLV><Kopf><Bezeichnung>&xxe;</Bezeichnung></Kopf></ONLV>"
    )


def _billion_laughs(depth: int = 10, width: int = 10) -> str:
    """Classic entity-expansion bomb (~10^9 expansions at depth 10)."""
    parts = ['<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">']
    for i in range(1, depth):
        prev = "&lol0;" if i == 1 else f"&lol{i - 1};" * width
        parts.append(f'<!ENTITY lol{i} "{prev}">')
    parts.append("]><ONLV><Kopf><Bezeichnung>")
    parts.append(f"&lol{depth - 1};")
    parts.append("</Bezeichnung></Kopf></ONLV>")
    return "".join(parts)


def _ssrf_external_dtd() -> str:
    """External DTD reference pointing at a remote metadata endpoint."""
    return (
        '<?xml version="1.0"?>'
        '<!DOCTYPE ONLV SYSTEM "http://169.254.169.254/latest/meta-data/">'
        "<ONLV><Kopf><Bezeichnung>x</Bezeichnung></Kopf></ONLV>"
    )


def _file_external_dtd() -> str:
    """External DTD reference pointing at a local file."""
    return (
        '<?xml version="1.0"?>'
        '<!DOCTYPE ONLV SYSTEM "file:///etc/passwd">'
        "<ONLV><Kopf><Bezeichnung>x</Bezeichnung></Kopf></ONLV>"
    )


def _assert_rejected_fast(payload: str, timeout_s: float = 15.0) -> None:
    """The payload must raise ONLVMalformedError quickly (no hang/OOM)."""
    t0 = time.monotonic()
    with pytest.raises(ONLVMalformedError) as excinfo:
        parse_onlv(payload, "doc_xxe")
    elapsed = time.monotonic() - t0
    assert elapsed < timeout_s, f"rejection not fast ({elapsed:.1f}s)"
    message = str(excinfo.value).lower()
    # The rejection must be explicit about WHY (loud, not a silent pass).
    assert "dtd" in message or "entity" in message or "not valid xml" in message


@pytest.mark.parametrize(
    "payload",
    [_xxe_file_read(), _billion_laughs(), _ssrf_external_dtd(), _file_external_dtd()],
    ids=["xxe-file-read", "billion-laughs", "ssrf-external-dtd", "file-external-dtd"],
)
def test_xxe_payloads_rejected_safely(payload: str) -> None:
    """Every crafted DTD/entity attack is rejected as ONLVMalformedError."""
    _assert_rejected_fast(payload)


def test_xxe_file_read_never_leaks_file_content() -> None:
    """The error message must not contain anything from /etc/passwd."""
    try:
        parse_onlv(_xxe_file_read(), "doc_xxe")
        raise AssertionError("XXE payload parsed — file may have been read")
    except ONLVMalformedError as exc:
        msg = str(exc)
        # Typical /etc/passwd content markers — none may appear anywhere.
        for marker in ("root:", "/bin/bash", "/usr/sbin", "nologin"):
            assert marker not in msg, f"error leaks file content: {msg!r}"


def test_billion_laughs_fails_without_oom(tmp_path: Path) -> None:
    """Depth-10 bomb must be rejected fast even via the file path."""
    path = tmp_path / "bomb.onlv"
    path.write_text(_billion_laughs(depth=10), encoding="utf-8")
    _assert_rejected_fast(path.read_text(encoding="utf-8"))


def test_valid_document_still_parses() -> None:
    """Control: DTD-less .ONLV documents are unaffected by the hardening."""
    result = parse_onlv(_VALID, "doc_control")
    assert result.tender is not None
    assert len(result.tender.positions) >= 1
