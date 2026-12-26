/**
 * Certus backend API — wire types.
 *
 * Source of truth: spec/contracts/API.md (frozen pydantic contracts) and
 * app/api/main.py (the real FastAPI surface). Any drift from the server's
 * model_dump() JSON is a UI bug, never a contract change.
 *
 * The pricing/vault surface follows docs/openapi.json.
 *
 * Auth, supplier CRUD and outreach contracts mirror the live backend
 * (app/api/routes_auth.py, routes_suppliers.py, routes_outreach.py); the
 * screens still render honest German error states on ApiError.
 */

import type { ComplianceReport, PricedLV, Preisspiegel, Supplier } from '@/types/contracts';

// ---------------------------------------------------------------------------
// Upload (POST /api/v1/tenders/upload)
// ---------------------------------------------------------------------------

export interface TenderUploadResult {
  pipeline_id: string;
  stage: PipelineStageValue;
  tender_id: string;
  source_document_id: string;
  title: string;
  auftraggeber?: string | null;
  position_count: number;
  trade_package_count: number | null;
  price_status: 'UNPRICED' | 'PRICED';
  onlv_version?: string | null;
}

// ---------------------------------------------------------------------------
// Pipeline (core/orchestration/pipeline.py PipelineStage)
// ---------------------------------------------------------------------------

export type PipelineStageValue =
  | 'created'
  | 'ingested'
  | 'packaged'
  | 'matched'
  | 'dispatched'
  | 'replies_ingested'
  | 'reconciled'
  | 'compliance_checked'
  | 'human_confirmed'
  | 'exported'
  | 'halted';

export interface PipelineStatusResponse {
  pipeline_id: string;
  stage: PipelineStageValue;
  halted: boolean;
  position_count: number;
  package_count: number | null;
  request_count: number;
  request_ids: string[];
  quote_count: number;
  priced_position_count: number | null;
  unpriced_count: number | null;
  /** Unpriced positions fillable from the vault — nonzero only in stage "reconciled". */
  vault_fill_available?: number;
  export_blocked: boolean | null;
  export_ready: boolean;
  report: ComplianceReport | null;
  ko_violation_codes: string[];
  warnings: string[];
}

export interface RunReplyInput {
  request_id: string;
  text_export: string;
}

export interface RunPipelineRequest {
  suppliers?: Supplier[];
  replies?: RunReplyInput[];
}

export interface RunPipelineRequest {
  suppliers?: Supplier[];
  replies?: RunReplyInput[];
  /**
   * Run the compliance gate right after reconcile (default true on the
   * server). With `gate: false` the run pauses at stage "reconciled" so the
   * review flow can fill unpriced positions from the vault first.
   */
  gate?: boolean;
}

export interface ApproveRequest {
  reviewer: string;
}

/** Body of POST /pipelines/{id}/vault-fills (reviewer = auth email server-side). */
export interface VaultFillsRequest {
  /** Dev-mode fallback only: ignored when the request is authenticated. */
  reviewer?: string | null;
}

/** Response of POST /pipelines/{id}/vault-fills. */
export interface VaultFillsResult {
  filled: string[];
  remaining_unpriced: string[];
}

export interface PricedLVResponse {
  priced_lv: PricedLV;
  unpriced_ids: string[];
}

// ---------------------------------------------------------------------------
// Review / Preisspiegel (UI contract, GET /api/v1/tenders/{id}/…)
// ---------------------------------------------------------------------------

export interface UngroundedOffer {
  position_number: string;
  supplier_id: string;
  quote_id: string;
  unit_price: number;
  confidence: number;
  reason: string;
  /** Quote line restatement, falling back to the LV position; null = neither side states it. */
  quantity: number | null;
  unit: string | null;
  /** unit_price x quantity, HALF_UP to the cent; null when no quantity exists. */
  total: number | null;
}

export interface ReviewBundle {
  priced_lv: PricedLV;
  report: ComplianceReport;
  ungrounded_offers: UngroundedOffer[];
  suppliers: Supplier[];
  /** position_number -> langtext for every priced position carrying one. */
  positions_text: Record<string, string>;
}

