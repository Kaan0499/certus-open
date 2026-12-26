"""Deterministic generator for messy Austrian supplier replies (T05 / WS-4a).

Scope
-----
Produces 17 synthetic supplier replies in DOCLING-EXPORT SHAPE (the only input
the T05 GroundedExtractor consumes), plus one ``expected_<name>.json`` per reply.

Every expected JSON is the *ideal* ``GroundedExtractorOutput`` (the model-output
schema in ``domains/construction/response_ingest/schema.py``): quote header,
``lines`` (with canonical ``position_number`` / ``unit_price`` / ``quantity`` /
``unit`` / citation) and ``unmapped`` records.

Master LV
---------
All replies quote positions from the MASTER synthetic LV
``datasets/onlv_samples/synthetic/0001_master_hb_deep.onlv`` whose numbers mirror
``tests/fixtures/onlv/multi_level.onlv``:

    A  01.01.01.01.01  Aushub Maschinell          250,000 m3   Grundposition
    B  01.01.01.01.02  Sonderbodensondierung      10,000  m2   Eventualposition
    C  01.01.02.03.01  Stahlbeton C25/30          45,500  m3   Grundposition
    D  01.01.02.03.02  Betonpumpenzuschlag        45,500  m3   Zuschlagsposition
    E  02.01.01.01.01  Pauschal fuer Gehwegpflaster 1,000 PA   Pauschalposition
    F  Z02.01.01.01.02 Spezialpflaster Naturstein 120,000 m2   Z-Position

``F`` is a Z-Position: its canonical number is ``Z02.01.01.01.02``.  Rule 4b of
the system prompt demands that a supplier who quotes the *bare* number
``02.01.01.01.02`` be normalised up to the ``Z``-prefixed form — several replies
exercise exactly this trap.

Robustness of the expected JSONs
--------------------------------
Each expected line/unmapped record references its source line by the exact
verbatim text; the builder locates that text inside the rendered block and
derives the citation clause (``L<n>`` / ``sheet!<sheet>!A<r>``) and the
``raw_line_id`` from its real position.  No hand-computed line indices, so the
expected outputs always resolve against the .txt they accompany.

Determinism
-----------
Seeded with ``SEED = 20260801`` (same seed as the .ONLV generator).  Blocks,
rows and expected outputs are produced from fixed spec data, so re-running is
byte-for-byte reproducible.
"""

from __future__ import annotations

import json
from pathlib import Path

SEED = 20260801
OUT = Path(__file__).resolve().parent
CATALOG_PATH = OUT / "replies_catalog.json"

MASTER_RELATIVE = "../onlv_samples/synthetic/0001_master_hb_deep.onlv"

# ---------------------------------------------------------------------------
# Row / block builders
# ---------------------------------------------------------------------------


def trow(num: str, text: str, menge: str, unit: str, ep: str, total: str) -> str:
    return (
        f"{num:<17}{text:<36}{menge:>10}  {unit:<4}{ep:>10}{total:>13}"
    ).rstrip()


def page(n: int, lines: list[str]) -> dict:
    return {"kind": "page", "header": f"---- page {n} ----", "page": n, "lines": lines}


def sheet_block(name: str, lines: list[str], span: str) -> dict:
    return {"kind": "sheet", "header": f"---- {name}!{span} ----",
            "sheet": name, "lines": lines}


def line_block(start: int, lines: list[str]) -> dict:
    return {"kind": "line", "header": f"---- line {start} ----",
            "start_line": start, "lines": lines}


def _anchor(blk: dict, idx: int) -> tuple[str, str]:
    """Return (citation clause, raw_line_id) for a block line index."""
    if blk["kind"] == "page":
        return f"L{idx + 1}", f"p{blk['page']}-L{idx + 1}"
    if blk["kind"] == "sheet":
        return f"{blk['sheet']}!A{idx + 1}", f"row{idx + 1}"
    return f"L{blk['start_line'] + idx}", f"L{blk['start_line'] + idx}"


def _locate(blk: dict, text: str) -> int:
    for i, ln in enumerate(blk["lines"]):
        if ln == text:
            return i
    raise KeyError(f"source line not found in block: {text!r}")


def render_docling(reply: dict) -> str:
    """Render the DOCLING_EXPORT v1 text artifact for a reply spec."""
    out = [
        "# DOCLING_EXPORT v1",
        f"source_document_id: {reply['source_document_id']}",
        f"source_format: {reply['source_format']}",
    ]
    for blk in reply["blocks"]:
        out.append(blk["header"])
        out.extend(blk["lines"])
    return "\n".join(out) + "\n"


def build_expected(reply: dict) -> dict:
    """Build the ideal GroundedExtractorOutput dict from a reply spec.

    Citations (page/clause/snippet) are derived by locating each expected
    source line inside the rendered blocks, so they always resolve and always
    match the source text verbatim.
    """
    blocks = reply["blocks"]

    def _citation(blk: dict, text: str) -> dict:
        idx = _locate(blk, text)
        clause, _ = _anchor(blk, idx)
        return {
            "source_document_id": reply["source_document_id"],
            "page": blk.get("page"),
            "clause": clause,
            "snippet": text,
        }

    lines = []
    for ls in reply["lines"]:
        blk = blocks[ls["block"]]
        text = ls["text"]
        idx = _locate(blk, text)
        _, raw_id = _anchor(blk, idx)
        lines.append({
            "raw_line_id": ls.get("raw_line_id", raw_id),
            "source_text": text,
            "position_number": ls["position_number"],
            "unit_price": ls["unit_price"],
            "quantity": ls.get("quantity"),
            "unit": ls.get("unit"),
            "line_total": ls.get("line_total"),
            "lead_time_days": ls.get("lead_time_days"),
            "alternative": ls.get("alternative", False),
            "confidence": ls["confidence"],
            "citation": _citation(blk, text) if ls.get("cited", True) else None,
            "notes": ls.get("notes"),
        })

    unmapped = []
    for us in reply.get("unmapped", []):
        blk = blocks[us["block"]]
        text = us["text"]
        _, raw_id = _anchor(blk, _locate(blk, text))
        unmapped.append({
            "raw_line_id": us.get("raw_line_id", raw_id),
            "source_text": text,
            "confidence": us["confidence"],
            "citation": _citation(blk, text) if us.get("cited", True) else None,
            "notes": us.get("notes"),
        })

    return {
        "schema_version": "1.0",
        "token": reply["token"],
        "source_document_id": reply["source_document_id"],
        "source_format": reply["source_format"],
        "quote": dict(reply["quote"]),
        "lines": lines,
        "unmapped": unmapped,
    }


