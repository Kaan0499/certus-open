# T05 — GroundedExtractor: supplier-reply → ExtractionResult → SupplierQuote

**Status:** DESIGN ONLY (v0). Authored by Atlas (architect), branch `agent/atlas`.
**Frozen contract layer:** `spec/contracts/**` @ `v0-contracts`. Nothing here redefines a
contract type; everything here imports from `spec.contracts`.

This document specifies the *unstructured supplier-reply parser* that T05 builds. The
implementation must be buildable and testable **without** Docling, OCR, or any ML
runtime. The heavy document preprocessing is explicitly a separate machine's job.

---

## 1. The boundary contract (Docling separation)

Two systems, two repos' worth of responsibility, one narrow interface:

```
                        SEPARATE MACHINE                          THIS EXTRACTOR (T05)
   supplier PDF / Excel / scan        |      raw text + tables      |
        + page/sheet geometry  ──────►│  source text (anchor-tagged)|──► GroundedExtractor
        Docling / OCR stack           │  + page/sheet metadata      │      (prompt + rules)
                                      │      + LV position excerpts │
                                      └─────────────────────────────┘
```

**Docling side (NOT built here, NOT importable here):**
- Turns one reply artifact (`PDF`, `EXCEL`, `CSV`, `EMAIL`, `IMAGE`) into a **plain-text
  dump with anchors**. Output shape (this is the ONLY thing T05 consumes):

  ```
  # DOCLING_EXPORT v1
  source_document_id: <id>
  source_format: <pdf|excel|csv|email|image>
  ---- page 1 ----            (PDF/scan/email: 1-based page number)
  <text block>
  ---- sheet!A1:sheet!H12 ----   (Excel: sheet + cell range for the block)
  <text block>
  ---- line 3 ----             (CSV/plain text: 1-based line number)
  <line text>
  ```

- Every block/line the extractor may cite carries an **anchor**: `p.<n>` / `sheet!<cell>`
  / `L<n>` (line). No geometry, no layout boxes, no bounding boxes are required by T05
  (a `bbox` may be added later for reviewer highlighting; it is optional).
- **Anchor convention:** line anchors `L<n>` are 1-based within a block, counting from
  the first text line *after* the `---- page N ----` / `---- sheet!A1:H12 ----` marker.
  A `sheet!<cell>` anchor is the real Excel grid cell. A `p.<n>` anchor is a 1-based PDF
  page number. A citation must combine `page` (PDF/scan/email) **or** `clause`
  (`sheet!<cell>` / `L<n>`) — or both.
- **FIX-4 amendment (t05_live_run_report.md):** the live model miscounts `L<n>` by ±1 on
  long page blocks ~3/4 of the time, which previously cascaded correct values to
  UNGROUNDED and the whole quote to `received`. Two changes:
  1. **Resolution-side tolerance (extractor.py):** `DoclingSource.resolve()` now
     accepts the citation `snippet`. When the strict `L<n>` line is in range but does
     not carry the snippet, the block is re-searched for a **unique** line carrying it
     (exactly one match grounds it; zero or several fail). Out-of-range `L<n>` and
     wrong-page anchors stay unresolvable — the resolver never fabricates and never
     hops blocks/pages.
  2. **Prompt-side (prompts.py):** `SYSTEM_PROMPT` now embeds the literal output JSON
     Schema (rendered from `GroundedExtractorOutput.model_json_schema()`) and a
     plain-English `L<n>` counting convention, so a live model emits schema-valid
     JSON with resolvable anchors on the first call (previously only the external
     harness supplied these). Rule 7 now also distinguishes an explicit decline from
     a temporary non-answer (both may carry zero lines, but only a genuine refusal
     is `declined`).

     > **Audit note (FIX-4):** when the tolerant path grounds via a unique snippet
     > match, the stored `citation.clause` keeps the model's original (possibly
     > miscounted) `L<n>`. Rewriting it would fabricate an anchor the model never
     > wrote; the `citation.snippet` is the verifiable evidence and is always present
     > on a grounded line, so an auditor can re-verify against the source text.

**GroundedExtractor side (what T05 builds):**
- Takes exactly the Docling text export (string) **plus** the relevant LV position
  excerpts (list of `Position` for the package being priced).