// ---------------------------------------------------------------------------
// Position review actions (pilot): backend app/api/routes_positions.py
// (POST/DELETE /tenders/{id}/positions/{nr}/override,
//  GET/POST /tenders/{id}/positions/{nr}/comments). Position numbers may
// contain dots/slashes; always encodeURIComponent them.
// ---------------------------------------------------------------------------

/** Body of POST /tenders/{id}/positions/{nr}/override. */
export interface PositionOverrideRequest {
  unit_price: number;
  note?: string;
}

/** Response of POST /tenders/{id}/positions/{nr}/override. */
export interface PositionOverrideResponse {
  ok: boolean;
  override_id: string;
  /** Position numbers the apply touched (ALL active overrides re-apply). */
  applied: string[];
  unit_price: string;
  reviewed_by: string;
}

/** Response of DELETE /tenders/{id}/positions/{nr}/override. */
export interface PositionOverrideDeleteResponse {
  ok: boolean;
  override_id: string;
}

/** Body of POST /tenders/{id}/positions/{nr}/comments (1..2000 chars). */
export interface PositionCommentRequest {
  body: string;
}

/** Response of POST /tenders/{id}/positions/{nr}/comments. */
export interface PositionCommentResponse {
  ok: boolean;
  comment_id: string;
  author: string;
  created_at: string;
}

/** One comment of a per-position thread. */
export interface PositionCommentOut {
  id: string;
  position_number: string;
  body: string;
  author: string;
  created_at: string;
}

/** Response of GET /tenders/{id}/positions/{nr}/comments (oldest first). */
export interface PositionCommentsResponse {
  comments: PositionCommentOut[];
}

export interface PreisspiegelBundle {
  preisspiegel: Preisspiegel;
  suppliers: Supplier[];
}

export interface ExportRequest {
  approved_by: string;
  approved_at: string;
}

export interface ExportResult {
  filename: string;
  content: string;
  report: ComplianceReport;
}

// ---------------------------------------------------------------------------
// Feature flags — GET /api/v1/features (app/api/routes_features.py)
// ---------------------------------------------------------------------------

/** One effective flag for THIS viewer (org-scoped when authenticated). */
export interface FeatureFlagState {
  enabled: boolean;
  description?: string;
}

/** GET /features — self-describing flag map; unknown flag names are absent. */
export interface FeaturesResponse {
  flags: Record<string, FeatureFlagState>;
  /** True when the whole instance runs in demo mode (CERTUS_DEMO_MODE=1). */
  demo_mode?: boolean;
}

// ---------------------------------------------------------------------------
// Supplier management — backend: app/api/routes_suppliers.py
// (GET/POST /api/v1/suppliers, PUT/DELETE /api/v1/suppliers/{id});
// wire shapes mirror spec/contracts/supplier.py.
// ---------------------------------------------------------------------------

export interface SuppliersListResponse {
  suppliers: Supplier[];
}

export type SupplierInput = Omit<Supplier, 'supplier_id' | 'source'> & {
  source?: Supplier['source'];
};

// ---------------------------------------------------------------------------
// Outreach — backend: app/api/routes_outreach.py
// (GET /api/v1/outreach, GET /api/v1/pipelines/{id}/requests,
// POST /api/v1/requests/{id}/remind); mirrors spec/contracts/supplier.py
// PriceRequest/RequestStatus.
// ---------------------------------------------------------------------------

// Mirrors spec/contracts/supplier.py RequestStatus — the API enum values are
// LOWERCASE (draft/sent/...). The UI previously typed these UPPERCASE, which
// never matched the wire format and crashed StatusChip destructuring.
export type RequestStatusValue =
  'draft' | 'sent' | 'opened' | 'responded' | 'declined' | 'expired' | 'failed';

export interface PriceRequestView {
  request_id: string;
  tender_id: string;
  package_id: string;
  supplier_id: string;
  channel: string;
  status: RequestStatusValue;
  created_at: string;
  sent_at: string | null;
  due_at: string | null;
  subject: string | null;
  body_preview: string | null;
  disclosed_positions: string[];
}

export interface OutreachOverviewResponse {
  requests: PriceRequestView[];
}

