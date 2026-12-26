/**
 * Structural TypeScript mirrors of the FROZEN Certus contracts.
 *
 * Source of truth: spec/contracts/*.py (pydantic, v0-contracts). These mirrors
 * exist ONLY so the presentational UI can be typed against the same shapes as
 * the pipeline. No contract behaviour is re-implemented here beyond trivial
 * read helpers; any drift from the pydantic models is a UI bug, never a
 * contract change.
 *
 * Mirrored modules:
 *   - spec/contracts/base.py      -> Citation, Confidence, line_total rules
 *   - spec/contracts/tender.py    -> ItemType
 *   - spec/contracts/priced.py    -> PriceOrigin, PricedPosition, Preisspiegel{Row,Cell}, PricedLV
 *   - spec/contracts/compliance.py-> Severity, RuleDomain, Violation, ComplianceReport
 *   - spec/contracts/ledger.py    -> Role, Event, LedgerEntry
 *   - spec/contracts/supplier.py  -> Supplier (display only)
 */

// ---------------------------------------------------------------------------
// base.py
// ---------------------------------------------------------------------------

export type Confidence = number; // hard bounded 0..1

export interface Citation {
  source_document_id: string;
  page?: number | null; // 1-based page number
  clause?: string | null; // XPath / sheet!cell / OENORM clause anchor
  snippet?: string | null;
  bbox?: [number, number, number, number] | null;
}

/** Mirrors Citation.locator(): "source:page:clause". */
export function citationLocator(c: Citation | null | undefined): string {
  if (!c) return '';
  const parts = [c.source_document_id];
  if (c.page != null) parts.push(`p.${c.page}`);
  if (c.clause) parts.push(c.clause);
  return parts.join(':');
}

/** Mirrors extraction.REVIEW_CONFIDENCE_THRESHOLD (below this -> NEEDS_REVIEW). */
export const REVIEW_CONFIDENCE_THRESHOLD = 0.75;

// ---------------------------------------------------------------------------
// tender.py
// ---------------------------------------------------------------------------

export type ItemType =
  'Grundposition' | 'Eventualposition' | 'Zuschlagsposition' | 'Pauschalposition';

// ---------------------------------------------------------------------------
// priced.py
// ---------------------------------------------------------------------------

export type PriceOrigin = 'supplier_quote' | 'historical' | 'estimate' | 'manual';

export interface PriceComponents {
  lohnanteil?: number | null;
  sonstiges?: number | null;
}

export interface PricedPosition {
  position_number: string;
  kurztext: string;
  quantity: number; // exactly 3dp in the contract
  unit: string;
  item_type: ItemType;
  unit_price: number; // Einheitspreis, 2dp
  components?: PriceComponents | null;
  origin: PriceOrigin;
  source_quote_id?: string | null;
  source_supplier_id?: string | null;
  citation?: Citation | null;
  confidence: Confidence;
  reviewed_by?: string | null;
  notes?: string | null;
}

export interface PricedLV {
  priced_lv_id: string;
  tender_id: string;
  source_document_id: string;
  currency: string;
  created_at: string; // ISO datetime
  positions: PricedPosition[];
  preisspiegel_id?: string | null;
  umsatzsteuer_percent: number;
  nachlass_percent?: number | null;
  approved_by?: string | null;
  approved_at?: string | null;
}

/** Positionspreis = Menge x EP, HALF_UP to the cent (priced.line_total). */
export function lineTotal(quantity: number, unitPrice: number): number {
  const raw = quantity * unitPrice;
  return Math.round((raw + Number.EPSILON) * 100) / 100;
}

export function totalPrice(p: PricedPosition): number {
  return lineTotal(p.quantity, p.unit_price);
}

export function countsTowardTotal(p: PricedPosition): boolean {
  return p.item_type !== 'Eventualposition';
}

/** A SUPPLIER_QUOTE price without a citation can never enter a PricedLV. */
export function hasUsableProvenance(p: PricedPosition): boolean {
  if (p.origin === 'supplier_quote') return Boolean(p.source_quote_id && p.citation);
  return Boolean(p.reviewed_by);
}

export interface PreisspiegelCell {
  supplier_id: string;
  quote_id: string;
  unit_price?: number | null; // null = not quoted
  confidence: Confidence;
  citation?: Citation | null; // null = ungrounded, excluded from selection
  is_outlier: boolean;
  remark?: string | null;
}

export interface PreisspiegelRow {
  position_number: string;
  quantity: number;
  unit: string;
  cells: PreisspiegelCell[];
  selected_supplier_id?: string | null;
  selection_rationale?: string | null;
}

export interface Preisspiegel {
  preisspiegel_id: string;
  tender_id: string;
  package_ids: string[];
  supplier_ids: string[];
  currency: string;
  generated_at: string; // ISO datetime
  rows: PreisspiegelRow[];
  gaps: string[]; // position numbers with no usable quote
}

export function quotedPrices(row: PreisspiegelRow): number[] {
  return row.cells.flatMap((c) => (c.unit_price != null ? [c.unit_price] : []));
}

