# Certus - Product Requirements (v0 walking skeleton)

**Certus prices Austrian construction tenders (Leistungsverzeichnis / LV) for SME
general contractors.**

The buyer is a 10-80 person Austrian general contractor whose chief estimator is
the bottleneck. Today they retype an unpriced `.ONLV` into Excel, email
subcontractors for prices, hand-merge the replies into a Preisspiegel, and hope
the arithmetic survives. A missed Eventualposition or a 61-character Kurztext
gets the bid rejected on formality.

Certus automates the mechanical middle of that loop and leaves every commercial
judgement with the human.

---

## 1. Definition of done (the walking skeleton)

> Upload one real unpriced `.ONLV` -> package positions by trade -> dispatch a
> tokenized price request to one supplier from an uploaded list -> ingest that
> supplier's unstructured PDF/Excel reply -> reconcile into a Preisspiegel ->
> schema-validate -> export a clean priced `.ONLV` that round-trips -> behind a
> human-review screen with an audit log.

This is a **thin vertical slice, not a feature set.** One tender, one trade
package, one supplier, one reply, one export. Depth comes after the slice is
end-to-end green.

The skeleton is done when a single integration test (T10) drives that entire
path against a real `.ONLV` fixture and passes.

---

## 2. Scope boundaries for v0

**In scope**

- One real unpriced `.ONLV` file (ÖNORM A 2063 XML).
- Trade packaging into ÖNORM-aligned Gewerke.
- A supplier list uploaded by the GC. No supplier discovery, no marketplace.
- One tokenized outbound price request. The supplier never logs in.
- Ingest of ONE unstructured reply (PDF or Excel).
- Preisspiegel over the quotes actually received.
- Schema + ÖNORM compliance validation with a hard KO gate.
- Export of a priced `.ONLV` that re-parses to an equivalent structure.
- A human-review screen. Nothing exports without a human.
- An append-only audit log covering every machine decision.

**Explicitly out of scope for v0**

- Heavy ML document parsing (docling, layout transformers, OCR stacks). The
  dependency set stays light until the slice is green; see `pyproject.toml`.
- Multi-tender, multi-project, or tenant management.
- Supplier discovery, scoring from external data, or negotiation.
- Historical price databases, cost indices, Kalkulation nach ÖNORM B 2061.
- Bauzeitplan, Nachtragsmanagement, invoicing, Aufmaß.
- Anything that emails a supplier without a human pressing send.

---

## 3. The pipeline

| Task | Stage | In | Out |
|------|-------|----|-----|
| T01 | Parse `.ONLV` | uploaded file | `StructuredTender` |
| T02 | Package by trade | `StructuredTender` | `TradePackageSet` |
| T03 | Supplier list + match | uploaded list | `Supplier`, `SupplierMatch` |
| T04 | Tokenized outreach | `TradePackage` + `Supplier` | `PriceRequest` |
| T05 | Ingest reply | PDF/Excel | `ExtractionResult` -> `SupplierQuote` |
| T06 | Reconcile | `SupplierQuote[]` | `Preisspiegel` -> `PricedLV` |
| T07 | Validate | `PricedLV` | `ComplianceReport` |
| T08 | Export | `PricedLV` | priced `.ONLV` + round-trip proof |
| T09 | Review UI + audit | everything | human decisions + `LedgerEntry[]` |
| T10 | E2E skeleton test | a real `.ONLV` | green test |

---

## 4. Non-negotiable product rules

These are encoded as Pydantic validators in `spec/contracts/`. They are not
style preferences; violating one produces a rejected bid.

### ÖNORM A 2063 structure

1. **Five-level hierarchy.** Hauptgruppe > Obergruppe > Leistungsgruppe >
   Unterleistungsgruppe > Position. Levels 1-4 are `HierarchyNode`; level 5 is
   `Position`. A position under an undeclared group is a validation error.
2. **Kurztext ≤ 60 characters, single line.** Hard reject at 61. Detail belongs
   in `langtext`.
3. **Quantity has exactly 3 decimal places.** More precision is *rejected*, not
   rounded — silently rounding a Menge corrupts a bid. Austrian decimal comma
   (`1.234,567`) is accepted on input and normalised.
4. **Positionsart is a closed set:** Grundposition, Eventualposition,
   Zuschlagsposition, Pauschalposition.
5. **Z-Positionen** (`is_z_position`) are freely formulated items with no
   Leistungsbuch reference. They must carry a `langtext` and render with a `Z`
   prefix.
6. **A Zuschlagsposition must name the position it surcharges.**
7. **A Pauschalposition is quantity `1.000`, unit `PA`.**
8. **Eventualpositionen are quoted but excluded from the Angebotssumme.** They
   are reported as a separate sum.
9. **Money is 2 decimals; Positionspreis = Menge × EP rounded HALF_UP.** One
   rounding rule, defined once, in `priced.line_total`.

### Grounding

10. **Every extracted value carries a confidence in [0,1] and a citation.**
11. **No citation = ungrounded = excluded from downstream use.** Ungrounded
    fields remain visible to the reviewer and in the audit log, but
    `ExtractionResult.grounded()` is the only path into pricing. A price with
    no citation cannot enter a `PricedLV` at all.
12. **Confidence below 0.75 means `NEEDS_REVIEW`**, not silent acceptance.

### Gating

13. **A single KO violation blocks export.** `ComplianceReport.export_blocked`
    is the gate; `assert_exportable()` is the call. A KO cannot be acknowledged
    away — WARNINGs can.
14. **Nothing exports without `PricedLV.approved_by`.** The human is a required
    participant, not a notification.
15. **Round-trip or fail.** An exported `.ONLV` that does not re-parse to an
    equivalent `StructuredTender` is a KO violation in the `ROUNDTRIP` domain.

### Audit

16. **`tasks/ledger.jsonl` is append-only.** Every agent writes at least a
    `started` and a terminal `completed`/`failed` entry. Human overrides are
    logged as `human_override`. No line is ever edited or deleted.

---

## 5. Trust model

- The **supplier never authenticates.** They act through an opaque,
  single-purpose `PriceRequest.token` bound to one (supplier, package) pair.
  The token is the audit anchor for every inbound reply.
- The GC's internal `estimated_value` is never disclosed to a supplier.
- The **human estimator is the final authority** on every price and every
  export. Certus proposes; it never commits.

---

## 6. What "good" looks like at v0 exit

- One real `.ONLV` in, one clean priced `.ONLV` out, round-trip verified.
- Every euro in the export traceable to a supplier document page via a citation.
- Zero KO violations on the exported file.
- A ledger that lets a stranger reconstruct every decision that produced the bid.
- Dependency list still short enough to `pip install` in under a minute.