- Returns a validated `GroundedExtractorOutput` (see `schema.py`), then maps it
  deterministically into an `ExtractionResult` and a `SupplierQuote`.

**Hard rules of the boundary:**
1. T05 never opens a PDF, workbook, or image. It only reads the anchor-tagged text dump.
2. The extractor must be fully unit-testable against `tests/fixtures/replies/*` — the
   fixtures are already in Docling-export shape, so no Docling is needed to test.
3. If the reply artifact cannot be converted to the text-export shape, the **caller**
   (the ingest endpoint) rejects it upstream with `SourceFormat.OTHER` / an error — the
   extractor never invents a format.
4. No new dependencies. `docling`, `torch`, `transformers`, OCR stacks and any ML runtime
   remain **forbidden** (see `pyproject.toml` + `spec/PRD.md` §2).

---

## 2. Pipeline overview (what the implementer implements)

```
Docling text export + LV excerpts
        │
        ▼
┌──────────────────────────────┐
│  STEP 1  prompt_assembler    │  builds system + user prompt (section 3)
└──────────────────────────────┘
        │
        ▼
┌──────────────────────────────┐
│  STEP 2  model call          │  returns ONE JSON object; no free text
└──────────────────────────────┘
        │
        ▼
┌──────────────────────────────┐
│  STEP 3  validate            │  pydantic -> GroundedExtractorOutput (schema.py)
└──────────────────────────────┘
        │
        ▼
┌──────────────────────────────┐
│  STEP 4  deterministic map   │  token resolve; position mapping; grounding split
└──────────────────────────────┘
        │
        ▼
┌──────────────────────────────┐
│  STEP 5  emit                │  ExtractionResult + SupplierQuote (contracts)
└──────────────────────────────┘
```

- **Steps 4–5 are pure code.** No model in the loop. The model may *propose* a
  `position_number`; code *verifies* it. Never trust the model's mapping; never guess a
  token; never guess a citation.
- If the model output fails `GroundedExtractorOutput` validation (schema.py), **raise**
  (fail loudly, `AGENTS.md` §4) — do not repair the JSON heuristically. A single retry
  with the validation error appended to the prompt is allowed; a second failure raises.

---

## 3. The extraction prompt

The prompt is a **system** prompt (fixed role + rules) and a **user** prompt (the reply
text + LV context + request metadata). Both are rendered by `prompt_assembler`.

### 3.1 System prompt (template — fixed text)