/**
 * Grounded offers for a row, cheapest first. Only grounded (citation-present)
 * cells are orderable; an ungrounded price must never be selected, so it is
 * excluded here exactly like SupplierQuote.grounded_lines() excludes it.
 */
export function groundedOffersSorted(row: PreisspiegelRow): PreisspiegelCell[] {
  return row.cells
    .filter((c) => c.citation != null && c.unit_price != null)
    .sort((a, b) => (a.unit_price ?? 0) - (b.unit_price ?? 0));
}

export function cheapestGrounded(row: PreisspiegelRow): PreisspiegelCell | undefined {
  return groundedOffersSorted(row)[0];
}

// ---------------------------------------------------------------------------
// compliance.py
// ---------------------------------------------------------------------------

export type Severity = 'KO' | 'WARNING' | 'INFO';

export type RuleDomain =
  'schema' | 'oenorm' | 'completeness' | 'arithmetic' | 'provenance' | 'roundtrip' | 'commercial';

export interface Violation {
  violation_id: string;
  code: string;
  severity: Severity;
  domain: RuleDomain;
  message: string;
  position_number?: string | null;
  field_path?: string | null;
  rule_reference?: string | null;
  observed?: string | null;
  expected?: string | null;
  remediation?: string | null;
  citation?: Citation | null;
  acknowledged_by?: string | null;
}

export function isBlocking(v: Violation): boolean {
  return v.severity === 'KO';
}

export interface ComplianceReport {
  report_id: string;
  tender_id: string;
  subject_id: string;
  subject_type: string;
  checked_at: string; // ISO datetime
  validator_version?: string | null;
  rules_run: string[];
  violations: Violation[];
}

export function koViolations(report: ComplianceReport): Violation[] {
  return report.violations.filter((v) => v.severity === 'KO');
}

export function reportWarnings(report: ComplianceReport): Violation[] {
  return report.violations.filter((v) => v.severity === 'WARNING');
}

export function exportBlocked(report: ComplianceReport): boolean {
  return report.violations.some(isBlocking);
}

export function reportSummary(report: ComplianceReport): {
  KO: number;
  WARNING: number;
  INFO: number;
} {
  return {
    KO: report.violations.filter((v) => v.severity === 'KO').length,
    WARNING: report.violations.filter((v) => v.severity === 'WARNING').length,
    INFO: report.violations.filter((v) => v.severity === 'INFO').length,
  };
}

/** API.md: ComplianceReport.passed — not export_blocked. */
export function reportPassed(report: ComplianceReport): boolean {
  return !exportBlocked(report);
}

/** API.md: ComplianceReport.by_severity(sev) → list[Violation]. */
export function violationsBySeverity(report: ComplianceReport, severity: Severity): Violation[] {
  return report.violations.filter((v) => v.severity === severity);
}

/** API.md: ComplianceReport.unacknowledged_warnings → list[Violation]. */
export function unacknowledgedWarnings(report: ComplianceReport): Violation[] {
  return report.violations.filter((v) => v.severity === 'WARNING' && !v.acknowledged_by);
}

/**
 * API.md: ComplianceReport.assert_exportable() — raises if any KO.
 * In TS, returns false if blocked (no throw, presentational).
 */
export function assertExportable(report: ComplianceReport): boolean {
  return !exportBlocked(report);
}

/** API.md: Preisspiegel.coverage → share of rows with selected price [0,1]. */
export function preisspiegelCoverage(ps: Preisspiegel): number {
  if (ps.rows.length === 0) return 0;
  const withSelection = ps.rows.filter(
    (r) => r.selected_supplier_id != null && cheapestGrounded(r) != null,
  ).length;
  return withSelection / ps.rows.length;
}

// ---------------------------------------------------------------------------
// ledger.py
// ---------------------------------------------------------------------------

export type Role = 'architect' | 'worker' | 'reviewer' | 'integrator' | 'human';

export type Event =
  | 'started'
  | 'progress'
  | 'decision'
  | 'blocked'
  | 'handoff'
  | 'review_requested'
  | 'review_passed'
  | 'review_failed'
  | 'completed'
  | 'failed'
  | 'escalated'
  | 'human_override';

export interface LedgerEntry {
  id: string;
  ts: string; // ISO datetime
  task_id: string;
  agent_id: string;
  model: string;
  role: Role;
  event: Event;
  summary: string;
  decisions: string[];
  artifacts: string[];
  errors: string[];
  next_actions: string[];
  confidence: Confidence;
  citations: string[];
  duration_ms?: number | null;
  parent_entry_id?: string | null;
}

// ---------------------------------------------------------------------------
// supplier.py (display-only mirror)
// ---------------------------------------------------------------------------

export interface Supplier {
  supplier_id: string;
  name: string;
  source?: string | null;
  email?: string | null;
  contact_person?: string | null;
  phone?: string | null;
  uid_number?: string | null;
  firmenbuchnummer?: string | null;
  trades?: string[];
  postal_code?: string | null;
  city?: string | null;
  country?: string;
  languages?: string[];
  active?: boolean;
  notes?: string | null;
}

/** API.md: Supplier.is_contactable → active and email. */
export function isContactable(s: Supplier): boolean {
  return s.active !== false && Boolean(s.email);
}