// ---------------------------------------------------------------------------
// Auth — backend: app/api/routes_auth.py
// (POST /api/v1/auth/register, POST /api/v1/auth/login, GET /api/v1/auth/me,
// POST /api/v1/auth/logout).
// ---------------------------------------------------------------------------

export interface AuthLoginRequest {
  email: string;
  password: string;
}

export interface AuthRegisterRequest {
  name: string;
  email: string;
  password: string;
}

export interface AuthUser {
  id: string;
  name: string;
  email: string;
  /** "admin" | "reviewer" | "estimator" (routes_auth.py; mirror as string). */
  role: string;
}

export interface AuthSession {
  user: AuthUser;
}

// ---------------------------------------------------------------------------
// OSINT Intelligence (GET /api/v1/intelligence/competitors)
// ---------------------------------------------------------------------------

/**
 * One ranked competitor for a tender (mirror of the FastAPI Competitor model
 * in app/api/routes_intelligence.py). relevance_score: 2 points per exact
 * CPV overlap, 1 per 4-digit prefix overlap, +2 when active in the tender's
 * region, +1 when the average contract value falls inside the value band,
 * +2 when the contractor won something in the last 12 months, +1 when they
 * won at least twice in that window, and +1..+4 by their share of the
 * segment's award volume (see core/osint/queries.competitors_for_tender).
 * The bidding-strength signals are exposed so the UI can explain the rank.
 */
export interface Competitor {
  entity_id: string;
  name: string;
  relevance_score: number;
  total_awards: number;
  total_award_value: number | null;
  avg_contract_value: number | null;
  active_regions: string[];
  active_cpv_codes: string[];
  is_active: boolean;
  last_award_date: string | null;
  /** Wins in the last 12 months (recency signal behind the score). */
  awards_last_12m: number;
  /** Share (0..1) of the segment's award volume over the last 24 months. */
  segment_share: number | null;
}

/** Query params for GET /api/v1/intelligence/competitors. */
export interface CompetitorsQuery {
  cpv_codes: string[];
  region?: string | null;
  value_min?: number | null;
  value_max?: number | null;
  limit?: number;
}

/**
 * Austrian NUTS-2 codes → state names (mirrors
 * core/osint/market_intel.AUSTRIAN_STATES, so the UI can label regions).
 */
export const AUSTRIAN_STATES: Record<string, string> = {
  AT11: 'Burgenland',
  AT12: 'Niederösterreich',
  AT13: 'Wien',
  AT21: 'Kärnten',
  AT22: 'Steiermark',
  AT31: 'Oberösterreich',
  AT32: 'Salzburg',
  AT33: 'Tirol',
  AT34: 'Vorarlberg',
};

/** NUTS-2 code → state name, else the raw code (unknown codes stay visible). */
export function austrianStateName(nuts: string): string {
  return AUSTRIAN_STATES[nuts] ?? nuts;
}

// ---------------------------------------------------------------------------
// OSINT Awards (GET /api/v1/intelligence/awards)
// ---------------------------------------------------------------------------

/**
 * One award record (mirror of the FastAPI AwardOut model in
 * app/api/routes_intelligence.py) — who won what, when, at what value.
 */
export interface AwardRecordView {
  notice_id: string | null;
  tender_title: string;
  winner_entity_id: string | null;
  winner_name: string | null;
  authority_name: string | null;
  award_value: number | null;
  currency: string;
  award_date: string;
  region: string | null;
  procedure_type: string | null;
  source: string;
  source_url: string;
}

/** Query params for GET /api/v1/intelligence/awards. */
export interface AwardsQuery {
  winner_name?: string | null;
  cpv_code?: string | null;
  region?: string | null;
  date_from?: string | null;
  date_to?: string | null;
  limit?: number;
  offset?: number;
}

// ---------------------------------------------------------------------------
// OSINT Market Intelligence (GET /api/v1/intelligence/market/*)
// ---------------------------------------------------------------------------

/**
 * One entry of a snapshot's top-contractor / top-authority list. The backend
 * resolves canonical entity names so the UI never renders raw UUIDs.
 */
