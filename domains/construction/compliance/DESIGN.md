# T07 — Compliance Rulebook: DESIGN

**Task:** `T07` — Validate the PricedLV against schema and ÖNORM rules.
**Status:** DESIGN ONLY — this file is the spec; the implementation implements.
**Home:** `domains/construction/compliance/` (branch `agent/atlas`).

The rule catalog itself lives in **`rules.md`** (same folder). This file explains the
architecture, the paranoid principle, the input contract, the round-trip predicate,
the domain-confirmation list and the acceptance-criteria trace. `rules.md` is the
authority on each rule; `DESIGN.md` is the authority on how they run.

---

## 1. Purpose and scope

T07 decides **whether an export may happen at all**. It has no authority to fix
data (dag.yaml T07). Its only output is a `ComplianceReport`:

- A single `Severity.KO` violation ⇒ `report.export_blocked is True` ⇒
  `report.assert_exportable()` raises ⇒ nothing exports. A KO **cannot** be
  acknowledged away — the frozen contract rejects `acknowledged_by` on a KO at
  construction (`spec/contracts/compliance.py`).
- `Severity.WARNING` ⇒ the human must look; export may proceed after acknowledgement.
- `Severity.INFO` ⇒ informational only.
- `rules_run` must list **every** rule code evaluated, including the ones that passed.

The module is **pure**: `PricedLV`, `StructuredTender` and any context inputs are
read-only. No rule mutates them (dag AC). Deterministic: no LLM call, no I/O,
no clock dependency except the one explicitly admitted rule (R13, Bindefrist expiry).

## 2. Input contract

One public entry point (implemented in `rulebook.py`, re-exported from
`domains/construction/compliance/__init__.py`):

```python
from spec.contracts.compliance import ComplianceReport
from spec.contracts.priced import PricedLV, Preisspiegel
from spec.contracts.supplier import SupplierQuote
from spec.contracts.tender import StructuredTender


def run_rulebook(
    plv: PricedLV,
    *,
    tender: StructuredTender,
    unpriced_ids: list[str] | None = None,
    preisspiegel: Preisspiegel | None = None,
    quotes: list[SupplierQuote] | None = None,
) -> ComplianceReport: ...
```

| Argument | Required? | Why |
|---|---|---|
| `plv` | yes | The artifact being judged. `subject_id=plv.priced_lv_id`, `subject_type="PricedLV"`, `tender_id=plv.tender_id`. |
| `tender` | yes | The source-of-truth `StructuredTender` (T01). Gives the full position list — the PricedLV only contains *priced* positions, so **unpriced positions are invisible without the tender**. |
| `unpriced_ids` | no | Position numbers with no usable quote, as returned by `reconcile.build_priced_lv()`. T06's ledger note to T07: `PricedLV.unpriced_ids` is **not** on the frozen contract — take the builder's return value. If omitted, computed as `tender.position_numbers - plv.position_numbers`. |
| `preisspiegel` | no | Peer-spread data for outlier (R9) and price-deviation (R7) rules. Rules needing it are skipped — and absent from `rules_run` — when it is `None`. |
| `quotes` | no | Source quotes for Bindefrist (R13) and quote-deviation (R7 fallback). Same skip semantics. |

A second, smaller entry point serves T08's round-trip proof:

```python
def compare_round_trip(source: StructuredTender, reparsed: StructuredTender) -> list[Violation]: ...
```

It returns the `ROUNDTRIP`-domain KO violations (rule **R8**) for T08 to attach to its
own `ComplianceReport(subject_type="onlv_export", ...)`. T08 owns the export/re-parse
step; T07 owns the equivalence predicate.

## 3. The PARANOID PRINCIPLE

> **Zero missed KO cases.** Optimise for no false negatives — a violation that
> should block an export must never be missed — even at the cost of extra WARNINGs.
> A KO cannot be acknowledged away, so a missed KO is not a nuisance: it is a
> wrong bid shipped.

Consequences, in priority order:

1. **The rule fires unless the invariant is *provably* satisfied.** Any position in
   the mandatory set without a price ⇒ KO (R1). Any deviation from the reconciled
   price ⇒ KO (R7). Any structural inequality in a round-trip ⇒ KO (R8).
