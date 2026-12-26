/**
 * Certus backend API client — real typed fetch calls, no mocks.
 *
 * Endpoints (see app/api/main.py):
 *   POST /api/v1/tenders/upload                  multipart .ONLV (T01 parse)
 *   GET  /api/v1/tenders/mine                    this org's uploaded tenders
 *   POST /api/v1/pipelines/{id}/run              advance the pipeline (T02..T07)
 *   GET  /api/v1/pipelines/{id}/status           stage + report + counts
 *   GET  /api/v1/pipelines/{id}/priced-lv        reconciled PricedLV
 *   GET  /api/v1/pipelines/{id}/report           ComplianceReport
 *   POST /api/v1/pipelines/{id}/approve          human confirmation (mandatory)
 *   POST /api/v1/pipelines/{id}/export           gated .ONLV export (XML text)
 *   GET  /api/v1/tenders/{id}/review             ReviewBundle (UI contract)
 *   GET  /api/v1/tenders/{id}/preisspiegel       PreisspiegelBundle
 *   GET  /api/v1/ledger                          LedgerEntry[] (append-only)
 *   POST /api/v1/tenders/{id}/export             ExportResult (UI contract)
 *   POST /api/v1/tenders/{id}/export/gaeb        gated GAEB DA86 ExportResult
 *                                                (gaeb_export flag off -> 404)
 *   POST /api/v1/tenders/{id}/positions/{nr}/override   manual price override
 *   DELETE /api/v1/tenders/{id}/positions/{nr}/override remove the override row
 *   GET  /api/v1/tenders/{id}/positions/{nr}/comments   per-position thread
 *   POST /api/v1/tenders/{id}/positions/{nr}/comments   append one comment
 *   GET  /api/v1/features                        effective feature flags
 *   GET  /api/v1/intelligence/competitors        ranked competitors (OSINT)
 *   GET  /api/v1/intelligence/contractors/{id}   full contractor profile (OSINT)
 *   GET  /api/v1/intelligence/awards             award records (OSINT)
 *   GET  /api/v1/intelligence/market/overview    Austrian headline stat (OSINT)
 *   GET  /api/v1/intelligence/market/regional    9 Austrian states (OSINT)
 *   GET  /api/v1/intelligence/market/trends      sectors + seasonality (OSINT)
 *   GET  /api/v1/pricing/classes                 curated pricing classes (engine)
 *   GET  /api/v1/vault                           org vault records (engine)
 *   POST /api/v1/vault/ingest                    persist positions into the vault
 *   POST /api/v1/pricing/suggest                 per-position price suggestions
 *   POST /api/v1/pricing/confirm                 human accept write-back
 *   POST /api/v1/pricing/correct                 human correction write-back
 *   POST /api/v1/pricing/rfq                     flagged suggestion -> draft PriceRequest
 *   GET  /api/v1/pricing/atlas/lookup            best atlas reference match (404 = none)
 *   GET  /api/v1/pricing/stlb/suggest            strict canonical text suggestion
 *   POST /api/v1/pricing/validate-bottom-up      soft bottom-up reconstruction check
 *   POST /api/v1/vault/seed-from-atlas           seed the org vault from the atlas
 *   GET  /api/v1/org/pricing-preferences         org pricing preferences (nulls = unset)
 *   PATCH /api/v1/org/pricing-preferences        merge-update pricing preferences
 *   GET  /api/v1/org/market                      org procurement market ("at"|"de")
 *   PATCH /api/v1/org/market                     switch the org market (422 invalid)
 *   GET  /api/v1/email/outbox                    email outbox observability (read-only)
 *
 * The auth, supplier CRUD and outreach functions below target live backend
 * endpoints (app/api/routes_auth.py, routes_suppliers.py, routes_outreach.py).
 * Errors still surface as ApiError and the screens render honest German
 * error states — do NOT invent backend behavior beyond these routes.
 */

