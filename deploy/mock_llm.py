"""Deterministic OpenAI-compatible mock LLM for Docker E2E runs.

WHY THIS EXISTS
    The real product pipeline requires a working T05 LLM gateway: the Docker
    backend calls CERTUS_LLM_BASE_URL/chat/completions and feeds the answer to
    the GroundedExtractor. CI has no (and must never use) real vendor keys, so
    the E2E stack ships this tiny recorded-response model: the gateway path is
    REAL (HTTP -> llm_gateway -> extractor -> reconcile), only the model brain
    is deterministic.

BEHAVIOUR (mirrors tests/test_t10_orchestrator.py:prompt_driven_model_call)
    * Reads the user prompt: `token:`, `source_document_id:`, `source_format:`
      and the disclosed `POS <nr> |` lines.
    * Emits the RECORDED proposal (exact prices + page/L<n> citations that
      resolve against tests/fixtures/replies/reply_pdf_dump.txt) for every
      disclosed position it knows.
    * If the reply text contains a marker line `MOCK-OMIT:<pos>`, that position
      is NOT priced (drives the genuine R1 COMPLETENESS_UNPRICED_MANDATORY KO
      path through the real rulebook).
    * Unknown disclosed positions are priced with citation=null (honest
      UNGROUNDED -> excluded from the bid by the real reconciler).

Stdlib only; no dependencies in the image.
"""

from __future__ import annotations

import json
import re
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPLY_DOC_ID = "src_pdf_reply_0001"

#: Recorded pricing lines: (unit_price, quantity, unit, line_total, confidence,
#: page, clause, snippet). Snippets/clauses are verified anchors into
#: tests/fixtures/replies/reply_pdf_dump.txt (page 1 -> L8..L11, page 2 -> L2..L3).
RECORDED: dict[str, dict] = {
    "01.01.03.01.01": {
        "raw": "p1-L8",
        "ep": "8.50",
        "qty": "250.000",
        "unit": "m3",
        "total": "2125.00",
        "conf": 0.98,
        "page": 1,
        "clause": "L8",
    },
    "01.01.03.01.02": {
        "raw": "p1-L9",
        "ep": "15.20",
        "qty": "10.000",
        "unit": "m2",
        "total": "152.00",
        "conf": 0.96,
        "page": 1,
        "clause": "L9",
    },
    "01.01.07.03.01": {
        "raw": "p1-L10",
        "ep": "185.00",
        "qty": "45.500",
        "unit": "m3",
        "total": "8417.50",
        "conf": 0.97,
        "page": 1,
        "clause": "L10",
    },
    "01.01.07.03.02": {
        "raw": "p1-L11",
        "ep": "12.50",
        "qty": "45.500",
        "unit": "m3",
        "total": "568.75",
        "conf": 0.95,
        "page": 1,
        "clause": "L11",
    },
    "02.01.13.01.01": {
        "raw": "p2-L2",
        "ep": "3500.00",
        "qty": "1.000",
        "unit": "PA",
        "total": "3500.00",
        "conf": 0.95,
        "page": 2,
        "clause": "L2",
    },
    "02.01.13.01.02": {
        "raw": "p2-L3",
        "ep": "42.00",
        "qty": "120.000",
        "unit": "m2",
        "total": "5040.00",
        "conf": 0.94,
        "page": 2,
        "clause": "L3",
    },
}

SNIPPETS = {
    "p1-L8": "01.01.03.01.01  Aushub Maschinell             250,000   m3   8,50      2.125,00",
    "p1-L9": "01.01.03.01.02  Sonderbodensondierung         10,000    m2   15,20     152,00",
    "p1-L10": "01.01.07.03.01  Stahlbeton C25/30             45,500    m3   185,00    8.417,50",
    "p1-L11": "01.01.07.03.02  Betonpumpenzuschlag           45,500    m3   12,50     568,75",
    "p2-L2": "02.01.13.01.01  Pauschal fuer Gehwegpflaster   1,000     PA   3.500,00  3.500,00",
    "p2-L3": "02.01.13.01.02  Spezialpflaster Naturstein     120,000   m2   42,00     5.040,00",
}


