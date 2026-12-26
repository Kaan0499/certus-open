"""T05: prompt assembly for the GroundedExtractor.

Renders the fixed system prompt and the per-reply user prompt exactly as
specified in DESIGN.md §3. The model_call is injected downstream; this module
only produces the two strings.

FIX-4 (t05_live_run_report.md): the shipped prompt now embeds the literal
output JSON Schema and the ``L<n>`` line-counting convention. A raw live call
without these produced markdown-fenced, differently-shaped JSON (schema
validation failure) and free-text citations ("page 1, column EP") that never
resolved. Both must live HERE, not in an external harness, so every model call
is schema-valid and anchor-resolvable by construction.
"""

from __future__ import annotations

import json

from spec.contracts.supplier import PriceRequest
from spec.contracts.tender import Position

from .schema import GroundedExtractorOutput

#: The literal output JSON Schema, embedded verbatim into the system prompt so
#: a live model conforms on the first try (FIX-4; previously only appended by
#: the external run_t05_live.py harness).
_OUTPUT_SCHEMA_JSON = json.dumps(GroundedExtractorOutput.model_json_schema(), indent=2)


#: Plain-English explanation of the anchor-clause convention that
#: DoclingSource.resolve() enforces (extractor.py). Previously only present in
#: the external harness; a live model cannot know the internal L<n> counting
#: rule from prose alone, which caused 8/17 replies to demote correct values to
#: UNGROUNDED (t05_live_run_report.md).
_CITATION_HOWTO = """
CITATION CLAUSE FORMAT (read carefully - required for your citation to resolve):
- For a `---- page N ----` block: `citation.page` = N, and `citation.clause`
  MUST be `"L<n>"` where n is the 1-based count of that line among ALL
  non-blank lines following the page marker, counting every line in order
  (letterhead, addresses, headers, prose - everything), not just the priced
  rows. Example: if the page marker is followed by 7 lines of
  letterhead/header text and the priced line is the 8th non-blank line,
  clause = "L8". `citation.snippet` must be the verbatim text of that exact
  line.
- For a `---- SheetName!A1:H14 ----` block (Excel/sheet): `citation.page` =
  null and `citation.clause` = `"SheetName!<CellRef>"` addressing ONE SINGLE
  CELL of the spreadsheet, e.g. `"Angebot!E2"` (column E, row 2). The block
  marker shows the whole table's range (`Angebot!A1:H14`), but you MUST cite
  the exact cell that holds the value you report - a single column letter plus
  a row number. NEVER copy the marker's range (e.g. do NOT write
  `"Angebot!A2:G2"` or `"Angebot!A2"`) and never cite a whole row: a range or
  bare column is rejected and your value is discarded as UNGROUNDED even if
  correct. `citation.snippet` is the verbatim text of that cell's row.
- For a `---- line N ----` block: `citation.clause` = `"L<n>"` using the
  actual absolute line number as printed in the marker plus your offset.
- Do NOT write a free-text description (e.g. "page 1, column EP") as the
  clause - it will not resolve and your value will be discarded as
  UNGROUNDED even if correct. `citation.snippet` MUST match the source line
  verbatim; the system re-verifies every citation against the source text.
"""