import type { LedgerEntry } from '@/types/contracts';
import type {
  ApproveRequest,
  AuthLoginRequest,
  AuthRegisterRequest,
  AuthSession,
  AwardsQuery,
  AwardRecordView,
  Competitor,
  CompetitorsQuery,
  ConfirmRequest,
  ContractorDetail,
  CorrectRequest,
  ExportRequest,
  ExportResult,
  FeedbackResponse,
  FeaturesResponse,
  GroundedAnswerRequest,
  GroundedAnswerResponse,
  MarketSnapshot,
  MarketTrends,
  OutreachOverviewResponse,
  OutboxOverviewResponse,
  PipelineStatusResponse,
  PricedLVResponse,
  PreisspiegelBundle,
  PricingClassesResponse,
  PricingRfqDraftsResponse,
  PricingRfqRequest,
  PricingRfqResponse,
  PositionCommentRequest,
  PositionCommentResponse,
  PositionCommentsResponse,
  PositionOverrideDeleteResponse,
  PositionOverrideRequest,
  PositionOverrideResponse,
  ReviewBundle,
  RunPipelineRequest,
  SuggestRequest,
  SuggestResponse,
  SupplierInput,
  SuppliersListResponse,
  TenderUploadResult,
  VaultFillsRequest,
  VaultFillsResult,
  VaultIngestRequest,
  VaultIngestResponse,
  VaultResponse,
  // Tender discovery
  TenderListResponse,
  TenderDetail as TenderDetailType,
  SavedSearchCreate,
  SavedSearchOut,
  MyTenderListResponse,
  TeamInviteAcceptRequest,
  TeamInviteAcceptResult,
  TeamInviteCreateRequest,
  TeamInviteCreated,
  TeamInvitesResponse,
  TeamMember,
  TeamMemberPatchRequest,
  TeamMembersResponse,
  TenderAlertsResponse,
  CalibrationResponse,
  BillingPlan,
  SubscriptionState,
  CheckoutSessionResult,
  PortalLinkResult,
  AtlasMatch,
  StlbSuggestion,
  BottomUpValidation,
  SeedAtlasResult,
  OrgPricingPreferences,
  OrgMarketResponse,
  OrgMarketUpdateRequest,
} from '@/api/types';

/**
 * Same-origin relative by default: works behind nginx (the Docker image sets
 * the same value), behind any ALB/domain, and in `npm run dev` through the
 * vite /api proxy. The previous fallback `http://localhost:8000/api/v1` was a
 * dev-machine assumption baked into production code — any build that forgot
 * VITE_API_BASE_URL shipped a frontend that called the VISITOR's localhost
 * (total outage + CORS failures). Split-origin deployments (frontend on
 * domain A, API on domain B) must still set VITE_API_BASE_URL explicitly.
 */
const BASE_URL: string = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1';

/**
 * Structured 402 body of the tender-quota gate (core/billing/entitlements.py,
 * verdict.error_body): tender creation denied because the org is at its plan
 * limit without overage pricing.
 */
export interface QuotaErrorBody {
  code: string;
  plan: string;
  limit: number;
  overage_price_cents: number;
}

function isQuotaBody(v: unknown): v is QuotaErrorBody {
  if (typeof v !== 'object' || v === null) return false;
  const b = v as Record<string, unknown>;
  return (
    typeof b.code === 'string' &&
    typeof b.plan === 'string' &&
    typeof b.limit === 'number' &&
    typeof b.overage_price_cents === 'number'
  );
}

export class ApiError extends Error {
  readonly status: number;
  /** Parsed quota-gate payload when the server answered 402, else null. */
  readonly quota: QuotaErrorBody | null;
  constructor(status: number, message: string, quota: QuotaErrorBody | null = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.quota = quota;
  }
}

const REQUEST_TIMEOUT_MS = 15000;

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  let timedOut = false;
  const timeoutId = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, REQUEST_TIMEOUT_MS);
  let res: Response;
  try {
    res = await fetch(`${BASE_URL}${path}`, { ...init, signal: controller.signal });
  } catch {
    throw new ApiError(0, timedOut ? 'timeout' : 'network');
  } finally {
    clearTimeout(timeoutId);
  }
  if (!res.ok) {
    let detail = res.statusText;
    let quota: QuotaErrorBody | null = null;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === 'string') detail = body.detail;
      else if (res.status === 402 && isQuotaBody(body.detail)) quota = body.detail;
    } catch {
      /* keep statusText */
    }
    throw new ApiError(res.status, detail, quota);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function jsonInit(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
}

// ---------------------------------------------------------------------------
// Upload / pipeline (real endpoints)
// ---------------------------------------------------------------------------

/** POST /tenders/upload — multipart .ONLV, parsed by T01. */
export async function uploadTender(file: File): Promise<TenderUploadResult> {
  const form = new FormData();
  form.append('file', file);
  return request<TenderUploadResult>('/tenders/upload', { method: 'POST', body: form });
}

/**
 * POST /tenders/import — multipart .onlv OR GAEB (.xml, .gaeb, .x31, .x83, .x86, .d83,
 * .d86), parsed by T01 through the GAEB adapter. Same response contract as
 * uploadTender; 409 on duplicate content, 413 over the size cap.
 */
export async function importTender(file: File): Promise<TenderUploadResult> {
  const form = new FormData();
  form.append('file', file);
  return request<TenderUploadResult>('/tenders/import', { method: 'POST', body: form });
}

/** POST /pipelines/{id}/run — advance the pipeline (suppliers → replies → gate). */
export async function runPipeline(
  pipelineId: string,
  body: RunPipelineRequest,
): Promise<PipelineStatusResponse> {
  return request<PipelineStatusResponse>(
    `/pipelines/${encodeURIComponent(pipelineId)}/run`,
    jsonInit('POST', body),
  );
}

