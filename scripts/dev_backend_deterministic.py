"""THROWAWAY dev launcher — deterministic backend for UI validation.

NOT part of the product. Serves ``app.api.main.create_app()`` with a FAST,
FULLY DETERMINISTIC ``model_call`` injected in place of the live DeepSeek
gateway, so a browser click-through of the T05 "paste supplier reply" step
does not burn 30-150s (and free-tier quota) per request the way the real
gateway would.

The injected model_call NEVER inspects which literal text was typed into the
UI's reply textarea for its content; instead — exactly like
``simulation/run_monte_carlo.py``'s ``_make_model_call`` and
``tests/test_t05_response_ingest.py``'s ``_model_call``/``_proposal``
helpers — it re-derives the token, the disclosed LV positions and the
Docling ``---- page N ----`` anchors straight out of the REAL prompt that
``domains/construction/response_ingest/prompts.py`` renders (the same prompt
a live model would read), and returns a schema-valid
``GroundedExtractorOutput`` JSON string whose citations resolve against
whatever Docling-shaped text was pasted into the textarea. This keeps the
tester in full control of which LV positions get a grounded price per
request (paste a line for every disclosed position -> fully priced; omit a
line -> that position stays unpriced, e.g. to trigger a genuine R1 KO)
without ever hand-writing per-fixture recorded proposals.

Usage (foreground):
    python scripts/dev_backend_deterministic.py

Then, in a second shell:
    cd app/web
    npm run dev            # vite proxies /api/v1 -> http://localhost:8000
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

from app.api.main import create_app  # noqa: E402

_TOKEN_RE = re.compile(r"token: (\S+)")
_SRC_DOC_RE = re.compile(r"source_document_id: (\S+)")
_SRC_FMT_RE = re.compile(r"source_format: (\S+)")
_SOURCE_BLOCK_RE = re.compile(
    r"SOURCE TEXT \(Docling export of ONE supplier reply\)\n(.*?)\n\nLV POSITIONS ASKED FOR",
    re.DOTALL,
)
_PAGE_MARKER_RE = re.compile(r"^----\s*page\s+(\d+)\s*----$")
_POS_IN_LINE_RE = re.compile(r"(Z?\d{2}(?:\.\d{2}){3,4})")
_DISCLOSED_RE = re.compile(r"POS (\S+) \| .*? \| Menge (\S+) (\S+) \|")


def _deterministic_price(position_number: str) -> str:
    """A stable, position-derived price (never random -> reproducible runs)."""
    digest = hashlib.sha256(position_number.encode("utf-8")).hexdigest()
    cents = int(digest[:6], 16) % 99000  # 0.00 .. 989.99
    price = 10.00 + cents / 100.0
    return f"{price:.2f}"


def make_recorded_model_call():
    """A generic recorded ``model_call`` driven entirely by the real prompt.

    Prices EVERY LV position that appears (with a position-number-shaped
    token) inside a ``---- page N ----`` block of the pasted Docling text,
    grounding each line with a citation that resolves against that exact
    text (page + L<n> + verbatim snippet). Positions the tester leaves out
    of the pasted text are never invented, so the pipeline reports them
    unpriced exactly like a real missing supplier line would.
    """

    def model_call(system: str, user: str) -> str:
        token_m = _TOKEN_RE.search(user)
        src_doc_m = _SRC_DOC_RE.search(user)
        src_fmt_m = _SRC_FMT_RE.search(user)
        if not (token_m and src_doc_m and src_fmt_m):
            raise AssertionError(
                "dev_backend_deterministic: prompt is missing REQUEST METADATA "
                "(token/source_document_id/source_format) - prompt shape drifted?"
            )
        token = token_m.group(1)
        source_document_id = src_doc_m.group(1)
        source_format = src_fmt_m.group(1)

        disclosed = {pos: (qty, unit) for pos, qty, unit in _DISCLOSED_RE.findall(user)}

        source_block_m = _SOURCE_BLOCK_RE.search(user)
        source_text = source_block_m.group(1) if source_block_m else ""

        lines: list[dict] = []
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
            pos_m = _POS_IN_LINE_RE.search(stripped)
            if not pos_m:
                continue
            pos = pos_m.group(1)
            qty, unit = disclosed.get(pos, (None, None))
            lines.append(
                {
                    "raw_line_id": f"p{page}-L{line_no}",
                    "source_text": stripped,
                    "position_number": pos,
                    "unit_price": _deterministic_price(pos),
                    "quantity": qty,
                    "unit": unit,
                    "line_total": None,
                    "lead_time_days": None,
                    "alternative": False,
                    "confidence": 0.95,
                    "citation": {
                        "source_document_id": source_document_id,
                        "page": page,
                        "clause": f"L{line_no}",
                        "snippet": stripped,
                    },
                    "notes": None,
                }
            )

        return json.dumps(
            {
                "schema_version": "1.0",
                "token": token,
                "source_document_id": source_document_id,
                "source_format": source_format,
                "quote": {
                    "status": "received",
                    "currency": "EUR",
                    "conditions": [],
                },
                "lines": lines,
                "unmapped": [],
            },
            ensure_ascii=False,
        )

    return model_call


#: NEVER default to <repo>/tasks/ledger.jsonl here: that file is the shared,
#: git-tracked audit ledger other workstreams read/append to. This throwaway
#: validation run gets its own scratch ledger instead.
_LEDGER_PATH = Path(tempfile.gettempdir()) / "certus_dev_backend_ledger.jsonl"

app = create_app(model_call=make_recorded_model_call(), ledger_path=_LEDGER_PATH)


if __name__ == "__main__":
    # F27 (security-testing 2026-09-20): no Server header disclosure.
    # F31 (security-testing 2026-09-20): disable uvicorn's built-in proxy-header
    # client rewriting (default forwarded_allow_ips=127.0.0.1,::1) which would
    # otherwise let a spoofed X-Forwarded-For bypass the app-side rate limiter
    # (F18 trusts XFF only for explicit CERTUS_TRUSTED_PROXY_IPS peers).
    uvicorn.run(
        app, host="0.0.0.0", port=8000, log_level="info", server_header=False, proxy_headers=False
    )