```
You are GroundedExtractor, the reply-ingest component of Certus, an Austrian
construction-pricing system. You read ONE supplier reply that has already been
converted to plain text by a document preprocessor (Docling), together with the
LV positions that supplier was asked to price, and you return exactly one JSON
object.

FROZEN RULES — violating any of them is a bid-destroying error:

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
   wrote a shortened or un-prefixed reference (e.g. "Pos 01.01.02.03.01",
   "0101020301", or "02.01.01.01.02" for a Z-Position), normalise it to the LV's
   own form ONLY if it matches exactly one LV position; otherwise leave it null and
   put the line in `unmapped`.
4b. Z-POSITIONEN. A freely formulated Z-Position appears in the LV excerpt with a
   leading `Z` (e.g. `Z02.01.01.01.02`). Suppliers almost never write that prefix -
   they quote the bare number `02.01.01.01.02`. When the bare number matches exactly
   one Z-Position and nothing else, emit the LV's `Z`-prefixed number. Never strip
   or add a `Z` to make something match.
5. UNITS. Keep the unit the SUPPLIER wrote in `unit` (e.g. "STK" when the LV says
   "m3"). Do not convert, do not "correct". The system detects unit mismatches.
6. DECIMAL NOTATION. Use Austrian decimal comma as written (e.g. "12,40" -> 12.40,
   "45,500" -> 45.500). Thousands separators are removed. Money is 2 decimals,
   quantities 3 decimals.
7. QUOTE LEVEL. `quote.stated_total` is the TOTAL the supplier wrote verbatim.
   `quote.nachlass_percent` is a blanket discount they stated, as a percentage.
   `quote.conditions` lists their Vorbehalte/conditions verbatim. If the supplier
   explicitly declines to bid, set `quote.status` to "declined" and return
   `lines: []` and `unmapped: []`.
8. A line the supplier priced MORE than once for the same position: keep the first,
   move the duplicate to `unmapped` with a note.
9. Output JSON ONLY. No markdown fences, no commentary, no keys outside the schema.

Return the object matching this schema (JSON, UTF-8):
{
  "schema_version": "1.0",
  "token": "<the request token from the metadata, verbatim>",
  "source_document_id": "<verbatim>",
  "source_format": "<pdf|excel|csv|email|image>",
  "quote": {
    "status": "received|declined",
    "valid_until": "<ISO date or null>",
    "currency": "EUR",
    "nachlass_percent": <number or null>,
    "stated_total": <number or null>,
    "conditions": ["<verbatim condition>", ...],
    "decline_reason": "<text or null>"
  },
  "lines": [
    {
      "raw_line_id": "<stable id of the source line, e.g. 'p1-L4' or 'row5'>",
      "source_text": "<verbatim text of the source line>",
      "position_number": "<dotted LV number or null>",
      "unit_price": <number>,
      "quantity": <number or null>,
      "unit": "<supplier-stated unit or null>",
      "line_total": <number or null>,
      "lead_time_days": <integer or null>,
      "alternative": <boolean>,
      "confidence": <0..1>,
      "citation": {"source_document_id": "...", "page": <n or null>, "clause": "<sheet!cell|L<n>|T<n>R<n> or null>", "snippet": "<verbatim supporting text>"},
      "notes": "<free text or null>"
    }, ...
  ],
  "unmapped": [
    {
      "raw_line_id": "...",
      "source_text": "<verbatim text>",
      "confidence": <0..1>,
      "citation": {... or null},
      "notes": "<why it could not be mapped>"
    }, ...
  ]
}
```

### 3.2 User prompt (template — rendered per reply)

```
REQUEST METADATA
  token: {token}
  source_document_id: {source_document_id}
  source_format: {source_format}
  request_id: {request_id}          (audit only; never disclose prices)
  package_id: {package_id}
  supplier_id: {supplier_id}

SOURCE TEXT (Docling export of ONE supplier reply)
{docling_text_export}

LV POSITIONS ASKED FOR (disclosed positions of this package; verbatim numbers)
{lv_context}

EXTRACT. Follow the system rules exactly. Return the JSON object only.
```

Where `{lv_context}` is rendered from the package's `Position` objects as:

```
POS {position_number} | {kurztext} | Menge {quantity} {unit} | {item_type}
```

Example (matches `tests/fixtures/onlv/multi_level.onlv`):

```
POS 01.01.01.01.01 | Aushub Maschinell | Menge 250.000 m3 | Grundposition
POS 01.01.01.01.02 | Sonderbodensondierung | Menge 10.000 m2 | Eventualposition
POS 01.01.02.03.01 | Stahlbeton C25/30 liefern und einbauen | Menge 45.500 m3 | Grundposition
POS 01.01.02.03.02 | Betonpumpenzuschlag | Menge 45.500 m3 | Zuschlagsposition
POS 02.01.01.01.01 | Pauschal fuer Gehwegpflaster | Menge 1.000 PA | Pauschalposition
POS Z02.01.01.01.02 | Spezialpflaster Naturstein | Menge 120.000 m2 | Z-Position
```

> **The Z-prefix trap (verified against the real fixtures).** `lv_context` MUST be
> rendered from `Position.position_number`, which prefixes `Z` for a Z-Position
> (`spec/contracts/tender.py:293-295`). The last line above is `Z02.01.01.01.02`, **not**
> `02.01.01.01.02` — the latter is not a position in the tender at all, and
> `StructuredTender.by_number()` returns `None` for it. Suppliers quote the bare number,
> so the model must normalise up to the canonical `Z…` form (system rule 4b) and step 4
> must verify against `tender.position_numbers`. Getting this wrong silently drops the
> Z-Position from the Preisspiegel or, worse, invents a position number that no LV
> contains. Three of the five fixtures exercise exactly this mapping.