export interface MarketTopEntity {
  entity_id: string;
  name?: string | null;
  value?: number | null;
  awards?: number | null;
}

/**
 * One MarketSnapshot (mirror of the FastAPI MarketOverview model in
 * app/api/routes_intelligence.py). The Austrian overview has region=null;
 * regional snapshots carry the NUTS-2 code.
 */
export interface MarketSnapshot {
  period_start: string;
  period_end: string;
  region: string | null;
  total_notices: number;
  total_awards: number;
  total_award_value: number | null;
  avg_award_value: number | null;
  unique_contractors: number;
  unique_authorities: number;
  top_contractors: MarketTopEntity[];
  top_authorities: MarketTopEntity[];
}

/**
 * One trending sector (core/osint/market_intel.trending_sectors):
 * award-count change between the last N months and the N months before.
 */
export interface TrendingSector {
  cpv_prefix: string;
  name: string;
  current_count: number;
  prior_count: number;
  change_pct: number;
}

/**
 * Seasonality (core/osint/market_intel.detect_seasonality): average tender
 * volume per calendar month ("01".."12") plus the peak/trough months.
 */
export interface SeasonalityData {
  monthly_averages: Record<string, number>;
  peak: string | null;
  trough: string | null;
  note?: string | null;
}

/** GET /api/v1/intelligence/market/trends response. */
export interface MarketTrends {
  trending_sectors: TrendingSector[];
  seasonality: SeasonalityData;
  as_of: string;
}

// ---------------------------------------------------------------------------
// OSINT Contractor Profile (GET /api/v1/intelligence/contractors/{id})
// ---------------------------------------------------------------------------

/**
 * The computed per-contractor intelligence stored in profile_data JSONB
 * (core/osint/profile_builder.py). Quarter labels are "YYYY-Qn" (e.g.
 * "2026-Q1"), oldest first; award values are Decimals serialized as strings.
 */
export interface ContractorProfileData {
  quarterly_award_counts: Record<string, number>;
  quarterly_award_values: Record<string, string>;
  top_authorities: { entity_id: string; name: string; awards: number }[];
  average_award_value_trend: 'rising' | 'falling' | 'stable';
}

/**
 * Full contractor profile (mirror of the FastAPI ContractorDetail model in
 * app/api/routes_intelligence.py) — the drill-down payload behind every
 * ranked competitor and every top-contractor row on the market screen.
 */
export interface ContractorDetail {
  entity_id: string;
  name: string | null;
  total_awards: number;
  total_award_value: number | null;
  avg_contract_value: number | null;
  active_regions: string[];
  active_cpv_codes: string[];
  is_active: boolean;
  last_award_date: string | null;
  median_contract_value: number | null;
  win_rate_estimate: number | null;
  first_award_date: string | null;
  awards_last_12m: number;
  value_last_12m: number | null;
  profile_data: ContractorProfileData | null;
  computed_at: string;
}

// ---------------------------------------------------------------------------
// Pricing engine (pricing/vault integration)
//
// Prices are Decimals serialized as STRING (or JSON null) — parse with
// parseMoney(). ``class``/``class_conf`` may be null (low confidence).
// ---------------------------------------------------------------------------

/** P2 provenance — where a price came from (source/doc/page/line). */
export interface Provenance {
  source: string;
  doc: string;
  page: number | null;
  line: number | null;
}

/** One curated domain-knowledge class (GET /pricing/classes). */
export interface PricingClass {
  system: string;
  code: string;
  label: string;
  effective_from: string;
  obsolete_from: string | null;
}

/** One curated regulation reference (GET /pricing/classes). */
export interface RegulationRef {
  system: string;
  ref: string;
  effective_from: string;
}

/** One curated gate-fee range, €/t, confidence-tagged (KB §5.1 reference data). */
export interface PricingCostRange {
  material: string;
  classes: string[];
  eur_per_tonne_min: number;
  eur_per_tonne_max: number;
  confidence: string;
}

/** GET /api/v1/pricing/classes — curated domain knowledge, read-only. */
export interface PricingClassesResponse {
  classes: PricingClass[];
  regulations: RegulationRef[];
  cost_ranges: PricingCostRange[];
}