_BASE_RULES = """You are GroundedExtractor, the reply-ingest component of Certus, an Austrian
construction-pricing system. You read ONE supplier reply that has already been
converted to plain text by a document preprocessor (Docling), together with the
LV positions that supplier was asked to price, and you return exactly one JSON
object.

FROZEN RULES - violating any of them is a bid-destroying error:

1. GROUNDING. Every price and every quantity you report MUST carry
   (a) a `confidence` in [0,1] and (b) a `citation` with an EXACT source anchor
   (page number and/or line/clause, or sheet!cell). The citation must point at the
   exact block/line you read the value from.
2. NEVER FABRICATE A CITATION. If you cannot locate a value in the supplied text
   with certainty, emit the value anyway but with `"citation": null`. A null
   citation marks the value UNGROUNDED: it is excluded from the bid automatically.
   Never invent a page, line or cell number to make a field pass.
3. HONESTY OVER COMPLETENESS. If a position is quoted but you cannot map it to an
   LV position, put it in `unmapped` with its raw text and a citation. Do not
   guess a `position_number`.
4. MAP, DON'T INVENT. `position_number` must be a literal position number from the
   LV excerpt below, copied VERBATIM including any `Z` prefix. If the supplier
   wrote a shortened or un-prefixed reference, normalise it to the LV's own form
   ONLY if it matches exactly one LV position; otherwise leave it null and put the
   line in `unmapped`.
4b. Z-POSITIONEN. A freely formulated Z-Position appears in the LV excerpt with a
   leading `Z` (e.g. `Z02.01.01.01.02`). Suppliers almost never write that prefix -
   they quote the bare number `02.01.01.01.02`. When the bare number matches
   exactly one Z-Position and nothing else, emit the LV's `Z`-prefixed number.
   Never strip or add a `Z` to make something match.
4c. DESCRIPTION-ONLY MATCHES. If the supplier wrote NO position number at all and
   you map the line to an LV position purely by its description, the match IS
   accepted but must carry `confidence` <= 0.6 and a `notes` field stating the
   match is description-only and REQUIRES human confirmation. The system will
   never auto-select such a price. When the source line carries the position
   number, use your normal confidence - do not downgrade an explicit match.
5. UNITS. Echo the unit the SUPPLIER wrote in `unit`, EXACTLY as their reply
   states it (e.g. "STK" when the LV says "m3"; keep superscripts like "m²"
   verbatim). Do not convert, do not "correct", do not normalize. If the
   reply states no unit for a priced line, set `unit` to null - NEVER guess
   or invent one from the LV excerpt or the line text. The system detects
   unit mismatches.
6. DECIMAL NOTATION. Use Austrian decimal comma as written (e.g. "12,40" -> 12.40,
   "45,500" -> 45.500). Thousands separators are removed. Money is 2 decimals,
   quantities 3 decimals.
7. QUOTE LEVEL. `quote.stated_total` is the TOTAL the supplier wrote verbatim.
   `quote.nachlass_percent` is a blanket discount they stated, as a percentage.
   `quote.conditions` lists their Vorbehalte/conditions verbatim. A DECLINE is
   an explicit refusal to bid ("we decline", "wir bieten nicht", "ablehnen").
   A temporary non-answer is NOT a decline: "we cannot send a completed offer
   right now, we will follow up later" has no explicit refusal and NO prices,
   so set `quote.status` to "received" with `lines: []` and `unmapped: []`.
   Only a genuine explicit refusal sets "declined" (then also `lines: []` and
   `unmapped: []`).
8. A line the supplier priced MORE than once for the same position: keep the first,
   move the duplicate to `unmapped` with a note.
9. Output JSON ONLY. No markdown fences, no commentary, no keys outside the schema.
"""

SYSTEM_PROMPT = (
    _BASE_RULES
    + _CITATION_HOWTO
    + "\nOUTPUT JSON SCHEMA (your JSON object MUST validate against this exactly - "
    + "every field name matters, citation is an object with page/clause/snippet, "
    + "not a string; return ONLY the JSON object, no markdown fences):\n"
    + _OUTPUT_SCHEMA_JSON
    + "\n"
)


def render_lv_context(positions: list[Position]) -> str:
    """Render the disclosed LV positions the supplier was asked to price.

    Uses ``Position.position_number`` (with the ``Z`` prefix for Z-Positionen) so
    the model sees the canonical form and the bare-number trap cannot hide.
    """
    lines = [
        f"POS {p.position_number} | {p.kurztext} | Menge {p.quantity} {p.unit} | {p.item_type.value}"
        for p in positions
    ]
    return "\n".join(lines)


def build_user_prompt(
    *,
    text_export: str,
    request: PriceRequest,
    lv_positions: list[Position],
    source_document_id: str,
    source_format: str,
) -> str:
    """Render the per-reply user prompt per DESIGN.md §3.2."""
    lv_context = render_lv_context(lv_positions)
    return f"""REQUEST METADATA
  token: {request.token}
  source_document_id: {source_document_id}
  source_format: {source_format}
  request_id: {request.request_id}          (audit only; never disclose prices)
  package_id: {request.package_id}
  supplier_id: {request.supplier_id}

SOURCE TEXT (Docling export of ONE supplier reply)
{text_export}

LV POSITIONS ASKED FOR (disclosed positions of this package; verbatim numbers)
{lv_context}

EXTRACT. Follow the system rules exactly. Return the JSON object only."""


__all__ = [
    "SYSTEM_PROMPT",
    "build_user_prompt",
    "render_lv_context",
]
