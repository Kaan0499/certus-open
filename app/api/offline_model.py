"""Deterministic "recorded" model_call for OFFLINE / DEMO mode.

This is the shared home for the deterministic T05 model adapter that the
native stack (``scripts/run_stack_native.py --model offline``) and the demo
mode (``CERTUS_DEMO_MODE=1``) both inject in place of the live LLM gateway.

It is driven entirely by the REAL T05 prompt and the pasted supplier reply
text: for every LV position disclosed in the prompt (``POS <number> | ...``),
if that exact position number appears in the reply, it is priced with a stable
deterministic price and a citation resolving to the page/line it was found on.
Positions the reply omits are never invented (the pipeline reports them
unpriced — a genuine R1 KO), so an offline/demo run exercises the real
compliance gate.

Self-contained (stdlib only: re, hashlib, json) so it can be imported by
tests, the launcher and the API without pulling the whole app.
"""

from __future__ import annotations

import hashlib
import json
import re

__all__ = ["make_deterministic_model_call"]

_TOKEN_RE = re.compile(r"token: (\S+)")
_SRC_DOC_RE = re.compile(r"source_document_id: (\S+)")
_SRC_FMT_RE = re.compile(r"source_format: (\S+)")
_SOURCE_BLOCK_RE = re.compile(
    r"SOURCE TEXT \(Docling export of ONE supplier reply\)\n(.*?)\n\nLV POSITIONS ASKED FOR",
    re.DOTALL,
)
_PAGE_MARKER_RE = re.compile(r"^----\s*page\s+(\d+)\s*----$")
_DISCLOSED_RE = re.compile(r"POS (\S+) \| .*? \| Menge (\S+) (\S+) \|")


def _deterministic_price(position_number: str) -> str:
    digest = hashlib.sha256(position_number.encode("utf-8")).hexdigest()
    cents = int(digest[:6], 16) % 99000
    return f"{10.00 + cents / 100.0:.2f}"


def _line_unit_price(text: str) -> str | None:
    """Parse the Einheitspreis (EP) from a demo supplier-reply line.

    Demo reply lines use fixed columns like a real Austrian supplier quote::

        <POS>  <MENGE>  <EINHEIT>  <EP>  <GESAMT>  <Kurztext …>

    where ``tokens[3]`` is the Austrian-comma unit price (e.g. ``42,50``).
    Returns ``None`` when the line does not follow the format, so callers can
    fall back to the stable hash price — the offline mode stays deterministic
    either way.
    """
    tokens = text.split()
    if len(tokens) < 5:
        return None
    if re.fullmatch(r"[+-]?\d{1,7}([.,]\d{1,3})?", tokens[3]) is None:
        return None
    return tokens[3].replace(",", ".")


def _deterministic_confidence(position_number: str, source_document_id: str) -> float:
    """Deterministic, per-(position, supplier) confidence in 0.85..0.99.

    The source_document_id (one per supplier reply) varies the value so two
    suppliers quoting the same position get different confidences — and every
    value clears the Preisspiegel auto-select threshold, so an OFFLINE demo
    run never stalls the gate on a "human confirmation required" row.
    """
    digest = hashlib.sha256(f"{position_number}#{source_document_id}".encode()).hexdigest()
    return round(0.85 + (int(digest[:6], 16) % 15) / 100.0, 2)


def make_deterministic_model_call():
    """Return a deterministic ``(system, user) -> raw JSON`` T05 model adapter."""

    def model_call(system: str, user: str) -> str:
        token_m = _TOKEN_RE.search(user)
        src_doc_m = _SRC_DOC_RE.search(user)
        src_fmt_m = _SRC_FMT_RE.search(user)
        if not (token_m and src_doc_m and src_fmt_m):
            raise AssertionError(
                "offline_model: prompt missing REQUEST METADATA "
                "(token/source_document_id/source_format) — prompt shape drifted?"
            )
        token, source_document_id, source_format = (
            token_m.group(1),
            src_doc_m.group(1),
            src_fmt_m.group(1),
        )
        disclosed = {pos: (qty, unit) for pos, qty, unit in _DISCLOSED_RE.findall(user)}
        src_m = _SOURCE_BLOCK_RE.search(user)
        source_text = src_m.group(1) if src_m else ""

        # Index source lines by (page, line-number) like the real Docling text.
        page_lines: list[tuple[int, int, str]] = []
        page: int | None = None
        line_no = 0
        for raw in source_text.splitlines():
            stripped = raw.strip()
            page_m = _PAGE_MARKER_RE.match(stripped)
            if page_m:
                page = int(page_m.group(1))
                line_no = 0
                continue
            if not stripped or page is None:
                continue
            line_no += 1
            page_lines.append((page, line_no, stripped))

        lines: list[dict] = []
        for pos, (qty, unit) in disclosed.items():
            # Exact-token match: the position number must not be a fragment of
            # a longer dotted/alphanumeric code (e.g. K1.01 inside K1.01A).
            pat = re.compile(r"(?<![\w.])" + re.escape(pos) + r"(?![\w.])")
            for pg, ln, text in page_lines:
                if pat.search(text):
                    # Data-driven EP when the reply line carries one (fixed
                    # demo columns); stable hash price otherwise.
                    unit_price = _line_unit_price(text) or _deterministic_price(pos)
                    lines.append(
                        {
                            "raw_line_id": f"p{pg}-L{ln}",
                            "source_text": text,
                            "position_number": pos,
                            "unit_price": unit_price,
                            "quantity": qty,
                            "unit": unit,
                            "line_total": None,
                            "lead_time_days": None,
                            "alternative": False,
                            "confidence": _deterministic_confidence(pos, source_document_id),
                            "citation": {
                                "source_document_id": source_document_id,
                                "page": pg,
                                "clause": f"L{ln}",
                                "snippet": text,
                            },
                            "notes": None,
                        }
                    )
                    break  # first page/line carrying the position number wins
        return json.dumps(
            {
                "schema_version": "1.0",
                "token": token,
                "source_document_id": source_document_id,
                "source_format": source_format,
                "quote": {"status": "received", "currency": "EUR", "conditions": []},
                "lines": lines,
                "unmapped": [],
            },
            ensure_ascii=False,
        )

    return model_call