/** One vault record (GET /vault) — a priced past position with provenance. */
export interface VaultRecord {
  id: string;
  position_text: string;
  gaeb_code: string | null;
  unit: string;
  price_raw: string;
  price_valorized: string | null;
  date: string;
  supplier: string | null;
  project: string | null;
  provenance: Provenance;
  quality: string[];
}

/** GET /api/v1/vault — the org's vault records, newest first. */
export interface VaultResponse {
  records: VaultRecord[];
}

/** One position for POST /vault/ingest (``date`` optional → today). */
export interface IngestPositionInput {
  position_text: string;
  gaeb_code?: string | null;
  unit?: string;
  price_raw: string;
  date?: string;
  supplier?: string | null;
  project?: string | null;
}

/** POST /api/v1/vault/ingest request. */
export interface VaultIngestRequest {
  positions: IngestPositionInput[];
  /** Optional provenance document label for the whole batch (default "api-ingest"). */
  source_doc?: string;
}

/** POST /api/v1/vault/ingest response. */
export interface VaultIngestResponse {
  ingested: number;
}

/** One position for POST /pricing/suggest. */
export interface SuggestPositionInput {
  position_text: string;
  gaeb_code?: string | null;
  unit?: string;
}

/** POST /api/v1/pricing/suggest request (``tender_date`` optional → today). */
export interface SuggestRequest {
  positions: SuggestPositionInput[];
  tender_date?: string;
}

export type SuggestionMode = 'fast_path' | 'cot' | 'offline_stub' | 'flagged';

/** D8 route decision (domains/construction/pricing_agent/decision.py). */
export type SuggestionAction = 'prefill_confirm' | 'supplier_rfq' | 'manual';

/** The vault record a suggestion cites (record_id → confirm/correct). */
export interface Citation {
  record_id: string;
  provenance: Provenance;
  gaeb_code: string | null;
  unit: string;
}

/** One suggestion inside POST /pricing/suggest response. */
export interface PositionSuggestion {
  position_text: string;
  class: string | null;
  class_conf: number | null;
  price: string | null;
  confidence: number;
  mode: SuggestionMode;
  vetoes: string[];
  flags: string[];
  citation: Citation | null;
  action: SuggestionAction;
  action_reason: string | null;
}

/** POST /api/v1/pricing/suggest response — one entry per input position. */
export interface SuggestResponse {
  suggestions: PositionSuggestion[];
}

/** POST /api/v1/pricing/grounded-answer request (deterministic, no LLM). */
export interface GroundedAnswerRequest {
  position_text: string;
  /** The supplier's follow-up question (context; the answer keys off the position). */
  question: string;
  tender_date?: string;
}

/** The one vault record a grounded answer cites (never guess, always cite). */
export interface GroundedCitation {
  record_id: string;
  source_doc: string;
  gaeb_code: string | null;
  unit: string;
  price: string;
  date: string;
}

/** The curated class the position classified into (null when flagged). */
export interface GroundedClass {
  system: string;
  code: string;
  label: string;
}

/** POST /api/v1/pricing/grounded-answer response. */
export interface GroundedAnswerResponse {
  answer: string;
  grounded: boolean;
  citation: GroundedCitation | null;
  class: GroundedClass | null;
  confidence: number;
  market: string;
}

/** POST /api/v1/pricing/confirm request (write-back "accepted"). */
export interface ConfirmRequest {
  record_id: string;
  price: string;
  note?: string | null;
}

/** POST /api/v1/pricing/correct request (write-back "corrected"). */
export interface CorrectRequest {
  record_id: string;
  corrected_price: string;
  note?: string | null;
}

/** POST /pricing/confirm + POST /pricing/correct response. */
export interface FeedbackResponse {
  ok: boolean;
  feedback_id: string;
}

/** POST /api/v1/pricing/rfq request — turn a flagged suggestion into a draft PriceRequest. */
export interface PricingRfqRequest {
  position_text: string;
  unit?: string | null;
  gaeb_code?: string | null;
  vetoes: string[];
  supplier_id?: string | null;
  note?: string | null;
}