**Prompt contract:** the model sees *only* the disclosed positions (subset of the
package's positions per `PriceRequest.disclosed_positions`). A `position_number` outside
that set is rejected by step 4 and demoted to `unmapped`.

---

## 4. `schema.py` — the model output schema

`domains/construction/response_ingest/schema.py` defines `GroundedExtractorOutput` (the
single JSON the model must return), `QuoteHeaderDraft`, `LineDraft`, `UnmappedDraft`. It
**imports** every value type from `spec.contracts` (`CertusModel`, `Citation`,
`Confidence`, `CurrencyCode`, `Money`, `Quantity`, `UnitOfMeasure`, `UnitPrice`,
`QuoteStatus`, `SourceFormat`, `TOKEN_MIN_LEN`). It redefines nothing.

Envelope-level invariants enforced by `schema.py` validators (these are the *model
output* contract, distinct from but feeding the frozen contracts):

- `token` is present and ≥ `TOKEN_MIN_LEN` (32).
- `raw_line_id` unique across `lines` + `unmapped`.
- `quote.status == "declined"` ⇒ `lines == []` **and** `unmapped == []`.
- A `LineDraft` with a `citation` must carry `page` or a `clause` (a cell/line anchor) —
  i.e. `Citation.locator()` is non-trivial. `citation == null` is always legal and always
  means UNGROUNDED.
- `unit_price` is required on a line; `quantity`/`unit`/`line_total` are optional (the
  supplier may not have restated them).

These validators are **not** contract changes: they shape untrusted model output before
it is mapped onto the frozen contracts.

---

## 5. Deterministic post-processing (steps 4–5)

All of this is code in the implementation; the model plays no part.

### 5.1 Token resolution
`GroundedExtractorOutput.token` must match exactly one `PriceRequest` (provided by the
caller's registry). No match ⇒ **raise** (unknown token is rejected, never guessed —
T05 AC-1). On match, the request supplies `request_id`, `tender_id`, `package_id`,
`supplier_id`, `disclosed_positions`.

### 5.2 Position mapping
For each `LineDraft`:
- `position_number` in `disclosed_positions` **and** resolves in the LV ⇒ candidate
  `QuoteLine`.
- `position_number` present but NOT in `disclosed_positions`/LV ⇒ **do not guess**;
  demote to an unmapped/ungrounded record with the model's text and citation.
- `position_number` null ⇒ unmapped/ungrounded record.

### 5.3 Grounding split (the non-negotiable)
- A value with `citation is None` is **UNGROUNDED**. Emit it as an `ExtractedField` with
  `citation=None` (visible to the reviewer, `ExtractionResult.ungrounded()`, excluded by
  `ExtractionResult.grounded()` / `usable_values()`). It must **never** become a
  `QuoteLine` price that enters a Preisspiegel.
- A value with a citation *and* a resolved position becomes a grounded `QuoteLine` /
  `ExtractedField`. `confidence < 0.75` automatically yields
  `GroundingStatus.NEEDS_REVIEW` (contract logic) — no extra code.
- The only sanctioned downstream feeds are `ExtractionResult.grounded()` /
  `usable_values()` and `SupplierQuote.grounded_lines`. (The task brief's
  `grounded_only()` corresponds to these methods.)

### 5.4 Output construction
1. **ExtractionResult** (`SourceFormat` from the request; `extractor="grounded_extractor"`,
   `model=<model id>`):
   - one `ExtractedField` per **grounded mapped** line: `name="line_<raw_line_id>_unit_price"`
     (plus `_quantity`, `_unit`, `_line_total`, `_lead_time_days` as present), value, the
     model's `confidence`, the model's `citation`, `extractor="grounded_extractor"`.
   - one `ExtractedField` per **unmapped/uncited** line:
     `name="line_<raw_line_id>_unmapped"`, `value=<source_text>`, confidence, `citation`
     (may be None ⇒ UNGROUNDED).
   - quote-level fields: `stated_total`, `valid_until`, `nachlass_percent`, and one
     `conditions` field per condition — each carrying a citation when locatable.
   - `stated_total_mismatch`: if `quote.stated_total` disagrees with
     `Σ quantity × unit_price` over **all grounded, mapped lines**, emit an
     `ExtractedField` naming both numbers and the delta. **Never overwrite the stated
     total** — `SupplierQuote.stated_total` stays exactly as the supplier wrote it.

     > **Scope boundary:** this is a check on the *supplier's own arithmetic*, so it sums
     > every line they priced, Eventualpositionen included. Do **not** apply the ÖNORM
     > Eventual carve-out here. Excluding Eventualpositionen from the Angebotssumme is
     > `PricedLV.nettosumme` / `eventual_summe` — T06's job, not T05's. Conflating the two
     > produces false "mismatch" reports and a wrong bid total.
     >
     > A mismatch is therefore *information*, not an error: it legitimately fires when a
     > supplier fat-fingers a sum, when they silently exclude an Eventualposition from
     > their total, or when their total includes a line Certus could not map. All three
     > go to the human with both numbers shown.
2. **SupplierQuote**:
   - header merged from the resolved `PriceRequest` (`request_id`, `tender_id`,
     `package_id`, `supplier_id`, `token`) + `quote` draft (`valid_until`, `currency`,
     `nachlass_percent`, `stated_total`, `conditions`).
   - `status`: `QuoteStatus.DECLINED` iff the model said declined (then `lines=[]` —
     the contract enforces this); otherwise `QuoteStatus.PARSED` if any line, else
     `QuoteStatus.RECEIVED`.
   - `lines`: one `QuoteLine` per grounded mapped line — `position_number`,
     `unit_price`, `quantity`, `unit` (as the supplier wrote it, for T07 mismatch
     detection), `total_price` (as written), `lead_time_days`, `alternative`,
     `confidence`, `citation`.
   - `source_document_id`, `source_format` from the request; `extraction_id` from the
     `ExtractionResult`.

### 5.5 Errors
- Unknown token, unparseable JSON, schema-validation failure after retry ⇒ raise a typed
  error. No silent coercion, no `except: pass` (`AGENTS.md` §4).

---

## 6. Contract mapping table

| Model output (schema.py)         | Frozen contract                       | Notes |
|----------------------------------|---------------------------------------|-------|
| `token`, `source_document_id`, `source_format` | `SupplierQuote.token/...`, `ExtractionResult.source_document_id/source_format` | verbatim |
| `LineDraft` (mapped + cited)     | `QuoteLine` + `ExtractedField`        | `unit_price` always present; quantity/unit optional |
| `LineDraft` (unmapped or uncited)| `ExtractedField` (citation may be None) | never a `QuoteLine` |
| `quote.stated_total`             | `SupplierQuote.stated_total`          | kept as written; mismatch surfaced, not overwritten |
| `quote.valid_until`              | `SupplierQuote.valid_until`           | contract rejects `< received_at` |
| `quote.nachlass_percent`         | `SupplierQuote.nachlass_percent`      | `Quantity`, 3dp |
| `quote.status == declined`       | `SupplierQuote.status=DECLINED`, `lines=[]` | contract enforces zero lines |
| `quote.conditions`               | `SupplierQuote.conditions`            | verbatim list |
| resolved `PriceRequest`          | `request_id/tender_id/package_id/supplier_id` | never taken from the model |

---

## 7. Fixtures (test data is already here)

Five messy replies in Docling-export shape under `tests/fixtures/replies/`, each with an
`expected_*.json` that is the **correct `SupplierQuote`** the extractor must emit. All use
positions from `tests/fixtures/onlv/multi_level.onlv`.

| Fixture (input)                          | Shape                       | What it exercises |
|------------------------------------------|-----------------------------|-------------------|
| `reply_pdf_dump.txt`                     | anchor-tagged PDF text dump | table w/ noise, one unmappable line, stated-total mismatch |
| `reply_excel_table.csv`                  | `;`-separated Excel export  | sheet/row anchors, partial refs |
| `reply_terse_email.txt`                  | short email body            | explicit DECLINE → `QuoteStatus.DECLINED`, zero lines |
| `reply_partial_quote.txt`                | text reply                  | subset of positions quoted; unmapped lines |
| `reply_wrong_units.txt`                  | text reply                  | supplier-stated unit ≠ LV unit (grounded, mismatch left for T07) |

`expected_*.json` files validate directly against `spec.contracts.supplier.SupplierQuote`
(they are NOT the model output schema — they are the final contract objects). They carry
**fixed synthetic ids** (`quote_id`, `extraction_id`, `received_at`) so the tests can
diff them byte-for-byte after normalising the implementation's auto-generated ids
(`quote_id`, `extraction_id`, `received_at`, `ExtractionResult.extraction_id`/`extracted_at`)
to the fixture values. The correct `SupplierQuote` per fixture:

| Fixture | Expected status | Grounded lines | Σ qty×EP | stated_total | Total check |
|---------|-----------------|----------------|----------|--------------|-------------|
| `reply_pdf_dump.txt` | `parsed` | 6 | 19803.25 | 19600.00 | **mismatch** — supplier arithmetic error; also one unmapped line (`Vermessung`, p.2 L4) and one `NEEDS_REVIEW` line (conf 0.72) |
| `reply_excel_table.csv` | `parsed` | 6 | 19803.25 | 19651.25 | **mismatch** — supplier excluded the Eventualposition (152.00) from their own total; sheet!cell citations |
| `reply_terse_email.txt` | `declined` | 0 | — | `null` | n/a — explicit decline, zero lines |
| `reply_partial_quote.txt` | `parsed` | 3 | 11529.75 | 11719.75 | **mismatch** — supplier's total includes the unmapped `Aushub zusaetzlich` line (190.00) |
| `reply_wrong_units.txt` | `parsed` | 6 | 19803.25 | 19803.25 | **clean** — arithmetic agrees; supplier-stated units kept verbatim (`m3` where LV says `m2`, `STK` where LV says `m3`) for T07 to flag |

The three mismatch flavours are deliberate: an arithmetic slip, an Eventual carve-out by
the supplier, and a total that includes an unmappable line. All three must reach the human
with both numbers; none may be silently "corrected".

the implementer must
make `tests/test_t05_response_ingest.py` assert each fixture's output equals its
`expected_*.json`.

---

## 8. Implementation instructions

1. **Files you build:** `domains/construction/response_ingest/extractor.py` (steps 1–5),
   `domains/construction/response_ingest/prompts.py` (system/user renderers from §3),
   `domains/construction/response_ingest/errors.py`, and
   `tests/test_t05_response_ingest.py`. `schema.py` and `DESIGN.md` are already frozen
   deliverables — import `GroundedExtractorOutput` from
   `domains.construction.response_ingest.schema`, do not edit it.
2. **Public API** (export from `domains/construction/response_ingest/__init__.py`):
   `ingest_reply(text_export: str, *, lv_positions: list[Position], request: PriceRequest,
   model_call: Callable[[str, str], str]) -> tuple[ExtractionResult, SupplierQuote]`.
   The `model_call` is injected so tests run against a fake/model without any ML runtime.
3. **Order:** resolve token → validate model JSON (`GroundedExtractorOutput`) → map →
   grounding split → emit contracts. Raise on: unknown token, JSON that fails validation
   after one repair-retry, declined-with-lines.
4. **Grounding:** use `ExtractionResult.grounded()`/`usable_values()` and
   `SupplierQuote.grounded_lines` in tests to prove uncited values are excluded. Never
   fabricate a citation.
5. **Deps:** none added. pydantic + stdlib only.
6. **AC traceability:** every item in `tasks/dag.yaml` T05 `acceptance_criteria` maps to a
   test in `tests/test_t05_response_ingest.py`.

---

## 9. Acceptance-criteria traceability (design → dag.yaml T05)

| dag.yaml T05 AC | Where the design guarantees it |
|-----------------|--------------------------------|
| Resolve reply by token; unknown token rejected | §5.1, §8 step 3 |
| Every `QuoteLine` has confidence + Citation (page or sheet!cell) | §3 system rules 1–2, §4 schema validators |
| Unmappable lines → ungrounded `ExtractedField`, not dropped | §5.2–5.3 |
| `grounded_lines` excludes citation=None lines | §5.3, contract `QuoteLine.is_grounded` |
| Stated total mismatch surfaced, not overwritten | §5.4 item 1, `stated_total_mismatch` |
| Explicit decline → `DECLINED`, zero lines | §3 system rule 7, §5.4, contract validator |