def _line(pos: str, rec: dict) -> dict:
    return {
        "raw_line_id": rec["raw"],
        "source_text": SNIPPETS[rec["raw"]],
        "position_number": pos,
        "unit_price": rec["ep"],
        "quantity": rec["qty"],
        "unit": rec["unit"],
        "line_total": rec["total"],
        "lead_time_days": None,
        "alternative": False,
        "confidence": rec["conf"],
        "citation": {
            "source_document_id": REPLY_DOC_ID,
            "page": rec["page"],
            "clause": rec["clause"],
            "snippet": SNIPPETS[rec["raw"]],
        },
        "notes": None,
    }


def extract(prompt: str) -> dict:
    token = (re.search(r"token: (\S+)", prompt) or [None, "unknown"])[1]
    doc_id = (re.search(r"source_document_id: (\S+)", prompt) or [None, REPLY_DOC_ID])[1]
    fmt = (re.search(r"source_format: (\S+)", prompt) or [None, "pdf"])[1]
    pos_numbers = re.findall(r"POS (Z?\d[\d.]*?) \|", prompt)
    disclosed = [p.lstrip("Z") for p in pos_numbers]
    # The omit marker lives in the SOURCE TEXT section of the prompt (the
    # supplier's pasted reply) - a genuine reply-driven omission.
    omit = set(re.findall(r"MOCK-OMIT:([\d.]+)", prompt))
    lines = [
        _line(p, RECORDED[p]) for p in dict.fromkeys(disclosed) if p in RECORDED and p not in omit
    ]
    # UnmappedDraft contract (domains/construction/response_ingest/schema.py):
    # raw_line_id + source_text + confidence (citation optional).
    unmapped = [
        {
            "raw_line_id": f"u-{p}",
            "source_text": f"POS {p}",
            "confidence": 0.5,
            "citation": None,
            "notes": "mock: Position ist im Angebot nicht enthalten",
        }
        for p in dict.fromkeys(disclosed)
        if p not in RECORDED and p not in omit
    ]
    # The quote's Bindefrist must be RELATIVE to now: a frozen date expired
    # on 2026-09-30 and every subsequent run-with-replies died in a 500
    # (the SupplierQuote contract rejects valid_until < received_at — the
    # same time-bomb the T05 fixtures had). +30 days, stated dynamically.
    valid_until = (datetime.now(UTC) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "schema_version": "1.0",
        "token": token,
        "source_document_id": doc_id,
        "source_format": fmt,
        "quote": {
            "status": "received",
            "valid_until": valid_until,
            "currency": "EUR",
            "nachlass_percent": None,
            "stated_total": None,
            "conditions": [
                f"Angebot gueltig bis {(datetime.now(UTC) + timedelta(days=30)).strftime('%d.%m.%Y')}"
            ],
            "decline_reason": None,
        },
        "lines": lines,
        "unmapped": unmapped,
    }


class Handler(BaseHTTPRequestHandler):
    def _json(self, status: int, payload: dict | list) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path in ("/healthz", "/v1/healthz"):
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not self.path.endswith("/chat/completions"):
            self._json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        user_prompt = ""
        for msg in body.get("messages", []):
            if msg.get("role") == "user":
                user_prompt = msg.get("content", "")
        content = json.dumps(extract(user_prompt), ensure_ascii=False)
        self._json(
            200,
            {
                "id": "chatcmpl-mock-" + str(time.time_ns()),
                "object": "chat.completion",
                "created": int(time.time()),
                "model": body.get("model", "certus-mock"),
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            },
        )

    def log_message(self, fmt: str, *args: object) -> None:  # keep CI logs quiet
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8000), Handler)
    print("mock LLM listening on :8000")
    server.serve_forever()