2. **Backstop rules are first-class rules.** Several invariants are already enforced
   by the frozen contracts at construction time (Kurztext ≤ 60, Quantity exactly 3dp,
   Z-Position ⇒ langtext, SUPPLIER_QUOTE ⇒ citation). A contract-valid PricedLV can
   never violate them — yet the rules still run, every time, and are recorded in
   `rules_run`. They exist to catch the **bypass paths** that validation cannot see:
   `PydanticModel.model_construct()` (skips validators), future non-pydantic data
   paths (UI JSON import, T08's XML writer reading from dicts instead of models),
   and downstream agents hand-building objects. **Do not "optimise them away" as
   dead code** — the adversarial test matrix (§8) proves each one fires when it must.
3. **Doubt resolves upward, not downward.** When a rule's precondition cannot be
   established (e.g. no Preisspiegel available for R9), the rule either skips with a
   documented absence from `rules_run`, or the invariant it guards is already covered
   by a KO — never does T07 downgrade a KO to a WARNING.
4. **Extra WARNINGs are the accepted cost.** A backstop that fires on a bypassed
   structure is a WARNING (R10) where the KO pair already exists (R2); over-flagging
   is fine, under-flagging is a bug.

## 4. Rulebook architecture

- `rulebook.py` contains: the rule catalog (one pure function per rule returning
  `list[Violation]`), a `RULEBOOK` registry (code → spec pointer in `rules.md`),
  the runner, and the two public entry points.
- The runner executes the catalog in a fixed order, collecting violations and the
  codes of every rule evaluated (pass or fail) into `report.rules_run`.
- **`rules_run` semantics (frozen decision):** a rule that is *evaluated* contributes
  its code, whether it fired or not. A rule whose inputs are absent (no
  `preisspiegel`, no `quotes`) is **not evaluated** and its code is **not** in
  `rules_run` — the report is still `passed`, but an auditor can see the check did
  not run. This is the paranoid compromise: the gate is never weakened, but the
  audit trail never pretends a check happened.
- **Report construction:** `report_id`, `checked_at` come from the contract
  factories; `validator_version="t07-1.0"`; `rules_run` sorted for stable output.
- **No mutation:** every rule takes models and returns violations. Nothing is
  written. No rule touches `PricedLV` fields (`validate_assignment=True` would
  reject it anyway — the design never needs it).

## 5. Rule catalogue — summary

Full specs, unit-test specs and adversarial cases: **`rules.md`**.

| Code | Severity | Domain | Fires when | Backstop? |
|---|---|---|---|---|
| R1 `COMPLETENESS_UNPRICED_MANDATORY` | **KO** | COMPLETENESS | mandatory position (not Eventual) has no Einheitspreis | — |
| R2 `COMPLETENESS_UNKNOWN_POSITION` | **KO** | COMPLETENESS | PricedLV position number not in tender | — |
| R3 `OENORM_KURZTEXT_TOO_LONG` | **KO** | OENORM | kurztext > 60 chars | yes (contract enforces) |
| R4 `OENORM_QUANTITY_SCALE` | **KO** | OENORM | quantity not exactly 3 decimal places | yes (contract enforces) |
| R5 `OENORM_Z_POSITION_MISSING_LANGTEXT` | **KO** | OENORM | Z-Position without non-blank langtext | yes (contract enforces) |
| R6 `PROVENANCE_MISSING_CITATION` | **KO** | PROVENANCE | SUPPLIER_QUOTE price without citation / source_quote_id | yes (contract enforces) |
| R7 `ARITHMETIC_QUOTE_DEVIATION` | **KO** | ARITHMETIC | PricedLV price ≠ reconciled selection / source quote | — |
| R8 `ROUNDTRIP_PARSE` | **KO** | ROUNDTRIP | exported artifact fails equivalence predicate | — |
| R9 `COMMERCIAL_UNIT_PRICE_OUTLIER` | WARNING | COMMERCIAL | selected price is outlier vs peer spread | — |
| R10 `OENORM_Z_FLAG_STATE_SUSPECT` | WARNING | OENORM | Z-prefixed number whose tender position is not Z-flagged | yes (construction makes it impossible) |
| R11 `PROVENANCE_LOW_CONFIDENCE` | WARNING | PROVENANCE | confidence < 0.75 and unreviewed | — |
| R12 `OENORM_UNIT_MISMATCH` | WARNING | OENORM | PricedLV unit ≠ LV unit for same position | yes (T06 copies unit) |
| R13 `COMMERCIAL_BINDE_FRIST_EXPIRED` | WARNING | COMMERCIAL | a quote's Bindefrist has passed | — |
| R14 `COMPLETENESS_UNPRICED_EVENTUAL` | INFO | COMPLETENESS | Eventualposition unpriced (optional by definition) | — |

8 KO + 5 WARNING + 1 INFO. Every dag.yaml T07 acceptance criterion maps to rules
(§10). Note R14 is deliberately **INFO, not WARNING**: an unpriced Eventualposition
is normal ÖNORM practice — a WARNING would drown real signals (paranoid principle
§3.4: over-flagging is accepted, *noise* is not).

Wave 3a (Superform) added waste-knowledge rules **R15–R18** (EBV / AltholzV /
DepV / LAGA-AVV, WARNING/INFO only — never KO; gate unchanged). Spec: `rules.md`
§17; implementation: `knowledge_de_at.py`. The counts above refer to the T07
core catalog R1–R14.

## 6. Round-trip equivalence predicate (R8)

`compare_round_trip(source, reparsed)` compares two `StructuredTender`s and returns
KO violations for every inequality. Equivalent means **all** of:

1. Same set of `position_number`s (exact, Z-prefix included).
2. Per position, equal: `kurztext`, `quantity`, `unit`, `item_type`, `is_z_position`.
3. `langtext` present on every Z-Position of both sides (the contract requires it;
   equivalence checks presence too).
4. Same `onlv_version`.
5. Same hierarchy: the set of group paths (`Position.group_path`) is equal.

**Price survival is deliberately NOT part of this function** — `StructuredTender`
is the *unpriced* contract type (T01 emits `price_status=UNPRICED`; `Position` has
no price field). T08 writes prices into the exported .ONLV and must prove they
survive *to the cent* by reading the price elements back from its own output XML
(raw parse) and comparing against the `PricedLV` (unit_price and line_total per
position). Any mismatch emits the **same** KO code `ROUNDTRIP_PARSE` on T08's
`onlv_export` report. The predicate here covers structure; T08's own parse covers
money. Both are mandatory (PRD rule 15; dag T08 AC).

## 7. DOMAIN-CONFIRMATION LIST — feeds human domain review (T00v), gates T07 TRUST

The rules marked **[CONFIRM]** in `rules.md` encode **domain convention, not the
standard**. Each one must be checked against a real .ONLV and the human domain
review before T07's output is trusted (this list is the T00v gate input):

| # | Item | Where it bites | Risk if wrong |
|---|---|---|---|
| C1 | **Pauschalposition unit token:** contract uses `PA` (`PAUSCHAL_UNIT`). Real files may write `Psch`, `Psch.` or `pauschal`. | R1 (mandatory pricing), R12 (unit match), parser. | Real lump-sum positions mis-parsed or mis-flagged. |
| C2 | **Z-Position numbering:** design assumes `Z` prefix on the **full dotted path** (`Z02.01.01.01.02`), per `Position.position_number`. Real files may number Z-Positionen differently (per-level index, suffix letters, `ZPos` attr variants). | R2/R10 (number identity), R8 (equivalence), supplier quoting. | A real LV's Z-Positionen never match; every round-trip fails. **Highest-risk item.** |
| C3 | **`ZPos` attribute values** the parser accepts (`1`, `true`, `True`, `TRUE`). | R5/R10/R8. | Real files using other markers silently lose the Z flag. |
| C4 | **Kurztext hard cap of 60 chars** (incl. group titles truncated to 60). | R3 backstop. | Real files with >60-char Kurztext exist ⇒ T01 already rejects them (KO-grade finding by design) — confirm that policy is correct. |
| C5 | **Quantity exactly 3 decimal places** in real files. Some tools emit 2dp Mengen. | R4 backstop; T01 parse. | If real files are 2dp, the frozen `Quantity` type rejects them — that is an escalation, not a T07 patch. |
| C6 | **Mandatory-price set = everything except Eventualpositionen** (Grund-, Zuschlag-, Pauschal-, Z-Positionen all required). | R1. | If, say, Zuschlagspositionen may be unpriced in practice, R1 over-blocks. |
| C7 | **Unpriced Eventualposition = INFO, not WARNING.** | R14. | Confirms the noise-vs-signal call. |
| C8 | **BVergG clause citations (verbatim-verified 2026-08-01, RIS).** R1 cites `BVergG 2018 §127 Abs 1 Z 4` (Inhalt der Angebote: Preise je Position; Erläuterungspflicht bei fehlendem Preis) plus `§141 Abs 1 Z 7` (Ausscheiden unvollständiger/unbehebbarer Angebote) — R1's zero-exception KO is a stricter Certus house rule, not a literal statutory mandate. R9 cites `§137` (price-examination duty, VERIFIED). R13 cites `§131` (Zuschlagsfrist) + `§127 Abs 2` (Angebotsbindungserklärung) — §137 has no connection to Bindefrist. | R1/R9/R13 `rule_reference` strings. | None — corrected per research/statute_verification/bvergg_verification.md. |
| C9 | **Outlier factor > 2× median** (T06's heuristic, re-used by R9). | R9. | Too-hot or too-cold flagging; confirm with real price spreads. |
| C10 | **Z-Position langtext is a single string** (fixture carries one German `<Langtext>`, no language attribute). If the standard demands multi-language versions (e.g. ÖNORM A 2063-2 text requirements), the frozen `Position.langtext: Optional[str]` cannot express it — that is an architect escalation, not a T07 rule. | R5. | Missing language versions of freely formulated scopes. |
| C11 | **Bindefrist "expired" semantics:** `valid_until` compared against UTC now, date-level or instant-level? | R13. | Boundary false-positives/negatives on the day of expiry. |
| C12 | **`len()` counts Unicode code points** for the 60-char cap (matches contract `Kurztext` behaviour). | R3. | Confirms character-counting convention. |

## 8. Adversarial test matrix (malformed inputs per KO rule)

Each row is a test that **must fire its rule** on bypass-constructed inputs. The
backstop rules are only reachable through `model_construct()` (or future
non-pydantic paths), so the matrix deliberately bypasses validators to prove the
rule, not the contract, is the last line of defence.

| Rule | Malformed input | Expected |
|---|---|---|
| R1 | Tender with unpriced Grundposition (in `unpriced_ids`, absent from plv) | 1 KO, `export_blocked=True`, `assert_exportable()` raises |
| R1 | Unpriced Pauschalposition; unpriced Zuschlagsposition | KO each |
| R1 | Unpriced Eventualposition | **no** KO; INFO R14 |
| R1 | Everything priced | no violation; code still in `rules_run` |
| R2 | plv contains invented number `99.99.99.99.99` | 1 KO |
| R2 | plv contains `Z02.01.01.01.02` while tender only has bare `02.01.01.01.02` | 1 KO (identity corrupted) |
| R3 | `PricedPosition.model_construct` with 61-char kurztext | 1 KO |
| R3 | 60-char kurztext (incl. 60 emoji code points) | pass |
| R4 | `model_construct` quantity `12.5` (1dp) | 1 KO |
| R4 | `model_construct` quantity `12.5001` (4dp) | 1 KO |
| R4 | quantity `12.500`; quantity `0.000` | pass |
| R5 | `model_construct` tender position `is_z_position=True`, `langtext=None` | 1 KO |
| R5 | `langtext="   "` (whitespace) | 1 KO |
| R5 | valid langtext; non-Z position with `langtext=None` | pass |
| R6 | `model_construct` SUPPLIER_QUOTE position, `citation=None` | 1 KO |
| R6 | SUPPLIER_QUOTE, citation present, `source_quote_id=None` | 1 KO (same code, field_path differs) |
| R6 | HISTORICAL origin without citation | pass (rule not applicable) |
| R7 | plv price 2250.00 vs selected cell 2200.00 | 1 KO |
| R7 | plv price == selected cell | pass |
| R7 | no preisspiegel, no quotes | not evaluated; absent from `rules_run` |
| R8 | reparsed missing one position | 1 KO |
| R8 | quantity 12.500 vs 12.600 | 1 KO |
| R8 | unit m2 vs m3 | 1 KO |
| R8 | kurztext changed | 1 KO |
| R8 | `onlv_version` differs | 1 KO |
| R8 | Z flag dropped in reparse (`Z…` became bare) | 1 KO |
| R8 | identical structures | no violations |

Warning-rule matrix (R9–R13) and the full per-rule unit-test specs: `rules.md`.

## 9. Implementation instructions — MASON

Build, in this order (all inside `file_scope`):

1. `domains/construction/compliance/rulebook.py` — the catalog (rules R1–R14 as pure
   functions per `rules.md` §2–§15), the `RULEBOOK` registry, the runner, and
   `run_rulebook` + `compare_round_trip` per §2 above.
2. `domains/construction/compliance/__init__.py` — re-export `run_rulebook`,
   `compare_round_trip`, `RULEBOOK`, `RULE_CODES`. Keep the `"T07: PricedLV ->
   ComplianceReport."` docstring line (update it to describe the rulebook).
3. `tests/test_t07_compliance.py` — one test class per rule (or grouped), mapping
   1:1 to `rules.md` "unit-test spec" and §8 adversarial rows. Use
   `PricedPosition.model_construct(...)` where the matrix says so; the tests must
   never edit the frozen contracts, never mutate a `PricedLV`, and must assert
   `rules_run` content, not just violations.
4. Import conventions (frozen): `from spec.contracts.compliance import
   ComplianceReport, RuleDomain, Severity, Violation`,
   `from spec.contracts.priced import PricedLV, PricedPosition, Preisspiegel,
   PreisspiegelCell, PreisspiegelRow`,
   `from spec.contracts.tender import Position, StructuredTender`,
   `from spec.contracts.base import REVIEW_CONFIDENCE_THRESHOLD, KURZTEXT_MAX_LEN,
   PAUSCHAL_UNIT` — note `REVIEW_CONFIDENCE_THRESHOLD` lives in `extraction.py`,
   verify from `spec/contracts/API.md`.
5. Determinism: no clock except R13 (`valid_until < utc_now`); pass `now` in for
   tests (inject `now: datetime | None = None` into `run_rulebook`).
6. Do **not** touch `spec/**`, `tasks/dag.yaml`, `tasks/ledger.jsonl` (except your
   own entries), `pyproject.toml`, or any other domain module.
7. Before `completed`: `python -m pytest -q` green for the whole repo; `rules_run`
   populated on every report; no rule mutates input models (assert via
   `model_copy()` before/after in tests).

**BOLT** — independent test pass: write `tests/independent/test_t07_independent.py`
from `rules.md` only (never from the implementation's code): the §8 matrix plus property-style
checks (random 60-char kurztexts, random 3dp quantities, Z-prefix permutations)
against `run_rulebook`'s public API.

**T00v / HUMAN** — review §7. T07 TRUST is gated on C1–C12.

**T08 (forge)** — call `compare_round_trip(source, reparsed)` after your re-parse;
attach the returned violations to an `onlv_export` report and add your own
price-survival check (parse prices back from the exported XML, compare to the
PricedLV to the cent) emitting the same `ROUNDTRIP_PARSE` code. Never write output
before `report.assert_exportable()`.

## 10. Acceptance-criteria trace (dag.yaml T07 → rules → tests)

| dag.yaml AC (T07) | Rule(s) | Where proven |
|---|---|---|
| "Emits KO for: unpriced position" | R1 (+R14 INFO for Eventual) | rules.md §2 |
| "… Kurztext > 60 chars" | R3 | rules.md §4 |
| "… quantity scale breach" | R4 | rules.md §5 |
| "… missing citation on a quoted price" | R6 | rules.md §7 |
| "… arithmetic mismatch" | R7 (+R8 structural equivalence) | rules.md §8 |
| "Emits WARNING for: price outliers" | R9 | rules.md §10 |
| "… expired Bindefrist" | R13 | rules.md §14 |
| "… unit mismatch against the LV" | R12 | rules.md §13 |
| "`rules_run` lists every rule code evaluated, including passes" | runner (§4) | §4 + test spec |
| "Any KO ⇒ `export_blocked` True and `assert_exportable()` raises" | all KO rules | test_contracts.py already proves the gate; each KO test asserts it |
| "A report with only WARNING/INFO passes" | R9–R14 | §16 test spec |
| "No rule mutates the PricedLV" | architecture (§4) | copy-before/after tests |
| Round-trip mismatch = KO in ROUNDTRIP, output discarded (dag T08) | R8 | §9 test spec |

## 11. Files

- `domains/construction/compliance/DESIGN.md` — this file.
- `domains/construction/compliance/rules.md` — the rule catalog (authoritative per-rule spec).
- `domains/construction/compliance/__init__.py` — existing skeleton; the implementation re-exports (T07 scope).
- `domains/construction/compliance/rulebook.py` — the implementation's implementation.
- `tests/test_t07_compliance.py` — the implementation's tests (T07 scope).
- `tests/independent/test_t07_independent.py` — the independent pass (test scope).