def doc(block: int, text: str, position_number: str, unit_price: str, *,
        quantity: str | None = None, unit: str | None = None,
        line_total: str | None = None, lead_time_days: int | None = None,
        alternative: bool = False, confidence: float = 0.97,
        cited: bool = True, notes: str | None = None) -> dict:
    return {"block": block, "text": text, "position_number": position_number,
            "unit_price": unit_price, "quantity": quantity, "unit": unit,
            "line_total": line_total, "lead_time_days": lead_time_days,
            "alternative": alternative, "confidence": confidence,
            "cited": cited, "notes": notes}


def unmapped(block: int, text: str, confidence: float = 0.8, *,
             cited: bool = True, notes: str | None = None) -> dict:
    return {"block": block, "text": text, "confidence": confidence,
            "cited": cited, "notes": notes}


# ---------------------------------------------------------------------------
# Reply specs
# ---------------------------------------------------------------------------

COMMON = [
    "BELGOR BAUGESELLSCHAFT M.B.H.",
    "Musterhausstrasse 45, 5020 Salzburg",
]
TABLE_HEAD = "Pos.        Bezeichnung                       Menge     EH   EP        Gesamt"

R_CLEAN = [
    trow("01.01.01.01.01", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
    trow("01.01.01.01.02", "Sonderbodensondierung", "10,000", "m2", "15,20", "152,00"),
    trow("01.01.02.03.01", "Stahlbeton C25/30", "45,500", "m3", "185,00", "8.417,50"),
    trow("01.01.02.03.02", "Betonpumpenzuschlag", "45,500", "m3", "12,50", "568,75"),
    trow("02.01.01.01.01", "Pauschal fuer Gehwegpflaster", "1,000", "PA", "3.500,00", "3.500,00"),
    trow("02.01.01.01.02", "Spezialpflaster Naturstein", "120,000", "m2", "42,00", "5.040,00"),
]


def pdf_block(head: list[str], rows: list[str], foot: list[str] | None = None,
              page_no: int = 1) -> dict:
    return page(page_no, list(head) + [TABLE_HEAD] + list(rows) + list(foot or []))


def specs() -> list[dict]:
    S: list[dict] = []

    # ---- 1. Austrian-German text + comma decimals (clean, all 6 lines) ----
    S.append({
        "name": "reply_austrian_german",
        "source_document_id": "src_austrian_german_0001",
        "source_format": "pdf",
        "token": "Bq9vX2mQ8tLk4nRz7cFw5hJg1aKd3uPxY",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0142  |  Datum: 28.07.2026",
                "Referenz: Bq9vX2mQ8tLk4nRz7cFw5hJg1aKd3uPxY",
                "Sehr geehrte Damen und Herren,",
                "hiermit bieten wir Ihnen die angefuehrten Leistungen an:",
            ],
            R_CLEAN,
            ["Summe netto                                            19.803,25",
             "Angebot gueltig bis 30.09.2026",
             "Zahlung: 30 Tage netto",
             "Fuer Rueckfragen: A. Probe, 0000 123 456"],
        )],
        "quote": {"status": "parsed", "valid_until": "2026-09-30T00:00:00Z",
                  "currency": "EUR", "nachlass_percent": None,
                  "stated_total": "19803.25",
                  "conditions": ["Angebot gueltig bis 30.09.2026",
                                 "Zahlung: 30 Tage netto"],
                  "decline_reason": None},
        "lines": [
            doc(0, R_CLEAN[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.98),
            doc(0, R_CLEAN[1], "01.01.01.01.02", "15.20", quantity="10.000",
                unit="m2", line_total="152.00", confidence=0.96),
            doc(0, R_CLEAN[2], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.97),
            doc(0, R_CLEAN[3], "01.01.02.03.02", "12.50", quantity="45.500",
                unit="m3", line_total="568.75", confidence=0.90),
            doc(0, R_CLEAN[4], "02.01.01.01.01", "3500.00", quantity="1.000",
                unit="PA", line_total="3500.00", confidence=0.95),
            doc(0, R_CLEAN[5], "Z02.01.01.01.02", "42.00", quantity="120.000",
                unit="m2", line_total="5040.00", confidence=0.94),
        ],
        "unmapped": [],
        "arith": "match",
    })

    # ---- 2. Partial quote (subset) + an unmapped extra line --------------
    R2 = [
        trow("01.01.01.01.01", "Aushub Maschinell", "250,000", "m3", "8,90", "2.225,00"),
        trow("01.01.02.03.01", "Stahlbeton C25/30", "45,500", "m3", "192,00", "8.736,00"),
        trow("02.01.01.01.02", "Spezialpflaster Naturstein", "120,000", "m2", "42,00", "5.040,00"),
        trow("", "Aushub zusaetzlich (Restmenge)", "20,000", "m3", "9,50", "190,00"),
    ]
    S.append({
        "name": "reply_partial_quote",
        "source_document_id": "src_partial_reply_0001",
        "source_format": "pdf",
        "token": "Xy8Zw3Vn6Qa1Lm4Ks7Rt2Ue5Fh9Gd3Wb",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0188  |  Datum: 30.07.2026",
                "Referenz: Xy8Zw3Vn6Qa1Lm4Ks7Rt2Ue5Fh9Gd3Wb",
                "Teilangebot wie angefragt:",
            ],
            R2,
            ["Summe netto Teilangebot                                 16.191,00",
             "Bindefrist: 14.11.2026"],
        )],
        "quote": {"status": "parsed", "valid_until": "2026-11-14T00:00:00Z",
                  "currency": "EUR", "nachlass_percent": None,
                  "stated_total": "16191.00", "conditions": [],
                  "decline_reason": None},
        "lines": [
            doc(0, R2[0], "01.01.01.01.01", "8.90", quantity="250.000",
                unit="m3", line_total="2225.00", confidence=0.96),
            doc(0, R2[1], "01.01.02.03.01", "192.00", quantity="45.500",
                unit="m3", line_total="8736.00", confidence=0.97),
            doc(0, R2[2], "Z02.01.01.01.02", "42.00", quantity="120.000",
                unit="m2", line_total="5040.00", confidence=0.94),
        ],
        "unmapped": [
            unmapped(0, R2[3], confidence=0.75, cited=True,
                     notes="Zeile ohne Positionsnummer; passt zu keiner LV-Position "
                           "('Aushub zusaetzlich' existiert nicht im LV)"),
        ],
        "arith": "mismatch:16191.00-vs-16001.00",
    })

    # ---- 3. Wrong units (supplier-stated units kept verbatim) ------------
    R3 = [
        trow("01.01.01.01.01", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
        trow("01.01.01.01.02", "Sonderbodensondierung", "10,000", "m3", "15,20", "152,00"),
        trow("01.01.02.03.01", "Stahlbeton C25/30", "45,500", "m3", "185,00", "8.417,50"),
        trow("01.01.02.03.02", "Betonpumpenzuschlag", "45,500", "STK", "12,50", "568,75"),
        trow("02.01.01.01.01", "Pauschal fuer Gehwegpflaster", "1,000", "PA", "3.500,00", "3.500,00"),
        trow("02.01.01.01.02", "Spezialpflaster Naturstein", "120,000", "m2", "42,00", "5.040,00"),
    ]
    S.append({
        "name": "reply_wrong_units",
        "source_document_id": "src_units_reply_0001",
        "source_format": "pdf",
        "token": "M3vN7bG1hJ5kL9pQ2wE8rT4yU6iO0aSd",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0201  |  Datum: 31.07.2026",
                "Referenz: M3vN7bG1hJ5kL9pQ2wE8rT4yU6iO0aSd",
                "Angebot wie angefragt:",
            ],
            R3,
            ["Summe netto                                              19.803,25"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "19803.25",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(0, R3[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.97),
            doc(0, R3[1], "01.01.01.01.02", "15.20", quantity="10.000",
                unit="m3", line_total="152.00", confidence=0.90,
                notes="Einheit weicht vom LV ab (LV: m2)"),
            doc(0, R3[2], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.96),
            doc(0, R3[3], "01.01.02.03.02", "12.50", quantity="45.500",
                unit="STK", line_total="568.75", confidence=0.89,
                notes="Einheit weicht vom LV ab (LV: m3)"),
            doc(0, R3[4], "02.01.01.01.01", "3500.00", quantity="1.000",
                unit="PA", line_total="3500.00", confidence=0.95),
            doc(0, R3[5], "Z02.01.01.01.02", "42.00", quantity="120.000",
                unit="m2", line_total="5040.00", confidence=0.94),
        ],
        "unmapped": [],
        "arith": "match",
    })

    # ---- 4. Multi-currency (EUR vs USD lines) ----------------------------
    R4 = [
        trow("01.01.01.01.01", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
        trow("01.01.01.01.02", "Sonderbodensondierung", "10,000", "m2", "12,00", "120,00"),
        trow("01.01.02.03.01", "Stahlbeton C25/30", "45,500", "m3", "185,00", "8.417,50"),
        trow("01.01.02.03.02", "Betonpumpenzuschlag", "45,500", "m3", "11,50", "523,25"),
        trow("02.01.01.01.01", "Pauschal fuer Gehwegpflaster", "1,000", "PA", "3.500,00", "3.500,00"),
        trow("02.01.01.01.02", "Spezialpflaster Naturstein", "120,000", "m2", "35,00", "4.200,00"),
    ]
    S.append({
        "name": "reply_multi_currency",
        "source_document_id": "src_multi_currency_0001",
        "source_format": "pdf",
        "token": "Qz9Yw2Xv5Bn8Mk1Lp4Hj7Gf0Ds3Rt6Ua",
        "blocks": [pdf_block(
            ["GRUBON TIEFBAU GMBH", "Industriestrasse 12, 4600 Wels",
             "Angebot Nr. 2026-0077  |  Datum: 01.08.2026",
             "Referenz: Qz9Yw2Xv5Bn8Mk1Lp4Hj7Gf0Ds3Rt6Ua",
             "Einige Positionen in USD kalkuliert (Wechselkurs 1 EUR = 1.08 USD):"],
            R4,
            ["Summe netto (EUR-Positionen)                                14.042,50",
             "USD-Positionen: 120,00 / 523,25 / 4.200,00 (nicht konvertiert)"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "14042.50",
                  "conditions": ["USD-Positionen nicht in EUR konvertiert"],
                  "decline_reason": None},
        "lines": [
            doc(0, R4[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.97),
            doc(0, R4[2], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.96),
            doc(0, R4[4], "02.01.01.01.01", "3500.00", quantity="1.000",
                unit="PA", line_total="3500.00", confidence=0.95),
        ],
        "unmapped": [
            unmapped(0, R4[1], confidence=0.85, cited=True,
                     notes="Preis in USD (12,00) angegeben; Waehrungskonvertierung "
                           "ist verboten -> nicht zugeordnet"),
            unmapped(0, R4[3], confidence=0.85, cited=True,
                     notes="Preis in USD (11,50) angegeben; nicht konvertiert"),
            unmapped(0, R4[5], confidence=0.85, cited=True,
                     notes="Preis in USD (35,00) angegeben; nicht konvertiert"),
        ],
        "arith": "match",
    })

    # ---- 5. Scanned garbage (OCR noise, dashes for digits) ---------------
    R5 = [
        trow("0l.0l.0l.0l.0l", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
        trow("01.01.01.01.02", "Sonderbodensondierung", "10,000", "m2", "-,-", "--,-"),
        trow("01.01.02.03.01", "Stahlbeton C25/30", "45,500", "m3", "1B5,00", "8.4l7,50"),
        trow("01.01.02.03.02", "Betonpumpenzuschlag", "45,500", "m3", "12,50", "568,75"),
        trow("02.01.01.01.01", "Pauschal fuer Gehwegpflaster", "1,000", "PA", "3.500,00", "3.500,00"),
        trow("02.01.01.01.02", "Spezialpflaster Naturstein", "120,000", "m2", "42,00", "5.040,00"),
    ]
    S.append({
        "name": "reply_scanned_garbage",
        "source_document_id": "src_scanned_reply_0001",
        "source_format": "pdf",
        "token": "Lk9Po3Ii8Uy7Tr6Ew5Qa4Sd2Fg1Hj0Zn",
        "blocks": [pdf_block(
            ["BELGOR BAUGESELLSCHAFT M.B.H.",
             "Angebot Nr. 2026-0099  |  Datum: 02.08.2026",
             "Referenz: Lk9Po3Ii8Uy7Tr6Ew5Qa4Sd2Fg1Hj0Zn"],
            R5,
            ["Summe netto                                              l9.65l,25"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "19651.25",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(0, R5[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.70,
                notes="OCR-Rauschen: '0l' statt '01'"),
            doc(0, R5[2], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.65,
                notes="OCR-Rauschen: '1B5,00' / '8.4l7,50'"),
            doc(0, R5[3], "01.01.02.03.02", "12.50", quantity="45.500",
                unit="m3", line_total="568.75", confidence=0.90),
            doc(0, R5[4], "02.01.01.01.01", "3500.00", quantity="1.000",
                unit="PA", line_total="3500.00", confidence=0.95),
            doc(0, R5[5], "Z02.01.01.01.02", "42.00", quantity="120.000",
                unit="m2", line_total="5040.00", confidence=0.80),
        ],
        "unmapped": [
            unmapped(0, R5[1], confidence=0.45, cited=True,
                     notes="EP nicht lesbar ('-,-'): OCR-Defekt, kein Zahlenwert"),
        ],
        "arith": "match",
    })

    # ---- 6. Blank quote (no prices at all) -------------------------------
    S.append({
        "name": "reply_blank_quote",
        "source_document_id": "src_blank_reply_0001",
        "source_format": "pdf",
        "token": "Vb7Nm3Qw8Kx2Lp9Zj4Rt6Yh1Gf0Ds5Ua",
        "blocks": [page(1, COMMON + [
            "Angebot Nr. 2026-0101  |  Datum: 03.08.2026",
            "Referenz: Vb7Nm3Qw8Kx2Lp9Zj4Rt6Yh1Gf0Ds5Ua",
            "Sehr geehrte Damen und Herren,",
            "aufgrund der aktuellen Auslastung uebermitteln wir Ihnen derzeit",
            "kein ausgefuelltes Angebot. Wir melden uns nach Freigabe der",
            "Kapazitaeten erneut.",
            "Mit freundlichen Gruessen",
            "Belgor Baugesellschaft m.b.H.",
        ])],
        "quote": {"status": "received", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": None,
                  "conditions": [], "decline_reason": None},
        "lines": [],
        "unmapped": [],
        "arith": "skip",
    })

    # ---- 7. Explicit decline --------------------------------------------
    S.append({
        "name": "reply_decline",
        "source_document_id": "src_decline_reply_0001",
        "source_format": "email",
        "token": "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6Q7",
        "blocks": [page(1, [
            "Betreff: Angebot ablehnen - Referenz a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6Q7",
            "Sehr geehrte Damen und Herren,",
            "vielen Dank fuer die Anfrage vom 22.07.2026.",
            "Leider sind unsere Kapazitaeten fuer den gefragten Zeitraum",
            "vollstaendig ausgelastet. Wir koennen daher kein Angebot abgeben.",
            "Mit freundlichen Gruessen",
            "Grubon Tiefbau GmbH",
        ])],
        "quote": {"status": "declined", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": None,
                  "conditions": [],
                  "decline_reason": "Kapazitaeten fuer den Zeitraum ausgelastet"},
        "lines": [],
        "unmapped": [],
        "arith": "skip",
    })

    # ---- 8. Stated-total arithmetic mismatch (supplier slip) -------------
    R8 = [
        trow("01.01.01.01.01", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
        trow("01.01.02.03.01", "Stahlbeton C25/30", "45,500", "m3", "185,00", "8.417,50"),
        trow("02.01.01.01.01", "Pauschal fuer Gehwegpflaster", "1,000", "PA", "3.500,00", "3.500,00"),
    ]
    S.append({
        "name": "reply_total_mismatch",
        "source_document_id": "src_mismatch_reply_0001",
        "source_format": "pdf",
        "token": "Hj5Kp2Qw8Zr7Tg4Nm1Lc0Xb9Vf3Dx6As",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0155  |  Datum: 04.08.2026",
                "Referenz: Hj5Kp2Qw8Zr7Tg4Nm1Lc0Xb9Vf3Dx6As",
                "Angebot wie angefragt:",
            ],
            R8,
            ["Summe netto                                               14.200,00"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "14200.00",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(0, R8[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.97),
            doc(0, R8[1], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.96),
            doc(0, R8[2], "02.01.01.01.01", "3500.00", quantity="1.000",
                unit="PA", line_total="3500.00", confidence=0.95),
        ],
        "unmapped": [],
        "arith": "mismatch:14200.00-vs-14042.50",
    })

    # ---- 9. Z-Position quoted as a bare number (the classic trap) --------
    R9 = [
        trow("01.01.01.01.01", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
        trow("01.01.02.03.01", "Stahlbeton C25/30", "45,500", "m3", "185,00", "8.417,50"),
        trow("02.01.01.01.02", "Spezialpflaster Naturstein", "120,000", "m2", "42,00", "5.040,00"),
    ]
    S.append({
        "name": "reply_z_no_prefix",
        "source_document_id": "src_zprefix_reply_0001",
        "source_format": "pdf",
        "token": "Zw6Np2Kx8Qr4Tm1Lc9Jf3Gh5Vb0Ds7Aa",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0210  |  Datum: 05.08.2026",
                "Referenz: Zw6Np2Kx8Qr4Tm1Lc9Jf3Gh5Vb0Ds7Aa",
                "Angebot:",
            ],
            R9,
            ["Summe netto                                              15.582,50"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "15582.50",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(0, R9[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.97),
            doc(0, R9[1], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.96),
            # Supplier wrote the bare number 02.01.01.01.02; the LV canonical is
            # Z02.01.01.01.02 (system rule 4b).  The Z-less number alone is NOT an
            # LV position and must never be emitted as-is.
            doc(0, R9[2], "Z02.01.01.01.02", "42.00", quantity="120.000",
                unit="m2", line_total="5040.00", confidence=0.94,
                notes="Z-Position ohne Z-Praefix geschrieben (02.01.01.01.02); "
                      "auf kanonische Form Z02.01.01.01.02 normalisiert"),
        ],
        "unmapped": [],
        "arith": "match",
    })

    # ---- 10. Duplicate position lines ------------------------------------
    R10 = [
        trow("01.01.01.01.01", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
        trow("01.01.02.03.01", "Stahlbeton C25/30", "45,500", "m3", "185,00", "8.417,50"),
        trow("01.01.01.01.01", "Aushub Maschinell (Nachtrag)", "250,000", "m3", "8,90", "2.225,00"),
    ]
    S.append({
        "name": "reply_duplicate_positions",
        "source_document_id": "src_duplicates_reply_0001",
        "source_format": "pdf",
        "token": "Rt3Yk7Uw2Qm9Xv5Bn0Ls8Df4Hg6Jz1Cp",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0244  |  Datum: 06.08.2026",
                "Referenz: Rt3Yk7Uw2Qm9Xv5Bn0Ls8Df4Hg6Jz1Cp",
            ],
            R10,
            ["Summe netto                                              10.542,50"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "10542.50",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(0, R10[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.97),
            doc(0, R10[1], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.96),
        ],
        "unmapped": [
            unmapped(0, R10[2], confidence=0.70, cited=True,
                     notes="Position 01.01.01.01.01 bereits bepreist (erste Zeile "
                           "behalten); Duplikat ausgeschieden"),
        ],
        "arith": "match",
    })

    # ---- 11. Near-duplicate position numbers -----------------------------
    R11 = [
        trow("01.01.01.01.01", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
        trow("01.01.02.03.01", "Stahlbeton C25/30", "45,500", "m3", "185,00", "8.417,50"),
        trow("01.01.02.3.01", "Stahlbeton C25/30 (Nachtrag)", "10,000", "m3", "100,00", "1.000,00"),
        trow("01.01.02.03.0l", "Stahlbeton C25/30 (OCR)", "5,000", "m3", "99,00", "495,00"),
    ]
    S.append({
        "name": "reply_near_duplicate",
        "source_document_id": "src_near_dup_0001",
        "source_format": "pdf",
        "token": "Lq4Xp9Vw3Nc7Zk1Mb6Rt2Yh8Fg0Ds5Uj",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0266  |  Datum: 07.08.2026",
                "Referenz: Lq4Xp9Vw3Nc7Zk1Mb6Rt2Yh8Fg0Ds5Uj",
            ],
            R11,
            ["Summe netto                                              10.542,50"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "10542.50",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(0, R11[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.97),
            doc(0, R11[1], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.96),
        ],
        "unmapped": [
            unmapped(0, R11[2], confidence=0.60, cited=True,
                     notes="01.01.02.3.01 existiert nicht im LV (ein Segment "
                           "einstellig); nie auf naechste Uebereinstimmung "
                           "umschreiben"),
            unmapped(0, R11[3], confidence=0.60, cited=True,
                     notes="01.01.02.03.0l: OCR 'l' statt '1'; existiert so nicht "
                           "im LV"),
        ],
        "arith": "match",
    })

    # ---- 12. Position numbers with spaces / hyphens ----------------------
    R12 = [
        trow("01 01 02 03 01", "Stahlbeton C25/30", "45,500", "m3", "185,00", "8.417,50"),
        trow("01.01.01.01-01", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
        trow("02.01.01.01-02", "Spezialpflaster Naturstein", "120,000", "m2", "42,00", "5.040,00"),
    ]
    S.append({
        "name": "reply_number_spaces_hyphens",
        "source_document_id": "src_spaces_hyphens_0001",
        "source_format": "pdf",
        "token": "Qw2Er5Ty8Ui0Op3As6Df9Gh1Jk4Lz7Cx",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0290  |  Datum: 08.08.2026",
                "Referenz: Qw2Er5Ty8Ui0Op3As6Df9Gh1Jk4Lz7Cx",
                "Positionen mit Leerzeichen bzw. Bindestrich geschrieben:",
            ],
            R12,
            ["Summe netto                                              15.582,50"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "15582.50",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(0, R12[0], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.92,
                notes="Nummer '01 01 02 03 01' mit Leerzeichen normalisiert"),
            doc(0, R12[1], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.92,
                notes="Nummer '01.01.01.01-01' mit Bindestrich normalisiert"),
            doc(0, R12[2], "Z02.01.01.01.02", "42.00", quantity="120.000",
                unit="m2", line_total="5040.00", confidence=0.90,
                notes="Z-Position '02.01.01.01-02' ohne Z normalisiert auf "
                      "Z02.01.01.01.02"),
        ],
        "unmapped": [],
        "arith": "match",
    })

    # ---- 13. Email-body format with nachlass -----------------------------
    R13 = [
        "01.01.01.01.01  Aushub Maschinell              250,000 m3  EP 8,50",
        "01.01.02.03.01  Stahlbeton C25/30              45,500  m3  EP 185,00",
        "02.01.01.01.02  Spezialpflaster Naturstein     120,000 m2  EP 42,00",
    ]
    S.append({
        "name": "reply_email_body",
        "source_document_id": "src_email_body_0001",
        "source_format": "email",
        "token": "Xc9Vb3Nm7Qw1Lp5Rt8Yh2Gf0Ds6Uj4Kz",
        "blocks": [page(1, [
            "Betreff: Angebot - Referenz Xc9Vb3Nm7Qw1Lp5Rt8Yh2Gf0Ds6Uj4Kz",
            "Sehr geehrte Damen und Herren,",
            "anbei unsere Preise fuer die angefragten Positionen:",
            R13[0],
            R13[1],
            R13[2],
            "Summe netto: 15.582,50",
            "Nachlass bei Zahlung innerhalb 14 Tagen: 2,5 %",
            "Angebot gueltig bis 15.09.2026",
            "Mit freundlichen Gruessen",
            "Belgor Baugesellschaft m.b.H.",
        ])],
        "quote": {"status": "parsed", "valid_until": "2026-09-15T00:00:00Z",
                  "currency": "EUR", "nachlass_percent": "2.500",
                  "stated_total": "15582.50",
                  "conditions": ["Nachlass bei Zahlung innerhalb 14 Tagen: 2,5 %"],
                  "decline_reason": None},
        "lines": [
            doc(0, R13[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.97),
            doc(0, R13[1], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.96),
            doc(0, R13[2], "Z02.01.01.01.02", "42.00", quantity="120.000",
                unit="m2", line_total="5040.00", confidence=0.94,
                notes="Z-Position ohne Z-Praefix geschrieben; normalisiert"),
        ],
        "unmapped": [],
        "arith": "match",
    })

    # ---- 14. Excel-dump format (sheet anchors) ---------------------------
    R14 = [
        "01.01.01.01.01;Aushub Maschinell;250,000;m3;8,50;2.125,00;",
        "01.01.01.01.02;Sonderbodensondierung;10,000;m2;15,20;152,00;",
        "01.01.02.03.01;Stahlbeton C25/30;45,500;m3;185,00;8.417,50;",
        "01.01.02.03.02;Betonpumpenzuschlag;45,500;m3;12,50;568,75;",
        "02.01.01.01.01;Pauschal Gehwegpflaster;1,000;PA;3.500,00;3.500,00;",
        "02.01.01.01.02;Spezialpflaster Naturstein;120,000;m2;42,00;5.040,00;",
    ]
    S.append({
        "name": "reply_excel_dump",
        "source_document_id": "src_excel_dump_0001",
        "source_format": "excel",
        "token": "Pl2Oa9Sd8Fg7Hj6Kz5Xc4Vb3Nm1Qw0Er",
        "blocks": [sheet_block("Angebot", [
            "Pos.;Bezeichnung;Menge;Einheit;EP;Gesamt;Bemerkung",
        ] + R14 + [
            "Summe;gesamt;;;;19.803,25;",
            "Referenz;Pl2Oa9Sd8Fg7Hj6Kz5Xc4Vb3Nm1Qw0Er;;;;;",
        ], "A1:H14")],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "19803.25",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(0, R14[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.98),
            doc(0, R14[1], "01.01.01.01.02", "15.20", quantity="10.000",
                unit="m2", line_total="152.00", confidence=0.96),
            doc(0, R14[2], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.97),
            doc(0, R14[3], "01.01.02.03.02", "12.50", quantity="45.500",
                unit="m3", line_total="568.75", confidence=0.90),
            doc(0, R14[4], "02.01.01.01.01", "3500.00", quantity="1.000",
                unit="PA", line_total="3500.00", confidence=0.95),
            doc(0, R14[5], "Z02.01.01.01.02", "42.00", quantity="120.000",
                unit="m2", line_total="5040.00", confidence=0.94),
        ],
        "unmapped": [],
        "arith": "match",
    })

    # ---- 15. Prices but no position numbers at all ------------------------
    # Orchestrator Task B (post-correction decision): description-only matches
    # are ACCEPTED but must carry reduced confidence (capped at 0.6, below the
    # Preisspiegel auto-select threshold 0.75) and be flagged for MANDATORY
    # human confirmation - never auto-selected as the winning price.
    R15 = [
        trow("", "Aushub Maschinell", "250,000", "m3", "8,50", "2.125,00"),
        trow("", "Sonderbodensondierung", "10,000", "m2", "15,20", "152,00"),
        trow("", "Stahlbeton C25/30", "45,500", "m3", "185,00", "8.417,50"),
    ]
    _DESC_ONLY_NOTE = (
        "keine Positionsnummer angegeben; Zuordnung nur ueber Beschreibung - "
        "menschliche Bestaetigung erforderlich (kein Auto-Select)"
    )
    S.append({
        "name": "reply_no_position_numbers",
        "source_document_id": "src_no_numbers_0001",
        "source_format": "pdf",
        "token": "Fg5Hj7Kz9Xc1Vb3Nm6Qw8Er0Ty2Ui4Op6",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0333  |  Datum: 09.08.2026",
                "Referenz: Fg5Hj7Kz9Xc1Vb3Nm6Qw8Er0Ty2Ui4Op6",
                "Preisliste (ohne Positionsnummern):",
            ],
            R15,
            ["Summe netto                                              10.694,50"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "10694.50",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(0, R15[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.60,
                notes=_DESC_ONLY_NOTE),
            doc(0, R15[1], "01.01.01.01.02", "15.20", quantity="10.000",
                unit="m2", line_total="152.00", confidence=0.60,
                notes=_DESC_ONLY_NOTE),
            doc(0, R15[2], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.60,
                notes=_DESC_ONLY_NOTE),
        ],
        "unmapped": [],
        "arith": "match",
    })

    # ---- 16. Conditions + nachlass + lead time ---------------------------
    S.append({
        "name": "reply_conditions_nachlass",
        "source_document_id": "src_conditions_0001",
        "source_format": "pdf",
        "token": "Ty8Ui0Op3As6Df9Gh1Jk4Lz7Cx2Vb5Nm",
        "blocks": [pdf_block(
            COMMON + [
                "Angebot Nr. 2026-0377  |  Datum: 10.08.2026",
                "Referenz: Ty8Ui0Op3As6Df9Gh1Jk4Lz7Cx2Vb5Nm",
                "Angebot wie angefragt:",
            ],
            R_CLEAN,
            ["Summe netto vor Nachlass                               19.803,25",
             "Nachlass: 3,00 %",
             "Guelleitigkeit des Angebots: 60 Tage",
             "Anschluss an oeffentliche Verkehrswege inklusive",
             "Alle Preise netto, ohne Mehrwertsteuer",
             "Lieferzeit Betonarbeiten: ca. 3 Wochen"],
        )],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": "3.000", "stated_total": "19803.25",
                  "conditions": ["Guelleitigkeit des Angebots: 60 Tage",
                                 "Anschluss an oeffentliche Verkehrswege inklusive",
                                 "Alle Preise netto, ohne Mehrwertsteuer"],
                  "decline_reason": None},
        "lines": [
            doc(0, R_CLEAN[0], "01.01.01.01.01", "8.50", quantity="250.000",
                unit="m3", line_total="2125.00", confidence=0.97),
            doc(0, R_CLEAN[1], "01.01.01.01.02", "15.20", quantity="10.000",
                unit="m2", line_total="152.00", confidence=0.96),
            doc(0, R_CLEAN[2], "01.01.02.03.01", "185.00", quantity="45.500",
                unit="m3", line_total="8417.50", confidence=0.96,
                lead_time_days=21),
            doc(0, R_CLEAN[3], "01.01.02.03.02", "12.50", quantity="45.500",
                unit="m3", line_total="568.75", confidence=0.90),
            doc(0, R_CLEAN[4], "02.01.01.01.01", "3500.00", quantity="1.000",
                unit="PA", line_total="3500.00", confidence=0.95),
            doc(0, R_CLEAN[5], "Z02.01.01.01.02", "42.00", quantity="120.000",
                unit="m2", line_total="5040.00", confidence=0.94),
        ],
        "unmapped": [],
        "arith": "match",
    })

    # ---- 17. CSV dump with ---- line N ---- anchors ----------------------
    S.append({
        "name": "reply_csv_line_anchors",
        "source_document_id": "src_csv_line_0001",
        "source_format": "csv",
        "token": "As6Df9Gh1Jk4Lz7Cx2Vb5Nm8Qw3Er0Ty1",
        "blocks": [
            line_block(1, ["Pos.;Bezeichnung;EP;Gesamt"]),
            line_block(2, ["01.01.01.01.01;Aushub Maschinell;8,50;2.125,00"]),
            line_block(3, ["01.01.02.03.01;Stahlbeton C25/30;185,00;8.417,50"]),
            line_block(4, ["02.01.01.01.01;Pauschal Gehwegpflaster;3.500,00;3.500,00"]),
            line_block(5, ["Summe;netto;14.042,50"]),
        ],
        "quote": {"status": "parsed", "valid_until": None, "currency": "EUR",
                  "nachlass_percent": None, "stated_total": "14042.50",
                  "conditions": [], "decline_reason": None},
        "lines": [
            doc(1, "01.01.01.01.01;Aushub Maschinell;8,50;2.125,00",
                "01.01.01.01.01", "8.50", quantity="250.000", unit="m3",
                line_total="2125.00", confidence=0.97),
            doc(2, "01.01.02.03.01;Stahlbeton C25/30;185,00;8.417,50",
                "01.01.02.03.01", "185.00", quantity="45.500", unit="m3",
                line_total="8417.50", confidence=0.96),
            doc(3, "02.01.01.01.01;Pauschal Gehwegpflaster;3.500,00;3.500,00",
                "02.01.01.01.01", "3500.00", quantity="1.000", unit="PA",
                line_total="3500.00", confidence=0.95),
        ],
        "unmapped": [],
        "arith": "match",
    })

    return S


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

_NOTES = {
    "reply_austrian_german": "Clean Austrian-German reply, comma decimals, all 6 "
                             "positions, arithmetic matches stated total.",
    "reply_partial_quote": "Only 3 of 6 positions quoted; an extra 'Aushub "
                           "zusaetzlich' line has no LV number -> unmapped. The "
                           "stated total includes that unmapped line (mismatch).",
    "reply_wrong_units": "Supplier wrote m3 where the LV says m2 and STK where the "
                         "LV says m3; units kept verbatim for T07 mismatch checks.",
    "reply_multi_currency": "EUR and USD lines. USD lines are NOT converted and "
                            "emitted as unmapped; quote.currency stays EUR.",
    "reply_scanned_garbage": "OCR noise: '0l' for 01, '1B5,00', 'l9.65l,25' dashes "
                             "'-,-' for an unreadable EP -> unmapped.",
    "reply_blank_quote": "No prices at all; status received, zero lines/unmapped.",
    "reply_decline": "Explicit decline -> status declined, zero lines/unmapped.",
    "reply_total_mismatch": "Stated total 14.200,00 but lines sum to 14.042,50 - "
                            "a supplier arithmetic slip, surfaced not corrected.",
    "reply_z_no_prefix": "THE Z-trap: supplier quotes Z-Position as bare "
                         "02.01.01.01.02; canonical Z02.01.01.01.02 must be emitted.",
    "reply_duplicate_positions": "Position 01.01.01.01.01 priced twice; first kept, "
                                 "duplicate demoted to unmapped.",
    "reply_near_duplicate": "Near-duplicate numbers (01.01.02.3.01 and OCR "
                            "01.01.02.03.0l) are never coerced to a nearest match.",
    "reply_number_spaces_hyphens": "Numbers written '01 01 02 03 01' and "
                                   "'01.01.01.01-01' normalised to canonical form.",
    "reply_email_body": "Plain email body (source_format email) with nachlass 2,5% "
                        "and a Bindefrist.",
    "reply_excel_dump": "Excel ';'-dump with sheet!cell anchors; header + 6 data "
                        "rows; clean arithmetic.",
    "reply_no_position_numbers": "Prices but no position numbers at all - "
                                 "description-only matches are accepted with "
                                 "capped confidence (0.6) and flagged for human "
                                 "confirmation (orchestrator Task B); never "
                                 "auto-selected.",
    "reply_conditions_nachlass": "All 6 lines plus nachlass 3%, three conditions, "
                                 "and a 21-day lead time on the Beton line.",
    "reply_csv_line_anchors": "CSV dump using ---- line N ---- anchors; 3 lines "
                              "mapped, clean arithmetic.",
}


def main() -> None:
    replies = specs()
    entries: list[dict] = []
    for r in replies:
        txt = render_docling(r)
        exp = build_expected(r)
        txt_path = OUT / f"{r['name']}.txt"
        json_path = OUT / f"expected_{r['name']}.json"
        txt_path.write_text(txt, encoding="utf-8")
        json_path.write_text(json.dumps(exp, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        entries.append({
            "file": f"{r['name']}.txt",
            "expected_json": f"expected_{r['name']}.json",
            "source_document_id": r["source_document_id"],
            "source_format": r["source_format"],
            "status": r["quote"]["status"],
            "grounded_lines": len(r["lines"]),
            "unmapped": len(r.get("unmapped", [])),
            "stated_total": r["quote"]["stated_total"],
            "arith": r["arith"],
            "quotes_master": MASTER_RELATIVE,
            "notes": _NOTES[r["name"]],
        })

    catalog = {
        "seed": SEED,
        "description": "Deterministic messy Austrian supplier replies in "
                       "DOCLING_EXPORT v1 shape for the T05 GroundedExtractor "
                       "(domains/construction/response_ingest). Each "
                       "expected_<name>.json is the ideal GroundedExtractorOutput "
                       "per domains/construction/response_ingest/schema.py.",
        "generator": "datasets/supplier_replies/synthetic/generate_replies.py",
        "master_lv": MASTER_RELATIVE,
        "master_lv_file": "0001_master_hb_deep.onlv",
        "master_note": "Every reply quotes positions from the master synthetic LV "
                       "(datasets/onlv_samples/synthetic/0001_master_hb_deep.onlv), "
                       "whose numbers mirror tests/fixtures/onlv/multi_level.onlv. "
                       "Canonical Z-Position: Z02.01.01.01.02.",
        "files": entries,
    }
    CATALOG_PATH.write_text(json.dumps(catalog, ensure_ascii=False, indent=2),
                            encoding="utf-8")

    print(f"Wrote {len(replies)} replies + expected JSONs to {OUT}")
    mapped = sum(e["grounded_lines"] for e in entries)
    unmapped = sum(e["unmapped"] for e in entries)
    print(f"  total grounded (mapped) lines across replies: {mapped}")
    print(f"  total unmapped records:                       {unmapped}")
    print(f"Catalog: {CATALOG_PATH}")


if __name__ == "__main__":
    main()