/** GET /pipelines/{id}/status — stage, counts, report. */
export async function fetchPipelineStatus(pipelineId: string): Promise<PipelineStatusResponse> {
  return request<PipelineStatusResponse>(`/pipelines/${encodeURIComponent(pipelineId)}/status`);
}

/** GET /pipelines/{id}/priced-lv — reconciled PricedLV + unpriced ids. */
export async function fetchPricedLv(pipelineId: string): Promise<PricedLVResponse> {
  return request<PricedLVResponse>(`/pipelines/${encodeURIComponent(pipelineId)}/priced-lv`);
}

/** GET /pipelines/{id}/report — ComplianceReport. */
export async function fetchPipelineReport(pipelineId: string): Promise<unknown> {
  return request<unknown>(`/pipelines/${encodeURIComponent(pipelineId)}/report`);
}

/** POST /pipelines/{id}/approve — human-in-the-loop release (mandatory). */
export async function approvePipeline(
  pipelineId: string,
  body: ApproveRequest,
): Promise<PipelineStatusResponse> {
  return request<PipelineStatusResponse>(
    `/pipelines/${encodeURIComponent(pipelineId)}/approve`,
    jsonInit('POST', body),
  );
}

/**
 * POST /pipelines/{id}/vault-fills — fill unpriced positions from
 * user-confirmed Eigenpreisen (vault bridge, RECONCILED only).
 * The reviewer is the authenticated user's email server-side; the body value
 * is a dev-mode fallback for anonymous calls.
 */
