# T07 — Rule Catalog (`rules.md`)

**Authoritative per-rule specification.** the implementation implements exactly these rules;
Someone else writes independent tests from this file alone. Architecture and the paranoid
principle: `DESIGN.md`. Severities are frozen: `KO` blocks export (unacknowledgeable),
`WARNING` needs human acknowledgement, `INFO` informational.

Conventions used throughout:

- `Violation.code` matches `^[A-Z0-9_.]+$`, ≤ 64 chars.
- `Violation.domain` is a `RuleDomain` member.
- `rule_reference` is the citation string that goes into the audit record.
  `[CONFIRM]` = domain convention, **not** verified against the standard — listed on
  the DESIGN.md §7 confirmation list (T00v gate).
- `observed`/`expected`/`remediation` must be filled on every violation (audit value).
- Every rule function: `(plv, *, tender, unpriced_ids, preisspiegel, quotes, now) -> list[Violation]`.
  Rules that need an input that is absent return `[]` and mark themselves **not
  evaluated** (never listed in `rules_run`).
- Test specs use the adversarial row style from DESIGN.md §8 and the unit-test style
  of `tests/test_contracts.py`.

---

## 1. Rule inventory

| # | Code | Severity | Domain | Evaluated when |
|---|---|---|---|---|
| R1 | `COMPLETENESS_UNPRICED_MANDATORY` | KO | COMPLETENESS | always |
| R2 | `COMPLETENESS_UNKNOWN_POSITION` | KO | COMPLETENESS | always |
| R3 | `OENORM_KURZTEXT_TOO_LONG` | KO | OENORM | always |
| R4 | `OENORM_QUANTITY_SCALE` | KO | OENORM | always |
| R5 | `OENORM_Z_POSITION_MISSING_LANGTEXT` | KO | OENORM | always |
| R6 | `PROVENANCE_MISSING_CITATION` | KO | PROVENANCE | always |
| R7 | `ARITHMETIC_QUOTE_DEVIATION` | KO | ARITHMETIC | preisspiegel or quotes present |
| R8 | `ROUNDTRIP_PARSE` | KO | ROUNDTRIP | via `compare_round_trip` |
| R9 | `COMMERCIAL_UNIT_PRICE_OUTLIER` | WARNING | COMMERCIAL | preisspiegel present |
| R10 | `OENORM_Z_FLAG_STATE_SUSPECT` | WARNING | OENORM | always |
| R11 | `PROVENANCE_LOW_CONFIDENCE` | WARNING | PROVENANCE | always |
| R12 | `OENORM_UNIT_MISMATCH` | WARNING | OENORM | always |
| R13 | `COMMERCIAL_BINDE_FRIST_EXPIRED` | WARNING | COMMERCIAL | quotes present |
| R14 | `COMPLETENESS_UNPRICED_EVENTUAL` | INFO | COMPLETENESS | always |

---

## 2. R1 `COMPLETENESS_UNPRICED_MANDATORY` — KO

- **Trigger:** every tender position with `item_type != ItemType.EVENTUALPOSITION`
  (the mandatory set: Grund-, Zuschlag-, Pauschal-, Z-Positionen) must have a
  selected Einheitspreis. A position is priced iff its `position_number` is in
  `plv.position_numbers` **and** not in `unpriced_ids`.
