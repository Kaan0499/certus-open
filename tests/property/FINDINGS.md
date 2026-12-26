# WS-S1 Findings — status: ALL FIXED (stress-fix wave)

The five stress-pass engine findings were pinned in `test_invariants.py` as
`@pytest.mark.xfail(strict=True)` canaries. All five have since been FIXED in
the engine; the canaries were converted to ordinary passing regression tests
(no xfail marker remains for A–E). This doc records each finding, its root
cause, the fix, and the regression test that now locks the behaviour.

The engine modules under `domains/construction/` were patched (root cause, not
test); `spec/contracts/` stayed frozen throughout — no contract change was
required for any fix.

---

## FINDING A — T09 exporter drops the Positionsindex (`Idx`) — FIXED

- **Root cause:** `domains/construction/export_onlv/exporter.py`
  serialised `pos.ordinal` into the `Nr` attribute but never wrote the `Idx`
  attribute; the parser reads `Idx` when present, so an indexed position
  `01.01.01.01.01A` re-parsed as `01.01.01.01.01`.
- **Fix:** `_build_position_element` now writes `Idx` when `pos.index` is set
  (exporter.py), restoring symmetric round-trip for indexed positions.
- **Regression:** `test_round_trip_preserves_indexed_positions` (150 examples,
  `min_indexed=1`) — passes, R8 reports zero violations.

## FINDING B — T09 normalises `onlv_version=None` → `"A2063"` — FIXED

- **Root cause:** `exporter.py` wrote a hard-coded `A2063` version when the
  model had none, so re-parse read `"A2063"` while the source had `None` and
  R8 reported `onlv_version mismatch`.
- **Fix:** the version attribute is now written ONLY when declared
  (`if tender.onlv_version: root.set("version", ...)`), preserving `None`
  symmetrically so R8 agrees on both sides.
- **Regression:** `test_round_trip_preserves_absent_version` (150 examples,
  `version=None`) — passes.

## FINDING C — T06 `build_priced_lv` crashes on zero quotes — FIXED

- **Root cause:** with ZERO positions priced, `build_priced_lv` constructed
  `PricedLV(positions=[])`, violating the frozen `min_length=1` and raising a
  raw pydantic `ValidationError` instead of returning an empty result +
  `unpriced_ids`. A no-reply tender surfaced an untyped error in T06.
- **Fix:** the zero-priced branch now builds the empty `PricedLV` WITHOUT
  validation (`PricedLV.model_construct(...)`, `positions=[]`) so T06 returns
  `unpriced_ids` + an empty sentinel; the T07 gate still blocks export via R1.
  No contract change — the sentinel is unvalidated by design, documented in
  `priced_lv.py`.
- **Regression:** `test_zero_coverage_returns_empty_priced_lv` (150 examples)
  — passes (`plv.positions == []`, all numbers unpriced).

## FINDING E — T07 audit summary overflows LedgerEntry.summary (8000 chars) — FIXED

- **Root cause:** `core/orchestration/pipeline.py` `run_compliance_gate`
  embedded the FULL KO violation-ID list (36 chars each) in the HALTED ledger
  summary; at ~227+ KOs the summary exceeded `LedgerEntry.summary`
  `max_length=8000` and the pipeline crashed *writing its own audit trail*.
- **Fix:** the summary now carries bounded per-code counts
  (`HALTED with 250 KO violation(s) (COMPLETENESS_UNPRICED_MANDATORY×250)`);
  the full violation-ID list is spilled into an unbounded `decisions` record.
  The T02 unassigned-positions branch was already bounded; verified at
  2,500 positions in the WS-S3 Monte Carlo (scenarios that crashed now
  complete and audit cleanly).
- **Regression:** `test_t07_ledger_summary_stays_within_schema_budget`
  (drives the real gate + real `_append` with a 250-KO blocked report) —
  passes.

---

## Documented behaviour — NOT a finding

- **Export order:** the T09 exporter writes hierarchy-grouped XML (standard
  A2063 structure), so `parse(export(tender))` returns positions ordered by
  group path, not by input insertion order. Position *identity* (multiset of
  position numbers, field-for-field R8 equivalence) is preserved; strict list
  order is not a pipeline guarantee. See
  `test_round_trip_preserves_every_position_number`.
- **Z prefix:** the frozen contract's `position_number` property Z-prefixes
  Z-Positionen (`Z01.01.01.01.01`); the exporter preserves it for
  Zuschlagspositionen basis references by design (see `exporter.py` comment).