export async function applyVaultFills(
  pipelineId: string,
  body: VaultFillsRequest = {},
): Promise<VaultFillsResult> {
  return request<VaultFillsResult>(`/pipelines/${encodeURIComponent(pipelineId)}/vault-fills`, {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/**
 * POST /pipelines/{id}/violations/{vid}/acknowledge — persist a WARNING ack
 * into the Prüfprotokoll. The reviewer is the authenticated user server-side;
 * the endpoint takes no body. 409 for KO violations, 404 for unknown ids.
 */
export async function acknowledgeViolation(
  pipelineId: string,
  violationId: string,
): Promise<{ id: string; acknowledged_by: string | null }> {
  return request<{ id: string; acknowledged_by: string | null }>(
    `/pipelines/${encodeURIComponent(pipelineId)}/violations/${encodeURIComponent(violationId)}/acknowledge`,
    { method: 'POST' },
  );
}

// ---------------------------------------------------------------------------
// UI contract (real endpoints)
// ---------------------------------------------------------------------------

/** GET /tenders/{id}/review — the review screen payload. */
export async function fetchReview(tenderId: string): Promise<ReviewBundle> {
  return request<ReviewBundle>(`/tenders/${encodeURIComponent(tenderId)}/review`);
}

/** GET /tenders/{id}/preisspiegel — grounded-only grid payload. */
export async function fetchPreisspiegel(tenderId: string): Promise<PreisspiegelBundle> {
  return request<PreisspiegelBundle>(`/tenders/${encodeURIComponent(tenderId)}/preisspiegel`);
}

/** GET /ledger — the append-only ledger stream. */
export async function fetchLedger(): Promise<LedgerEntry[]> {
  return request<LedgerEntry[]>('/ledger');
}

// ---------------------------------------------------------------------------
// Position review actions (pilot): backend app/api/routes_positions.py.
// Cookie-auth (require_role / auth_guard), like the pricing engine endpoints.
// Position numbers may contain dots/slashes: always encodeURIComponent.
// ---------------------------------------------------------------------------

/**
 * POST /tenders/{id}/positions/{nr}/override: upsert ONE active manual price
 * override and apply it at once (REVIEWER+, stage "reconciled" only: 409 in
 * any other stage with a German detail, 400 for a non-positive price).
 * ``applied`` lists every position the re-apply touched, so it can name other
 * positions besides the overridden one.
 */
export async function postPositionOverride(
  tenderId: string,
  positionNumber: string,
  body: PositionOverrideRequest,
): Promise<PositionOverrideResponse> {
  return request<PositionOverrideResponse>(
    `/tenders/${encodeURIComponent(tenderId)}/positions/${encodeURIComponent(positionNumber)}/override`,
    { ...jsonInit('POST', body), credentials: 'include' },
  );
}

/**
 * DELETE /tenders/{id}/positions/{nr}/override: remove the active override
 * row (audited as DECISION). Remove-only semantics: the LV keeps the manual
 * price until the next apply/reconciliation reverts it.
 */
export async function deletePositionOverride(
  tenderId: string,
  positionNumber: string,
): Promise<PositionOverrideDeleteResponse> {
  return request<PositionOverrideDeleteResponse>(
    `/tenders/${encodeURIComponent(tenderId)}/positions/${encodeURIComponent(positionNumber)}/override`,
    { method: 'DELETE', credentials: 'include' },
  );
}

/**
 * POST /tenders/{id}/positions/{nr}/comments: append one comment to the
 * per-position thread (REVIEWER+; 1..2000 chars; the author is the
 * authenticated session user's email, never a body value).
 */
export async function postPositionComment(
  tenderId: string,
  positionNumber: string,
  body: PositionCommentRequest,
): Promise<PositionCommentResponse> {
  return request<PositionCommentResponse>(
    `/tenders/${encodeURIComponent(tenderId)}/positions/${encodeURIComponent(positionNumber)}/comments`,
    { ...jsonInit('POST', body), credentials: 'include' },
  );
}

/** GET /tenders/{id}/positions/{nr}/comments: the thread, oldest first. */
export async function fetchPositionComments(
  tenderId: string,
  positionNumber: string,
): Promise<PositionCommentsResponse> {
  return request<PositionCommentsResponse>(
    `/tenders/${encodeURIComponent(tenderId)}/positions/${encodeURIComponent(positionNumber)}/comments`,
    { credentials: 'include' },
  );
}

/**
 * POST /tenders/{id}/export — the human-approved export.
 * Server-side gate: 409 while export_blocked, 403 without human confirmation.
 */
export async function exportTender(tenderId: string, req: ExportRequest): Promise<ExportResult> {
  return request<ExportResult>(`/tenders/${encodeURIComponent(tenderId)}/export`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  });
}

/**
 * POST /tenders/{id}/export/gaeb — the gated GAEB DA86 priced offer export.
 * Identical gate to the .ONLV export (409 while export_blocked, 403 without
 * human confirmation) plus one extra state: 404 when the org's ``gaeb_export``
 * flag is off. 404 is an expected feature-off state, not a failure.
 */
export async function exportTenderGaeb(
  tenderId: string,
  req: ExportRequest,
): Promise<ExportResult> {
  return request<ExportResult>(`/tenders/${encodeURIComponent(tenderId)}/export/gaeb`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  });
}

/**
 * GET /features — the effective feature flags for THIS viewer (org-scoped
 * when authenticated, global defaults in anonymous dev mode). Unknown flag
 * names are absent from the map; the caller must treat a missing entry as
 * "unknown", never as "off".
 */
export async function fetchFeatures(): Promise<FeaturesResponse> {
  return request<FeaturesResponse>('/features', { credentials: 'include' });
}

// ---------------------------------------------------------------------------
// OSINT Intelligence (real endpoints, cookie-auth)
// ---------------------------------------------------------------------------

/**
 * GET /intelligence/competitors — who competes for THIS tender (flagship).
 *
 * ``cpv_codes`` is required server-side (400 otherwise); the response is a
 * ranked Competitor[] ordered by relevance. Requires the ``certus_session``
 * cookie, so credentials are included on the cross-origin fetch (the backend
 * CORS middleware sets allow_credentials=True).
 */
export async function fetchCompetitors(query: CompetitorsQuery): Promise<Competitor[]> {
  const params = new URLSearchParams();
  params.set('cpv_codes', query.cpv_codes.join(','));
  if (query.region) params.set('region', query.region);
  if (query.value_min != null) params.set('value_min', String(query.value_min));
  if (query.value_max != null) params.set('value_max', String(query.value_max));
  params.set('limit', String(query.limit ?? 10));
  return request<Competitor[]>(`/intelligence/competitors?${params.toString()}`, {
    credentials: 'include',
  });
}

/**
 * GET /intelligence/contractors/{entity_id} — the full contractor profile:
 * lifetime + last-12m activity, median value, win-rate estimate, and the
 * quarterly trends / top authorities inside ``profile_data``. 400 on a
 * malformed id, 404 when no profile exists for the entity. Cookie-auth.
 */
export async function fetchContractor(entityId: string): Promise<ContractorDetail> {
  return request<ContractorDetail>(`/intelligence/contractors/${encodeURIComponent(entityId)}`, {
    credentials: 'include',
  });
}

/**
 * GET /intelligence/awards — award records (who won what), filterable by
 * winner name / CPV code / region / date. Region is a NUTS-2 code (e.g.
 * "AT13"); the backend sorts by award_date descending and paginates.
 * Cookie-auth like all intelligence endpoints.
 */
export async function fetchAwards(query: AwardsQuery): Promise<AwardRecordView[]> {
  const params = new URLSearchParams();
  if (query.winner_name) params.set('winner_name', query.winner_name);
  if (query.cpv_code) params.set('cpv_code', query.cpv_code);
  if (query.region) params.set('region', query.region);
  if (query.date_from) params.set('date_from', query.date_from);
  if (query.date_to) params.set('date_to', query.date_to);
  params.set('limit', String(query.limit ?? 50));
  if (query.offset != null) params.set('offset', String(query.offset));
  return request<AwardRecordView[]>(`/intelligence/awards?${params.toString()}`, {
    credentials: 'include',
  });
}

/**
 * GET /intelligence/market/overview — the Austrian construction headline
 * snapshot (notices, awards, award value, top contractors/authorities).
 * Cookie-auth like all intelligence endpoints.
 */
export async function fetchMarketOverview(): Promise<MarketSnapshot> {
  return request<MarketSnapshot>('/intelligence/market/overview', { credentials: 'include' });
}

/**
 * GET /intelligence/market/regional — one snapshot per Austrian state
 * (NUTS-2 codes in ``region``).
 */
export async function fetchMarketRegional(): Promise<MarketSnapshot[]> {
  return request<MarketSnapshot[]>('/intelligence/market/regional', { credentials: 'include' });
}

/**
 * GET /intelligence/market/trends — trending sectors (CPV groups with a
 * positive award-count change) plus the monthly seasonality pattern.
 */
export async function fetchMarketTrends(months = 6): Promise<MarketTrends> {
  return request<MarketTrends>(`/intelligence/market/trends?months=${months}`, {
    credentials: 'include',
  });
}

// ---------------------------------------------------------------------------
// Pricing engine (pricing/vault integration)
//
// Tenant-scoped (RLS via get_tenant_id, cookie-auth like the intelligence
// endpoints), so credentials are included on the cross-origin fetch.
// ---------------------------------------------------------------------------

/** GET /pricing/classes — curated domain knowledge (EBV classes etc.). */
export async function fetchPricingClasses(): Promise<PricingClassesResponse> {
  return request<PricingClassesResponse>('/pricing/classes', { credentials: 'include' });
}

/** GET /vault — the org's vault records, newest first. */
export async function fetchVault(): Promise<VaultResponse> {
  return request<VaultResponse>('/vault', { credentials: 'include' });
}

/** POST /vault/ingest — persist parsed positions into the vault. */
export async function ingestVaultPositions(body: VaultIngestRequest): Promise<VaultIngestResponse> {
  return request<VaultIngestResponse>('/vault/ingest', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/** POST /pricing/suggest — per-position price suggestions (offline path). */
export async function suggestPrices(body: SuggestRequest): Promise<SuggestResponse> {
  return request<SuggestResponse>('/pricing/suggest', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/**
 * POST /pricing/grounded-answer — deterministic supplier-question answer,
 * grounded in the vault (citation) or the honest "kein belegter Preis" line.
 * No LLM: retrieval + classification only (never guess, always cite).
 */
export async function groundedAnswer(body: GroundedAnswerRequest): Promise<GroundedAnswerResponse> {
  return request<GroundedAnswerResponse>('/pricing/grounded-answer', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/** POST /pricing/confirm — human accept write-back (record_id from citation). */
export async function confirmPrice(body: ConfirmRequest): Promise<FeedbackResponse> {
  return request<FeedbackResponse>('/pricing/confirm', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/** POST /pricing/correct — human correction write-back. */
export async function correctPrice(body: CorrectRequest): Promise<FeedbackResponse> {
  return request<FeedbackResponse>('/pricing/correct', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/**
 * POST /pricing/rfq — turn a flagged suggestion into a DRAFT PriceRequest
 * (T04 constructor). HARD GATE: the draft is never dispatched here — sending
 * stays in the existing outreach flow (Bereich Preisanfragen).
 */
export async function createPricingRfq(body: PricingRfqRequest): Promise<PricingRfqResponse> {
  return request<PricingRfqResponse>('/pricing/rfq', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/**
 * GET /pricing/rfq/drafts — this org's RFQ drafts, newest first (cap 100).
 * The drafts POST /pricing/rfq creates; dispatch stays manual in Preisanfragen.
 */
export async function fetchPricingRfqDrafts(): Promise<PricingRfqDraftsResponse> {
  return request<PricingRfqDraftsResponse>('/pricing/rfq/drafts', { credentials: 'include' });
}

/**
 * GET /email/outbox — this org's email outbox observability (latest 100).
 * Read-only: shows queued/failed state; dispatch itself stays the gated
 * POST /outbound/dispatch operator action (this client never calls it).
 */
export async function fetchEmailOutbox(): Promise<OutboxOverviewResponse> {
  return request<OutboxOverviewResponse>('/email/outbox', { credentials: 'include' });
}

// ---------------------------------------------------------------------------
// "Meine Angebote" (GET /api/v1/tenders/mine) — this org's uploaded tenders
// ---------------------------------------------------------------------------

/** GET /tenders/mine — the org's own uploaded tenders, newest first. */
export async function fetchMyTenders(
  params: {
    limit?: number;
    offset?: number;
  } = {},
): Promise<MyTenderListResponse> {
  const params_ = new URLSearchParams();
  params_.set('limit', String(params.limit ?? 20));
  if (params.offset) params_.set('offset', String(params.offset));
  return request<MyTenderListResponse>(`/tenders/mine?${params_.toString()}`, {
    credentials: 'include',
  });
}

// ---------------------------------------------------------------------------
// Tender Discovery (GET /api/v1/tenders)
// ---------------------------------------------------------------------------

/** GET /tenders — paginated list of tender notices with filters. */
export async function fetchTenders(params: {
  page?: number;
  page_size?: number;
  q?: string | null;
  cpv?: string | null;
  deadline_after?: string | null;
  deadline_before?: string | null;
  authority?: string | null;
  source?: string | null;
  has_deadline?: boolean | null;
  sort?: string;
}): Promise<TenderListResponse> {
  const params_ = new URLSearchParams();
  if (params.page) params_.set('page', String(params.page));
  if (params.page_size) params_.set('page_size', String(params.page_size));
  if (params.q) params_.set('q', params.q);
  if (params.cpv) params_.set('cpv', params.cpv);
  if (params.deadline_after) params_.set('deadline_after', params.deadline_after);
  if (params.deadline_before) params_.set('deadline_before', params.deadline_before);
  if (params.authority) params_.set('authority', params.authority);
  if (params.source) params_.set('source', params.source);
  if (params.has_deadline != null) params_.set('has_deadline', String(params.has_deadline));
  if (params.sort) params_.set('sort', params.sort);
  return request<TenderListResponse>(`/tenders?${params_.toString()}`);
}

/** GET /tenders/{id} — a single tender notice detail. */
export async function fetchTender(id: string): Promise<TenderDetailType> {
  return request<TenderDetailType>(`/tenders/${encodeURIComponent(id)}`);
}

/** POST /tenders/searches — create a saved search. */
export async function createSavedSearch(body: SavedSearchCreate): Promise<SavedSearchOut> {
  return request<SavedSearchOut>('/tenders/searches', jsonInit('POST', body));
}

/** GET /tenders/searches — list saved searches for this org. */
export async function fetchSavedSearches(): Promise<SavedSearchOut[]> {
  return request<SavedSearchOut[]>('/tenders/searches');
}

/** DELETE /tenders/searches/{id} — delete a saved search. */
export async function deleteSavedSearch(id: string): Promise<void> {
  return request<void>(`/tenders/searches/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

/** GET /tenders/alerts — matching saved-search alerts. */
export async function fetchAlerts(days?: number): Promise<TenderAlertsResponse> {
  const params = new URLSearchParams();
  if (days) params.set('days', String(days));
  const qs = params.toString();
  return request<TenderAlertsResponse>(`/tenders/alerts${qs ? '?' + qs : ''}`);
}

/** GET /pricing/calibration — D11 calibration report (report-only). */
export async function fetchCalibration(): Promise<CalibrationResponse> {
  return request<CalibrationResponse>('/pricing/calibration', { credentials: 'include' });
}

// ---------------------------------------------------------------------------
// Pricing references (atlas / standard texts / bottom-up) — backend:
// app/api/routes_pricing_reference.py (+ /vault/seed-from-atlas and
// /org/pricing-preferences in routes_pricing.py / routes_org.py). Tenant-scoped
// (RLS via get_tenant_id, cookie-auth like the pricing engine endpoints), so
// credentials are included on the cross-origin fetch.
// ---------------------------------------------------------------------------

/**
 * GET /pricing/atlas/lookup — the best atlas reference match for one LV
 * position. ``unit``/``region`` are optional refinement filters (region is
 * normalized uppercase, DE | AT | BY); the matched range is valorized to
 * TODAY (Baupreisindex) server-side while ``price_date`` keeps the original
 * reference date. 404 when no reference matches — an EXPECTED state: the
 * caller catches the ApiError and degrades to "no reference" (never swallowed
 * in this client).
 */
export async function fetchAtlasLookup(
  text: string,
  opts?: { unit?: string; region?: string },
): Promise<AtlasMatch> {
  const params = new URLSearchParams();
  params.set('text', text);
  if (opts?.unit) params.set('unit', opts.unit);
  if (opts?.region) params.set('region', opts.region);
  return request<AtlasMatch>(`/pricing/atlas/lookup?${params.toString()}`, {
    credentials: 'include',
  });
}

/**
 * GET /pricing/stlb/suggest — strict canonical text suggestion for one LV
 * position (one suggestion at score >= ``threshold``, default 0.85 server-side,
 * else an empty list). SUGGESTION only: the caller text is never rewritten —
 * the human-confirm flow decides.
 */
export async function fetchStlbSuggest(
  text: string,
  threshold?: number,
): Promise<StlbSuggestion[]> {
  const params = new URLSearchParams();
  params.set('text', text);
  if (threshold != null) params.set('threshold', String(threshold));
  return request<StlbSuggestion[]>(`/pricing/stlb/suggest?${params.toString()}`, {
    credentials: 'include',
  });
}

/**
 * POST /pricing/validate-bottom-up — soft bottom-up check: the reference
 * reconstruction is compared with ``suggested_price`` (OK within 20 %
 * deviation, REVIEW beyond — never a hard KO). ``region`` is accepted and
 * ignored server-side for now (region-agnostic validator).
 */
export async function validateBottomUp(body: {
  position_text: string;
  unit?: string;
  suggested_price: string;
  region?: string;
}): Promise<BottomUpValidation> {
  return request<BottomUpValidation>('/pricing/validate-bottom-up', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/**
 * POST /vault/seed-from-atlas — seed THIS org's vault from the packaged
 * pricing atlas (one-off bootstrap, idempotent: already-present entries are
 * skipped and reported). Errors per entry travel in ``errors`` — the call
 * itself succeeds.
 */
export async function seedVaultFromAtlas(body: {
  atlas_source: string;
  trade?: string;
  region?: string;
}): Promise<SeedAtlasResult> {
  return request<SeedAtlasResult>('/vault/seed-from-atlas', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/** GET /org/pricing-preferences — the stored settings (nulls = unset). */
export async function fetchOrgPricingPreferences(): Promise<OrgPricingPreferences> {
  return request<OrgPricingPreferences>('/org/pricing-preferences', { credentials: 'include' });
}

/**
 * PATCH /org/pricing-preferences — merge-update: a field NOT present in the
 * body keeps its stored value, an explicit ``null`` clears it (422 invalid
 * region).
 */
export async function updateOrgPricingPreferences(
  body: Partial<OrgPricingPreferences>,
): Promise<OrgPricingPreferences> {
  return request<OrgPricingPreferences>('/org/pricing-preferences', {
    ...jsonInit('PATCH', body),
    credentials: 'include',
  });
}

/**
 * GET /org/market — this org's procurement market ("at" Austria default |
 * "de" Germany). Auth-guarded (any logged-in role); cookie-auth like the
 * other org-settings endpoints.
 */
export async function fetchOrgMarket(): Promise<OrgMarketResponse> {
  return request<OrgMarketResponse>('/org/market', { credentials: 'include' });
}

/**
 * PATCH /org/market — switch this org's procurement market (422 invalid
 * value). Affects the compliance rule set (R15-R18) of FUTURE pipeline runs
 * only; existing pipelines stay as they are.
 */
export async function updateOrgMarket(body: OrgMarketUpdateRequest): Promise<OrgMarketResponse> {
  return request<OrgMarketResponse>('/org/market', {
    ...jsonInit('PATCH', body),
    credentials: 'include',
  });
}

// ---------------------------------------------------------------------------
// Billing — backend: app/api/routes_billing.py (Stripe; plan + subscription)
// ---------------------------------------------------------------------------

/** GET /billing/plans — the public plan catalogue. */
export async function fetchBillingPlans(): Promise<{ plans: BillingPlan[] }> {
  return request<{ plans: BillingPlan[] }>('/billing/plans', { credentials: 'include' });
}

/** GET /billing/subscription — this org's subscription + entitlements (404 when disabled). */
export async function fetchSubscription(): Promise<SubscriptionState> {
  return request<SubscriptionState>('/billing/subscription', { credentials: 'include' });
}

/** POST /billing/checkout — start a Stripe Checkout session for THIS org. */
export async function startCheckout(body: {
  plan: string;
  success_url: string;
  cancel_url: string;
}): Promise<CheckoutSessionResult> {
  return request<CheckoutSessionResult>('/billing/checkout', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

/** POST /billing/portal-link — Stripe customer portal URL. */
export async function fetchPortalLink(): Promise<PortalLinkResult> {
  return request<PortalLinkResult>('/billing/portal-link', {
    method: 'POST',
    credentials: 'include',
  });
}

// ---------------------------------------------------------------------------
// Supplier management — backend: app/api/routes_suppliers.py
// (GET/POST /api/v1/suppliers, PUT/DELETE /api/v1/suppliers/{id}).
// ---------------------------------------------------------------------------

export async function fetchSuppliers(): Promise<SuppliersListResponse> {
  return request<SuppliersListResponse>('/suppliers');
}

export async function createSupplier(input: SupplierInput): Promise<{ supplier: SupplierInput }> {
  return request<{ supplier: SupplierInput }>('/suppliers', jsonInit('POST', input));
}

export async function updateSupplier(
  supplierId: string,
  input: SupplierInput,
): Promise<{ supplier: SupplierInput }> {
  return request<{ supplier: SupplierInput }>(
    `/suppliers/${encodeURIComponent(supplierId)}`,
    jsonInit('PUT', input),
  );
}

export async function deleteSupplier(supplierId: string): Promise<void> {
  return request<void>(`/suppliers/${encodeURIComponent(supplierId)}`, { method: 'DELETE' });
}

// ---------------------------------------------------------------------------
// Outreach — backend: app/api/routes_outreach.py
// (GET /api/v1/outreach, GET /api/v1/pipelines/{id}/requests).
// ---------------------------------------------------------------------------

export async function fetchOutreach(): Promise<OutreachOverviewResponse> {
  return request<OutreachOverviewResponse>('/outreach');
}

export async function fetchPipelineRequests(pipelineId: string): Promise<OutreachOverviewResponse> {
  return request<OutreachOverviewResponse>(`/pipelines/${encodeURIComponent(pipelineId)}/requests`);
}

/** POST /requests/{id}/remind — backend: routes_outreach.py (T04 follow-up via the outbox). */
export async function sendReminder(requestId: string): Promise<{ request_id: string }> {
  return request<{ request_id: string }>(`/requests/${encodeURIComponent(requestId)}/remind`, {
    method: 'POST',
  });
}

// ---------------------------------------------------------------------------
// Auth — backend: app/api/routes_auth.py
// (POST /api/v1/auth/register, POST /api/v1/auth/login, GET /api/v1/auth/me,
// POST /api/v1/auth/logout; session via the HttpOnly certus_session cookie).
// ---------------------------------------------------------------------------

export async function authLogin(body: AuthLoginRequest): Promise<AuthSession> {
  return request<AuthSession>('/auth/login', jsonInit('POST', body));
}

export async function authRegister(body: AuthRegisterRequest): Promise<AuthSession> {
  return request<AuthSession>('/auth/register', jsonInit('POST', body));
}

export async function authMe(): Promise<AuthSession> {
  return request<AuthSession>('/auth/me');
}

export async function authLogout(): Promise<void> {
  return request<void>('/auth/logout', { method: 'POST' });
}

// ---------------------------------------------------------------------------
// Team & roles (Phase B2) — backend: app/api/routes_team.py
// (GET/PATCH /api/v1/team/members, POST/GET/DELETE /api/v1/team/invites,
// POST /api/v1/team/invites/accept). Cookie-auth on the cross-origin fetch.
// ---------------------------------------------------------------------------

/** GET /team/members — this org's members with roles (ADMIN; 403 otherwise). */
export async function fetchTeamMembers(): Promise<TeamMembersResponse> {
  return request<TeamMembersResponse>('/team/members', { credentials: 'include' });
}

/**
 * PATCH /team/members/{id} — role change and/or deactivation (ADMIN).
 * 409 protects the last active admin of an org.
 */
export async function updateTeamMember(
  userId: string,
  body: TeamMemberPatchRequest,
): Promise<TeamMember> {
  return request<TeamMember>(`/team/members/${encodeURIComponent(userId)}`, {
    ...jsonInit('PATCH', body),
    credentials: 'include',
  });
}

/** POST /team/invites — invite an email with a role (ADMIN; 201). */
export async function createTeamInvite(body: TeamInviteCreateRequest): Promise<TeamInviteCreated> {
  return request<TeamInviteCreated>('/team/invites', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

/** GET /team/invites — this org's invites, newest first (ADMIN). */
export async function fetchTeamInvites(): Promise<TeamInvitesResponse> {
  return request<TeamInvitesResponse>('/team/invites', { credentials: 'include' });
}

/** DELETE /team/invites/{id} — revoke a pending invite (ADMIN; 204). */
export async function revokeTeamInvite(inviteId: string): Promise<void> {
  return request<void>(`/team/invites/${encodeURIComponent(inviteId)}`, {
    method: 'DELETE',
    credentials: 'include',
  });
}

/**
 * POST /team/invites/accept — public with the one-time token; mints the
 * account (password set here) and issues the session cookie.
 * 400 unknown token, 410 expired/revoked/used, 409 other-org account.
 */
export async function acceptTeamInvite(
  body: TeamInviteAcceptRequest,
): Promise<TeamInviteAcceptResult> {
  return request<TeamInviteAcceptResult>('/team/invites/accept', {
    ...jsonInit('POST', body),
    credentials: 'include',
  });
}

// ---------------------------------------------------------------------------
// Normalizers (Pydantic Decimal serializes to JSON strings by default)
// ---------------------------------------------------------------------------

export function parseMoney(v: number | string | null | undefined): number | null {
  if (v == null || v === '') return null;
  return typeof v === 'number' ? v : Number.parseFloat(v);
}