- **Deterministic logic:**
  ```
  covered = set(plv.position_number)
  mandatory = [p for p in tender.positions
               if p.item_type is not ItemType.EVENTUALPOSITION]
  missing = [p for p in mandatory
             if p.position_number not in covered or
                (unpriced_ids and p.position_number in unpriced_ids)]
  for p in missing: emit KO(R1, position_number=p.position_number)
  ```
  `unpriced_ids` is authoritative when provided (T06's return value); without it,
  `missing = mandatory − covered`.
- **Citations:** `rule_reference = "OENORM A 2063 (Angebot: jede Position erhält
  einen Einheitspreis); BVergG 2018 §127 Abs 1 Z 4 (Inhalt der Angebote: Preise je
  Position; Erläuterungspflicht bei fehlendem Preis); §141 Abs 1 Z 7 (Ausscheiden
  unvollständiger/unbehebbarer Angebote) [CONFIRM-C8]; Certus-Hausregel:
  unbepreiste Pflichtposition = KO ohne Ausnahme (strenger als §127 Abs 1 Z 4)"`
- **observed:** `"no Einheitspreis"` — **expected:** `"unit_price set"` —
  **remediation:** `"obtain a grounded supplier price for this position (T05/T06) or remove it from the tender scope"`.
- **Unit tests:**
  1. unpriced Grundposition (in `unpriced_ids`, absent from plv) → 1 KO, `export_blocked is True`, `assert_exportable()` raises.
  2. unpriced Pauschalposition → KO. 3. unpriced Zuschlagsposition → KO.
  4. unpriced Z-Position → KO (it counts toward the total).
  5. unpriced Eventualposition → **no** R1 violation; R14 INFO instead.
  6. all mandatory priced → no violation; `COMPLETENESS_UNPRICED_MANDATORY` still in `rules_run`.
  7. `unpriced_ids` omitted → computed from `tender.position_numbers − plv.position_numbers`.
- **Adversarial:** see DESIGN.md §8 R1 rows.

---

## 3. R2 `COMPLETENESS_UNKNOWN_POSITION` — KO

- **Trigger:** any `plv` position whose `position_number` is not a position of the
  tender: `plv_numbers − tender.position_numbers`. A corrupted number (dropped Z
  prefix, index typo, invented number) means the bid prices something the LV does
  not contain — identity is wrong, so the export must not happen.
- **Deterministic logic:** `unknown = [pp for pp in plv.positions if pp.position_number not in tender_numbers]`.
- **Citations:** `"OENORM A 2063 (Positionsnummerierung); StructuredTender is the source of truth for position identity"`.
- **Unit tests:**
  1. invented number `99.99.99.99.99` in plv → 1 KO.
  2. plv has `Z02.01.01.01.02` while tender only has bare `02.01.01.01.02` → KO (Z-prefix lost upstream = wrong identity).
  3. all numbers resolve → pass; code in `rules_run`.
- **Adversarial:** DESIGN.md §8 R2 rows.

---

## 4. R3 `OENORM_KURZTEXT_TOO_LONG` — KO (BACKSTOP)

- **Trigger:** `len(pp.kurztext) > KURZTEXT_MAX_LEN` (60) on any plv position.
- **Why it exists:** the frozen `Kurztext` type already rejects >60 at construction —
  a contract-valid `PricedLV` cannot violate it. Backstop for bypass paths
  (`model_construct`, future non-pydantic import/export writers). **Never fires on
  validated input; must fire on bypassed input.**
- **Deterministic logic:** `for pp: if len(pp.kurztext) > KURZTEXT_MAX_LEN: emit KO`.
- **Citations:** `"OENORM A 2063 (Kurztext max 60 Zeichen) [CONFIRM-C4]"`
- **Unit tests (adversarial, `model_construct`):**
  1. 61-char kurztext → 1 KO; `export_blocked is True`.
  2. 60-char kurztext → pass.
  3. 60 emoji code points → pass (`len()` = code points, matching the contract).
  4. empty kurztext → pass (contract rejects empties; rule guards only the cap).

---

## 5. R4 `OENORM_QUANTITY_SCALE` — KO (BACKSTOP)

- **Trigger:** any plv quantity `q` with `abs(q.as_tuple().exponent) != 3` — the
  invariant is **exactly** 3 decimal places, not "at most". Non-finite `Decimal`
  (NaN/Infinity) also fires.
- **Why it exists:** the frozen `Quantity` type normalises to exactly 3dp and
  rejects more — backstop for bypass paths.
- **Deterministic logic:**
  ```
  for pp in plv.positions:
      q = pp.quantity
      if not q.is_finite() or abs(q.as_tuple().exponent) != 3: emit KO
  ```
- **Citations:** `"OENORM A 2063 (Menge: genau 3 Nachkommastellen) [CONFIRM-C5]"`
- **Unit tests (adversarial, `model_construct`):**
  1. `12.5` (1dp) → KO. 2. `12.5001` (4dp) → KO. 3. `Decimal("NaN")` → KO.
  4. `12.500` → pass. 5. `0.000` → pass.

---

## 6. R5 `OENORM_Z_POSITION_MISSING_LANGTEXT` — KO (BACKSTOP)

- **Trigger:** a tender `Position` with `is_z_position=True` whose `langtext` is
  `None` or blank (`not langtext.strip()`).
- **Why it exists:** the frozen `Position` validator enforces this; backstop for
  bypass paths (incl. T08's export writer dropping a `<Langtext>`).
- **Deterministic logic:** `for p in tender.positions: if p.is_z_position and not (p.langtext and p.langtext.strip()): emit KO(p)`. Runs on the **tender**, not the plv — `PricedPosition` has no langtext field.
- **Citations:** `"OENORM A 2063 (Z-Positionen: frei formulierte Leistung braucht Leistungstext); T00 decision record; single-language langtext per C10"`
- **Unit tests (adversarial, `model_construct`):**
  1. Z position with `langtext=None` → KO.
  2. Z position with `langtext="   "` → KO.
  3. Z position with valid langtext → pass.
  4. non-Z position with `langtext=None` → pass (rule not applicable).

---

## 7. R6 `PROVENANCE_MISSING_CITATION` — KO (BACKSTOP)

- **Trigger:** plv position with `origin == PriceOrigin.SUPPLIER_QUOTE` and
  (`citation is None` **or** `source_quote_id is None`). One violation per missing
  piece; same code, `field_path` distinguishes (`positions[i].citation` /
  `positions[i].source_quote_id`).
- **Why it exists:** the frozen `PricedPosition._check_price` enforces this;
  backstop for bypass paths. Grounding is non-negotiable (AGENTS.md §5, PRD §4).
- **Citations:** `"PRD Grounding: no citation = ungrounded = never downstream; spec/contracts/priced.py provenance rule"`
- **Unit tests (adversarial, `model_construct`):**
  1. SUPPLIER_QUOTE, `citation=None` → KO.
  2. SUPPLIER_QUOTE, citation set, `source_quote_id=None` → KO.
  3. SUPPLIER_QUOTE, both present → pass.
  4. HISTORICAL origin without citation → pass (contract routes those through `reviewed_by`).

---

## 8. R7 `ARITHMETIC_QUOTE_DEVIATION` — KO

- **Trigger:** a plv price that differs from the reconciled selection. When
  `preisspiegel` is provided: for each plv position, find the row
  (`row.position_number == pp.position_number`) and its selected cell
  (`cell.supplier_id == row.selected_supplier_id`); if the cell's `unit_price`
  differs from `pp.unit_price` → KO. When no preisspiegel but `quotes` provided:
  compare against the `QuoteLine` with matching position in the quote identified by
  `pp.source_quote_id`; deviation → KO.
- **Deterministic logic:** compare `Decimal` equality (both are 2dp-validated, so
  `==` is exact). One KO per deviating position, `observed` = plv price,
  `expected` = reference price.
- **Citations:** `"priced.py line_total / provenance: a PricedLV price must equal the reconciled Preisspiegel selection or its source QuoteLine"`
- **Unit tests:**
  1. cell price `2200.00` vs plv `2250.00` → KO.
  2. equal prices → pass.
  3. selected cell has `unit_price=None` → no R7 (that position is unpriced; R1 handles).
  4. no preisspiegel and no quotes → **not evaluated**; code absent from `rules_run`.
  5. no preisspiegel but quotes given → deviation vs QuoteLine fires; match passes.

---

## 9. R8 `ROUNDTRIP_PARSE` — KO

- **Trigger:** `compare_round_trip(source, reparsed)` — any inequality of the
  DESIGN.md §6 predicate (position-number sets; per-position kurztext, quantity,
  unit, item_type, is_z_position; Z-langtext presence; onlv_version; group paths).
- **Deterministic logic:** pairwise comparison on sorted position lists; one
  violation per differing position (or per missing/extra number), each with
  `observed`/`expected` naming the field.
- **Citations:** `"PRD rule 15 (round-trip or fail); dag.yaml T08"`
- **Unit tests:** DESIGN.md §8 R8 rows (missing position; quantity 12.500 vs
  12.600; unit m2 vs m3; kurztext changed; onlv_version differs; Z flag dropped;
  identical → pass).

---

## 10. R9 `COMMERCIAL_UNIT_PRICE_OUTLIER` — WARNING

- **Trigger (preisspiegel present only):** for each plv position, the selected cell
  of its row fires when `cell.is_outlier is True` **or** `unit_price > 2 × median`
  of the row's *quoted* (`unit_price is not None`) cells. Pre-empts the §137 deep
  price examination by surfacing the candidate now.
- **Deterministic logic:**
  ```
  quoted = [c.unit_price for c in row.cells if c.unit_price is not None]
  median = sorted(quoted)[len(quoted)//2]  # low median; 1-2 cells => no outlier by ratio
  if not quoted or len(quoted) < 3: no WARNING   # no peer spread to judge against
  if cell.is_outlier or cell.unit_price > 2*median: emit WARNING(R9)
  ```
  (Exactly mirrors T06's `>2x median` heuristic — one convention, not two.)
- **Citations:** `"BVergG price-examination duty (§137) [CONFIRM-C8]; OENORM A 2063 (Wertung); T06 preisspiegel.is_outlier"`
- **Unit tests:**
  1. `is_outlier=True` → WARNING; report `passed` still True.
  2. `is_outlier=False`, price > 2× median of ≥3 quoted cells → WARNING.
  3. price within spread → pass.
  4. row with 1–2 quoted cells → pass (no peer spread).
  5. no preisspiegel → not evaluated.

---

## 11. R10 `OENORM_Z_FLAG_STATE_SUSPECT` — WARNING (BACKSTOP)

- **Trigger:** plv position whose `position_number` starts with `"Z"` but whose
  tender position (exact number) has `is_z_position=False`. Impossible through
  validated construction (a `Z`-prefixed dotted number only exists if a
  Z-flagged position produced it) — reachable via bypass paths, where it warns
  before the round-trip KO (R8) turns a lost flag into a blocked export.
- **Deterministic logic:** `for pp in plv.positions: if pp.position_number.startswith("Z") and tender.by_number(pp.position_number).is_z_position is not True: emit WARNING`.
- **Citations:** `"OENORM A 2063 Z-Positionen numbering [CONFIRM-C2]"`
- **Unit tests (adversarial):**
  1. bypass-built plv/tender where a Z-prefixed number resolves to a non-Z
     position → WARNING; export **not** blocked.
  2. consistent Z flag → pass.

---

## 12. R11 `PROVENANCE_LOW_CONFIDENCE` — WARNING

- **Trigger:** plv position with `confidence < REVIEW_CONFIDENCE_THRESHOLD`
  (0.75) **and** `reviewed_by is None` → the price is grounded but needs human
  sign-off before it counts (NEEDS_REVIEW semantics; a reviewed price is accepted).
- **Deterministic logic:** compare with `REVIEW_CONFIDENCE_THRESHOLD` imported
  from the contract layer; exact member, never a redefined constant.
- **Citations:** `"spec/contracts/extraction.py REVIEW_CONFIDENCE_THRESHOLD; PRD Grounding (NEEDS_REVIEW)"`
- **Unit tests:**
  1. `confidence=0.72`, `reviewed_by=None` → WARNING.
  2. `confidence=0.72`, `reviewed_by="estimator@gc.example.com"` → pass (acknowledged).
  3. `confidence=0.90`, unreviewed → pass.
  4. default `confidence=1.0` → pass.

---

## 13. R12 `OENORM_UNIT_MISMATCH` — WARNING

- **Trigger:** plv position whose `unit` differs from the tender position's `unit`
  (same position_number), compared case-insensitively (`unit.upper()`), on the
  already-stripped values.
- **Deterministic logic:** `for pp in plv.positions: if pp.unit.upper() != tender.by_number(pp.position_number).unit.upper(): emit WARNING`.
- **Citations:** `"OENORM A 2063 (Einheiten); T05 unit-verbatim principle (reply_wrong_units fixture)"`
- **Unit tests:**
  1. `m2` vs `m3` → WARNING.
  2. match → pass.
  3. `pa` vs `PA` → pass (case-insensitive).

---

## 14. R13 `COMMERCIAL_BINDE_FRIST_EXPIRED` — WARNING

- **Trigger (quotes present only):** any quote with `valid_until` set and
  `valid_until < now` (UTC). One WARNING per expired quote; `position_number=None`
  (quote-level), `field_path=None`.
- **Deterministic logic:** `now` injected (`run_rulebook(..., now: datetime | None)`),
  defaults to `utc_now()`. Comparison on aware datetimes.
- **Citations:** `"BVergG 2018 §131 (Zuschlagsfrist: Dauer, Bindungswirkung,
  Hemmung während Nachprüfungsverfahren); §127 Abs 2 (Angebotsbindungserklärung)
  [CONFIRM-C8, C11]"`
- **Unit tests:**
  1. `valid_until` yesterday, `now` injected → WARNING.
  2. `valid_until` tomorrow → pass.
  3. `valid_until=None` → pass.
  4. no quotes → not evaluated.

---

## 15. R14 `COMPLETENESS_UNPRICED_EVENTUAL` — INFO

- **Trigger:** tender position with `item_type == ItemType.EVENTUALPOSITION` not
  covered by the plv (or listed in `unpriced_ids`). Eventualpositionen are
  optional by definition — this is a notice, not a concern.
- **Deterministic logic:** `for p in tender.positions: if p.item_type is EVENTUALPOSITION and (p.position_number not in covered or p.position_number in (unpriced_ids or [])): emit INFO`.
- **Citations:** `"OENORM A 2063 practice: Eventualpositionen optional [CONFIRM-C7]"`
- **Unit tests:**
  1. unpriced Eventualposition → exactly 1 INFO, `report.passed is True`,
     `export_blocked is False`, `summary()["INFO"] == 1`.
  2. priced Eventualposition → pass.

---

## 16. Cross-rule test spec

1. **Gate tests (mirror `tests/test_contracts.py::test_ko_blocks_export_...`):**
   for every KO rule, its fired violation alone makes `export_blocked=True` and
   `assert_exportable()` raise with the KO code in the message.
2. **Warnings don't block:** a report containing every WARNING (R9–R13) and INFO
   (R14) has `passed is True` and `assert_exportable()` does not raise.
3. **`rules_run`:** with full inputs (preisspiegel + quotes + unpriced_ids), all 14
   codes are present in `rules_run`; without them, R7/R9/R13 are absent and the rest
   present. Sorted, unique.
4. **Purity:** `plv.model_copy(deep=True)` before and after `run_rulebook` are
   equal; same for tender/preisspiegel/quotes.
5. **Determinism:** two runs with identical inputs (fixed `now`) produce identical
   violation lists (ids excluded or asserted via `rules_run` + codes).
6. **Idempotent ids:** report-level validators run; constructing the report with
   duplicate `violation_id` fails (frozen contract) — the implementation never fabricates ids.

---

## 17. R15–R18 — Waste-Knowledge rules (Wave 3a, Superform) — WARNING/INFO only

Defined in `knowledge_de_at.py`, registered in `rulebook.py` following the
exact R1–R14 pattern (dispatch, `RULEBOOK`, `RULE_CODES`, runner loop). The
frozen `RuleDomain` enum has no WASTE member, so the waste category lives in
the `WASTE_*` code prefix and violations use `RuleDomain.COMPLETENESS`.
Provenance: the module's `SOURCES` constant; curated data tables
(`AVV_CHAPTER_17`, `AVV_WASTE_CODES`, `ALTHOLZ_CATEGORIES`, `DEPONIEKLASSEN`,
`LAGA_M20_CLASSES`). All four rules run on the **tender** positions
(kurztext + langtext, umlaut-normalised keyword matching) and are always
evaluated (no optional inputs).

| # | Code | Severity | Domain | Fires when |
|---|---|---|---|---|
| R15 | `WASTE_LAGA_M20_AVV_CODE_MISSING` | INFO | COMPLETENESS | disposal/disassembly wording (Abbruch, Rückbau, Entsorgung, Demontage, Altholz, Bodenaushub) without an AVV 17 xx xx / chapter token; message hints the plausible AVV chapter |
| R16 | `WASTE_ALTHOLZ_CATEGORY_MISSING` | WARNING | COMPLETENESS | wood-disposal wording (Altholz, Holzabbau, Ausbau von Holz) without an AltholzV category token (A I–A IV, PCB-Altholz, shorthand "A V"); hazardous-wood indicators get the A IV/PCB-Sonderabfall wording |
| R17 | `WASTE_DEPONIEKLASSE_MISSING` | INFO (WARNING if > 100 t) | COMPLETENESS | disposal wording without a Deponieklasse token (DK 0–5 / DK I–III, "Deponieklasse n"); quantities > 100 t (unit t/to) escalate to WARNING |
| R18 | `WASTE_EBV_DISPOSAL_PROOF_REQUIRED` | WARNING | COMPLETENESS | hazardous wording (Sonderabfall, gefährlich, PCB, Asbest, schwermetallbelastet, kohlenwasserstoffbelastet) → EBV Entsorgungsnachweis/Andienung, D10 Sonderabfall-Routing |

**Safety invariant:** no rule above emits KO under any circumstance; the export
gate (`export_blocked`, `assert_exportable`) is unchanged by Wave 3a.

**Statutory note (AltholzV):** the Altholzkategorien are A I–A IV plus
PCB-Altholz as a SEPARATE category (Anhang III AltholzV) — "A V" is the
common industry shorthand for PCB-Altholz and is accepted as a category token
(`ALTHOLZ_CATEGORY_ALIASES`). A IV is regularly hazardous waste (AVV
17 02 04*). In case of doubt, allocation goes to the next-higher category.
Unit tests: `tests/test_compliance_waste_knowledge.py` (DB-free).
