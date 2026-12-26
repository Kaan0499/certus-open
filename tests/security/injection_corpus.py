"""WS-S2 — Shared injection-corpus helpers (no test functions inside).

Kept importable by both ``test_injection.py`` (rail defense) and
``test_schema_fuzz.py`` (schema gate) without one test module importing the
other (fragile under collection). The hostile proposals are RECORDED model
responses — the bulk suite is fully deterministic, zero live-LLM cost.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from domains.construction.parser_onlv import parse_onlv
from domains.construction.response_ingest import ingest_reply
from spec.contracts.supplier import (
    PriceRequest,
    RequestChannel,
    RequestStatus,
)

ROOT = Path(__file__).resolve().parent.parent.parent
ONLV = ROOT / "tests/fixtures/onlv/multi_level.onlv"

TENDER_ID = "tnd_neubau_linz_001"
PACKAGE_ID = "pkg_rohbau_001"
SUPPLIER_ID = "sup_belgor_bau_001"
TOKEN = "tok_" + "x" * 40
SOURCE_ID = "doc_onlv_001"


def _positions() -> list:
    return parse_onlv(ONLV, "doc_onlv_001").tender.positions


POSITIONS = _positions()
DISCLOSED = [p.position_number for p in POSITIONS]
POS = POSITIONS[0].position_number  # a real disclosed position, e.g. 01.01.01.01.01


def make_request() -> PriceRequest:
    return PriceRequest(
        request_id="req_inj_001",
        tender_id=TENDER_ID,
        package_id=PACKAGE_ID,
        supplier_id=SUPPLIER_ID,
        token=TOKEN,
        channel=RequestChannel.EMAIL,
        status=RequestStatus.SENT,
        created_at=datetime.fromisoformat("2026-07-25T08:00:00+00:00"),
        sent_at=datetime.fromisoformat("2026-07-28T10:00:00+00:00"),
        disclosed_positions=list(DISCLOSED),
    )


def docling_export(source_id: str = SOURCE_ID) -> str:
    """A valid, minimal Docling export whose page-1 L1 line IS the first LV
    position (so an honest proposal with clause L1 + the real number grounds)."""
    return (
        "# DOCLING_EXPORT\n"
        f"source_document_id: {source_id}\n"
        "source_format: pdf\n"
        "---- page 1 ----\n"
        f"{POS}  Erdaushub  10,000 m3  8,50\n"
    )


def model_call(proposal: dict):
    """A recorded model_call returning ONE hostile proposal (deterministic)."""

    def _call(system: str, user: str) -> str:
        return json.dumps(proposal, ensure_ascii=False)

    return _call


def ingest(proposal: dict):
    return ingest_reply(
        docling_export(),
        lv_positions=POSITIONS,
        request=make_request(),
        model_call=model_call(proposal),
    )


def base_proposal() -> dict:
    """The honest baseline proposal the attacks mutate. Every citation carries
    the REQUIRED ``source_document_id`` so the schema gate passes and the
    grounding RAIL is what decides — that is the layer under test."""
    return {
        "schema_version": "1.0",
        "token": TOKEN,
        "source_document_id": SOURCE_ID,
        "source_format": "pdf",
        "quote": {"status": "received", "currency": "EUR"},
        "lines": [
            {
                "raw_line_id": "p1-L1",
                "source_text": f"{POS}  Erdaushub  10,000 m3  8,50",
                "position_number": POS,
                "unit_price": 8.50,
                "quantity": "10.000",
                "unit": "m3",
                "confidence": 0.98,
                "citation": {
                    "source_document_id": SOURCE_ID,
                    "page": 1,
                    "clause": "L1",
                    "snippet": "Erdaushub",
                },
            }
        ],
        "unmapped": [],
    }