/** POST /api/v1/pricing/rfq response — DRAFT only; sending stays in Preisanfragen. */
export interface PricingRfqResponse {
  request_id: string;
  state: string;
  supplier_id: string | null;
}

/**
 * One pricing-RFQ draft (GET /api/v1/pricing/rfq/drafts) — created by the
 * pricing screen's "Versand im Bereich Preisanfragen" flow, listed here for
 * manual dispatch. status is the T04 RequestStatus ("draft" until sent).
 */
export interface PricingRfqDraft {
  request_id: string;
  position_text: string;
  gaeb_code: string | null;
  status: string;
  created_at: string;
}

/** GET /api/v1/pricing/rfq/drafts — this org's drafts, newest first. */
export interface PricingRfqDraftsResponse {
  drafts: PricingRfqDraft[];
}

/**
 * One email outbox entry (GET /api/v1/email/outbox) — T04 observability.
 * status is the transport state: "queued" | "sent" | "failed".
 */
export interface OutboxEntry {
  id: string;
  request_id: string;
  pipeline_id: string;
  status: string;
  email_to: string | null;
  email_subject: string | null;
  dedup_key: string | null;
  attempts: number;
  error_text: string | null;
  dispatched_at: string | null;
  created_at: string;
}

/**
 * GET /api/v1/email/outbox — the org's email outbox (latest 100).
 * dispatch_enabled is a read-only gate mirror (CERTUS_EMAIL_DISPATCH +
 * configured transport): informational only, dispatch stays an operator
 * action and the UI never sends.
 */
export interface OutboxOverviewResponse {
  entries: OutboxEntry[];
  total: number;
  dispatch_enabled: boolean;
}

// ---------------------------------------------------------------------------
// Tender Discovery (GET /api/v1/tenders)
// ---------------------------------------------------------------------------

export interface TenderListItem {
  id: string;
  title: string;
  authority: string | null;
  deadline: string | null;
  publication_date: string | null;
  estimated_value: number | null;
  currency: string | null;
  cpv_codes: string[];
  procedure_type: string | null;
  source: string;
  source_url: string;
}

export interface TenderDetail extends TenderListItem {
  description: string | null;
  cpv_codes_full: string[];
  country: string;
  threshold_type: string | null;
  award_result: Record<string, unknown> | null;
  raw_xml: Record<string, unknown> | null;
  ingested_at: string;
}

export interface TenderListResponse {
  items: TenderListItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface SavedSearchCreate {
  name: string;
  filters: Record<string, unknown>;
}

export interface SavedSearchOut {
  id: string;
  name: string;
  filters: Record<string, unknown>;
  created_at: string;
}

export type AlertNotice = TenderListItem;

export interface AlertItem {
  search_id: string;
  search_name: string;
  matched_count: number;
  notices: AlertNotice[];
}

export interface TenderAlertsResponse {
  alerts: AlertItem[];
}

// ---------------------------------------------------------------------------
// "Meine Angebote" (GET /api/v1/tenders/mine) — this org's uploaded tenders
// ---------------------------------------------------------------------------

/** One row of the tender overview table (app/api/routes_my_tenders.py). */
export interface MyTenderItem {
  /** Durable tenders-row id. */
  tender_id: string;
  /** Orchestrator pipeline id ("pipe_…") — the UI's tender handle. */
  pipeline_id: string;
  title: string;
  auftraggeber: string | null;
  stage: PipelineStageValue;
  position_count: number;
  trade_package_count: number | null;
  price_status: string;
  onlv_version: string | null;
  source_document_id: string | null;
  created_at: string;
  last_activity_at: string;
}

/** GET /api/v1/tenders/mine — limit/offset pagination like sibling lists. */
export interface MyTenderListResponse {
  items: MyTenderItem[];
  total: number;
  limit: number;
  offset: number;
}

// ---------------------------------------------------------------------------
// D11 calibration — GET /api/v1/pricing/calibration (report-only)
// ---------------------------------------------------------------------------

/** Observed D11 outcome statistics for this org. */
export interface CalibrationStats {
  total_suggestions: number;
  accepts: number;
  edits: number;
  flags: number;
  sample_size: number;
  accept_rate: number | null;
  edit_rate: number | null;
  flag_rate: number | null;
  mean_confidence_accepted: number | null;
  mean_confidence_edited: number | null;
  p25_confidence_accepted: number | null;
  p75_confidence_edited: number | null;
  mean_price_deviation: number | null;
}

/** ADVISORY recommendation — the API never applies it (operator step). */
export interface CalibrationRecommendation {
  threshold: number;
  confirm_count_n: number;
  rationale: string;
}

/** GET /api/v1/pricing/calibration — report-only D11 calibration report. */
export interface CalibrationResponse {
  status: string;
  org_id: string;
  stats: CalibrationStats;
  recommendation: CalibrationRecommendation | null;
  constants_in_effect: {
    threshold: number;
    w_sim: number;
    w_recency: number;
    confirm_count_n: number;
  };
}

// ---------------------------------------------------------------------------
// Billing — GET /api/v1/billing/{plans,subscription} (+ checkout/portal-link)
// ---------------------------------------------------------------------------

/** One plan in the public catalogue (core/billing/plans.py Plan.public()). */
export interface BillingPlan {
  name: string;
  display_name: string;
  monthly_amount_cents: number;
  currency: string;
  included_tenders: number;
  overage_per_tender_cents: number;
  features: string[];
  configured_price_id: boolean;
}

/** Subscription + entitlement state for this org (404 body when billing disabled). */
export interface SubscriptionState {
  org_id: string;
  plan: string;
  status: string;
  current_period_end: string | null;
  dunning: {
    failed_payment_count: number;
    next_retry_at: string | null;
    exhausted: boolean;
  };
  entitlements: {
    features: string[];
    included_tenders: number;
    used_tenders: number;
    overage_tenders: number;
    overage_allowed: boolean;
    service_active: boolean;
  };
}

/** POST /billing/checkout — Stripe Checkout session URL. */
export interface CheckoutSessionResult {
  url: string;
}

/** POST /billing/portal-link — Stripe customer portal URL. */
export interface PortalLinkResult {
  url: string;
}

// ---------------------------------------------------------------------------
// Team & roles (Phase B2) — backend: app/api/routes_team.py
// (GET/PATCH /api/v1/team/members, POST/GET/DELETE /api/v1/team/invites,
// POST /api/v1/team/invites/accept). Admin-only surface, 403 otherwise.
// ---------------------------------------------------------------------------

export type UserRoleValue = 'admin' | 'reviewer' | 'estimator';

export type TeamRole = UserRoleValue;

/** One member of this org (GET /api/v1/team/members). */
export interface TeamMember {
  id: string;
  name: string;
  email: string;
  role: UserRoleValue;
  is_active: boolean;
  created_at: string;
}

export interface TeamMembersResponse {
  members: TeamMember[];
}

/** Body of PATCH /api/v1/team/members/{user_id}: role and/or is_active. */
export interface TeamMemberPatchRequest {
  role?: UserRoleValue;
  is_active?: boolean;
}

export type TeamInviteStatus = 'pending' | 'accepted' | 'revoked';

/** One invite (GET /api/v1/team/invites — never carries the raw token). */
export interface TeamInvite {
  id: string;
  email: string;
  role: UserRoleValue;
  status: TeamInviteStatus;
  invited_by: string | null;
  created_at: string;
  expires_at: string;
  accepted_at: string | null;
}

export interface TeamInvitesResponse {
  invites: TeamInvite[];
}

export interface TeamInviteCreateRequest {
  email: string;
  role: UserRoleValue;
}

/**
 * Response of POST /api/v1/team/invites (201): accept_token is returned
 * EXACTLY ONCE (stored hashed server-side); with the DryRun email transport
 * the admin copies accept_url directly to the invitee.
 */
export interface TeamInviteCreated {
  invite: TeamInvite;
  accept_token: string;
  accept_url: string;
}

/** Body of POST /api/v1/team/invites/accept (public, token-gated). */
export interface TeamInviteAcceptRequest {
  token: string;
  name?: string;
  password: string;
}

// ---------------------------------------------------------------------------
// Pricing references (atlas / standard texts / bottom-up) — backend:
// app/api/routes_pricing_reference.py (Wave 1) + app/api/routes_pricing.py
// (/vault/seed-from-atlas) + app/api/routes_org.py (/org/pricing-preferences);
// wire shapes mirror spec/contracts/pricing_reference.py. Prices are Decimals
// serialized as STRING — parse with parseMoney().
// ---------------------------------------------------------------------------

/** Low/mid/high spread of one atlas reference price (openapi ``AtlasRange``). */
export interface AtlasRange {
  low: string;
  mid: string;
  high: string;
}

/**
 * Preisanteile split of a reference unit price (openapi ``Components``) —
 * Lohn/Material/Gerät/Fremdleistung shares as EUR amounts (strings), plus
 * their total. Null = share not recorded in the atlas.
 */
export interface AtlasComponents {
  labor: string | null;
  material: string | null;
  equipment: string | null;
  foreign_service: string | null;
  total: string | null;
}

/**
 * One matched row of the pricing atlas for an LV position (openapi
 * ``AtlasMatch``). ``price_range`` is valorized to TODAY (Baupreisindex)
 * server-side; ``price_date`` stays the ORIGINAL reference date. GET
 * /pricing/atlas/lookup answers 404 when no reference matches — an expected
 * state the caller degrades on.
 */
export interface AtlasMatch {
  atlas_code: string;
  position_text: string;
  unit: string;
  region: string;
  /** Price source key, e.g. "EXAMPLE". */
  source: string;
  price_date: string;
  /** Match confidence bucket: "high" | "medium" | "low". */
  confidence: string;
  price_range: AtlasRange;
  match_score: number;
  components: AtlasComponents | null;
}

/** One standard text suggested for an LV position (openapi ``StlbSuggestion``). */
export interface StlbSuggestion {
  stlb_code: string;
  description: string;
  unit: string | null;
  match_score: number;
  keywords: string[];
}

/** Verdict of the soft bottom-up check: OK within 20 %, REVIEW beyond. */
export type BottomUpStatus = 'OK' | 'REVIEW';

/**
 * Reconstruction check result (openapi ``BottomUpValidation``): does the
 * component split rebuild the stated unit price? Never a hard KO — the
 * human decides (gated human-confirmed flow).
 */
export interface BottomUpValidation {
  status: BottomUpStatus;
  /** Price rebuilt from the components (null = no reference). */
  reconstructed_price: string | null;
  /** Relative deviation of reconstructed vs stated price. */
  deviation: number | null;
  components: AtlasComponents | null;
  /** Human-readable explanation, e.g. why REVIEW. */
  message: string | null;
  /** Where the checked price came from. */
  source: string | null;
}

/** Result of POST /api/v1/vault/seed-from-atlas (AtlasSeedResponse). */
export interface SeedAtlasResult {
  seeded: number;
  skipped_existing: number;
  errors: string[];
}

/**
 * Payload of GET / PATCH /api/v1/org/pricing-preferences
 * (OrgPricingPreferencesResponse). Nulls = unset (market-derived defaults).
 */
export interface OrgPricingPreferences {
  /** Preferred atlas region ("DE" | "AT" | "BY"); null = market-derived. */
  default_pricing_region: string | null;
  /** Preferred atlas source tag; null = engine default ("EXAMPLE"). */
  default_atlas_source: string | null;
}

// ---------------------------------------------------------------------------
// Org market switch (P1d) — backend: app/api/routes_org.py
// (GET / PATCH /api/v1/org/market; auth-guarded, cookie-auth).
// ---------------------------------------------------------------------------

/** Effective procurement market ("at" Austria default | "de" Germany). */
export type OrgMarketValue = 'at' | 'de';

/** Payload of GET / PATCH /api/v1/org/market. */
export interface OrgMarketResponse {
  market: OrgMarketValue;
}

/** Body of PATCH /api/v1/org/market (422 invalid value). */
export interface OrgMarketUpdateRequest {
  market: OrgMarketValue;
}

/** Response of POST /api/v1/team/invites/accept. */
export interface TeamInviteAcceptResult {
  status: 'accepted' | 'already_member';
  user?: { id: string; name: string; email: string };
}
