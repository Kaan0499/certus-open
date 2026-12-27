/**
 * PipelineContext — the single source of tender state for the shell and all
 * screens. Wraps the real API calls; every mutation goes through the backend
 * (append-only ledger), never through local fabrication.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import {
  ApiError,
  applyVaultFills as applyVaultFillsApi,
  approvePipeline,
  exportTender,
  fetchPipelineStatus,
  fetchPreisspiegel,
  fetchReview,
  importTender as importTenderApi,
  runPipeline,
  uploadTender,
  type ExportResult,
  type PipelineStageValue,
  type PipelineStatusResponse,
  type PreisspiegelBundle,
  type ReviewBundle,
  type RunPipelineRequest,
  type TenderUploadResult,
  type VaultFillsResult,
} from '@/api';
import { lt } from '@/lib/i18n';
import type { ComplianceReport, PricedLV, Supplier } from '@/types/contracts';
import { exportBlocked } from '@/types/contracts';

export interface PipelineContextValue {
  // state
  tender: TenderUploadResult | null;
  status: PipelineStatusResponse | null;
  review: ReviewBundle | null;
  preisspiegel: PreisspiegelBundle | null;
  loading: boolean;
  working: boolean;
  error: string | null;
  errorDetail: string | null;

  // derived
  stage: PipelineStageValue | null;
  halted: boolean;
  report: ComplianceReport | null;
  pricedLv: PricedLV | null;
  suppliers: Supplier[];
  blocked: boolean;
  approvedBy: string | null;
  approvedAt: string | null;
  exportReady: boolean;

  // actions
  upload: (file: File) => Promise<TenderUploadResult | null>;
  importTender: (file: File) => Promise<TenderUploadResult | null>;
  /**
   * Open a tender chosen OUTSIDE the upload flow (Meine Angebote list): the
   * row data comes from the backend (GET /tenders/mine carries the upload
   * contract fields), the dependent bundles are refetched from the pipeline
   * endpoints right after.
   */
  openTender: (tender: TenderUploadResult) => void;
  run: (body: RunPipelineRequest) => Promise<PipelineStatusResponse | null>;
  applyVaultFills: (reviewer: string) => Promise<VaultFillsResult | null>;
  approve: (reviewer: string) => Promise<boolean>;
  exportOnlv: () => Promise<ExportResult | null>;
  refresh: () => Promise<void>;
  clear: () => void;
}

const PipelineContext = createContext<PipelineContextValue | null>(null);

//: Survives a page refresh: the current tender is kept in localStorage and
//: re-hydrated on mount, so F5 / a deep link / a reload mid-demo does not
//: drop the user back to "Kein Angebot geladen" (demo + production UX).
const STORAGE_TENDER_KEY = 'certus.pipeline.tender';

export function PipelineProvider({ children }: { children: ReactNode }) {
  const [tender, setTender] = useState<TenderUploadResult | null>(null);
  const [status, setStatus] = useState<PipelineStatusResponse | null>(null);
  const [review, setReview] = useState<ReviewBundle | null>(null);
  const [preisspiegel, setPreisspiegel] = useState<PreisspiegelBundle | null>(null);
  const [loading, setLoading] = useState(false);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const pendingId = useRef<string | null>(null);
  // Reliability 2026-12-20: always tracks the CURRENT tender id. Async
  // actions (run/approve/export) capture the id at call time; if the user
  // switches tenders while a request is in flight, the stale response must
  // NOT overwrite the new tender's state — and its trailing refresh() must
  // NOT re-arm pendingId with the OLD id (which silently discarded the new
  // tender's already-issued refresh). Updated in an effect (refs must not
  // be written during render); effects flush before any network response
  // lands, so the guard sees the switch in time.
  const currentTenderRef = useRef<string | null>(null);
  useEffect(() => {
    currentTenderRef.current = tender?.tender_id ?? status?.pipeline_id ?? null;
  }, [tender?.tender_id, status?.pipeline_id]);

  // Re-hydrate the persisted tender after a page reload (refresh-safe).
  useEffect(() => {
    try {
      const raw = localStorage.getItem(STORAGE_TENDER_KEY);
      if (!raw) return;
      const restored = JSON.parse(raw) as TenderUploadResult;
      if (restored && typeof restored.pipeline_id === 'string') setTender(restored);
    } catch {
      /* corrupt storage — start clean */
    }
  }, []);

  const tenderId = tender?.tender_id ?? status?.pipeline_id ?? null;

  const applyError = useCallback((err: unknown) => {
    if (err instanceof ApiError) {
      setError(
        err.status === 0
          ? lt('Der Certus-Server ist nicht erreichbar.', 'The Certus server cannot be reached.')
          : lt(`Serverantwort (HTTP ${err.status})`, `Server answer (HTTP ${err.status})`),
      );
      setErrorDetail(err.message === 'network' ? null : err.message);
    } else {
      setError(lt('Unerwarteter Fehler.', 'Something went wrong.'));
      setErrorDetail(err instanceof Error ? err.message : null);
    }
  }, []);

  const refresh = useCallback(async () => {
    if (!tenderId) return;
    setLoading(true);
    const id = tenderId;
    pendingId.current = id;
    try {
      const [s, r, p] = await Promise.allSettled([
        fetchPipelineStatus(id),
        fetchReview(id),
        fetchPreisspiegel(id),
      ]);
      if (pendingId.current !== id) return;
      const ok = (x: PromiseSettledResult<unknown>) => x.status === 'fulfilled';
      if (ok(s)) setStatus((s as PromiseFulfilledResult<PipelineStatusResponse>).value);
      if (ok(r)) setReview((r as PromiseFulfilledResult<ReviewBundle>).value);
      if (ok(p)) setPreisspiegel((p as PromiseFulfilledResult<PreisspiegelBundle>).value);
      // Only the status call is authoritative for errors: review/Preisspiegel
      // legitimately 404 before the pipeline is reconciled and gated.
      if (s.status === 'rejected') applyError((s as PromiseRejectedResult).reason);
      else {
        setError(null);
        setErrorDetail(null);
      }
    } finally {
      if (pendingId.current === id) setLoading(false);
    }
  }, [tenderId, applyError]);

  const ingest = useCallback(
    async (file: File, api: (f: File) => Promise<TenderUploadResult>) => {
      setWorking(true);
      setError(null);
      setErrorDetail(null);
      try {
        const result = await api(file);
        // The 402 quota gate (tender_limit_reached) is an actionable upgrade
        // state, not a failure: rethrow it so the upload screen can render
        // its Tarif-Upgrade panel instead of the generic error banner (same
        // contract as exportOnlv below — the old code swallowed it into
        // applyError, leaving the dead panel unreachable).
        if (result == null) return null;
        setTender(result);
        try {
          localStorage.setItem(STORAGE_TENDER_KEY, JSON.stringify(result));
        } catch {
          /* storage full/unavailable — non-fatal */
        }
        setStatus(null);
        setReview(null);
        setPreisspiegel(null);
        try {
          const s = await fetchPipelineStatus(result.pipeline_id);
          // Stale guard: the user may have opened a different tender while
          // this status call was in flight — never overwrite the new state.
          if (currentTenderRef.current !== result.pipeline_id) return result;
          setStatus(s);
        } catch {
          /* status may 404 if the pipeline is not persisted; the tender id
             is still the source of truth for the UI contract endpoints */
        }
        return result;
      } catch (err) {
        // Quota errors rethrow (see above); everything else is surfaced
        // through the generic error banner.
        if (err instanceof ApiError && err.quota) throw err;
        applyError(err);
        return null;
      } finally {
        setWorking(false);
      }
    },
    [applyError],
  );

  const upload = useCallback((file: File) => ingest(file, uploadTender), [ingest]);

  const importTender = useCallback((file: File) => ingest(file, importTenderApi), [ingest]);

  const openTender = useCallback((result: TenderUploadResult) => {
    setTender(result);
    try {
      localStorage.setItem(STORAGE_TENDER_KEY, JSON.stringify(result));
    } catch {
      /* storage full/unavailable — non-fatal */
    }
    setStatus(null);
    setReview(null);
    setPreisspiegel(null);
    setError(null);
    setErrorDetail(null);
  }, []);

  const run = useCallback(
    async (body: RunPipelineRequest) => {
      if (!tenderId) return null;
      const id = tenderId;
      setWorking(true);
      setError(null);
      setErrorDetail(null);
      try {
        const s = await runPipeline(id, body);
        // Stale guard: a slow /run for tender A must not clobber the state
        // of tender B the user opened meanwhile (reliability 2026-12-20).
        if (currentTenderRef.current !== id) return s;
        setStatus(s);
        // A paused run (gate: false) also lands in review-able state: the
        // Preisspiegel (and its gaps) exist from stage "reconciled" on.
        if (s.stage === 'reconciled' || s.stage === 'compliance_checked' || s.stage === 'halted') {
          void refresh();
        }
        return s;
      } catch (err) {
        applyError(err);
        return null;
      } finally {
        if (currentTenderRef.current === id) setWorking(false);
      }
    },
    [tenderId, refresh, applyError],
  );

  const applyVaultFills = useCallback(
    async (reviewer: string) => {
      if (!tenderId) return null;
      const id = tenderId;
      setWorking(true);
      setError(null);
      setErrorDetail(null);
      try {
        const result = await applyVaultFillsApi(id, { reviewer: reviewer.trim() });
        if (currentTenderRef.current === id) void refresh();
        return result;
      } catch (err) {
        applyError(err);
        return null;
      } finally {
        if (currentTenderRef.current === id) setWorking(false);
      }
    },
    [tenderId, refresh, applyError],
  );

  const approve = useCallback(
    async (reviewer: string) => {
      if (!tenderId) return false;
      const id = tenderId;
      setWorking(true);
      setError(null);
      setErrorDetail(null);
      try {
        const s = await approvePipeline(id, { reviewer });
        if (currentTenderRef.current !== id) return true;
        setStatus(s);
        void refresh();
        return true;
      } catch (err) {
        applyError(err);
        return false;
      } finally {
        if (currentTenderRef.current === id) setWorking(false);
      }
    },
    [tenderId, refresh, applyError],
  );

  const exportOnlv = useCallback(async () => {
    if (!tenderId) return null;
    const id = tenderId;
    setWorking(true);
    setError(null);
    setErrorDetail(null);
    try {
      const result = await exportTender(id, {
        approved_by: review?.priced_lv?.approved_by ?? '',
        approved_at: review?.priced_lv?.approved_at ?? new Date().toISOString(),
      });
      if (currentTenderRef.current === id) void refresh();
      return result;
    } catch (err) {
      // The 402 quota gate (tender_limit_reached) is an actionable upgrade
      // state, not a failure: rethrow it so the screen can render its own
      // Tarif-Upgrade panel instead of the generic error banner.
      if (err instanceof ApiError && err.quota) throw err;
      applyError(err);
      return null;
    } finally {
      if (currentTenderRef.current === id) setWorking(false);
    }
  }, [tenderId, review, refresh, applyError]);

  const clear = useCallback(() => {
    setTender(null);
    setStatus(null);
    setReview(null);
    setPreisspiegel(null);
    setError(null);
    setErrorDetail(null);
    try {
      localStorage.removeItem(STORAGE_TENDER_KEY);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    if (tender) void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tender?.tender_id]);

  const value = useMemo<PipelineContextValue>(() => {
    const report = review?.report ?? status?.report ?? null;
    const pricedLv = review?.priced_lv ?? null;
    const blocked = report ? exportBlocked(report) : false;
    return {
      tender,
      status,
      review,
      preisspiegel,
      loading,
      working,
      error,
      errorDetail,
      stage: status?.stage ?? tender?.stage ?? null,
      halted: status?.halted ?? false,
      report,
      pricedLv,
      suppliers: review?.suppliers ?? preisspiegel?.suppliers ?? [],
      blocked,
      approvedBy: pricedLv?.approved_by ?? null,
      approvedAt: pricedLv?.approved_at ?? null,
      exportReady: status?.export_ready ?? false,
      upload,
      importTender,
      openTender,
      run,
      applyVaultFills,
      approve,
      exportOnlv,
      refresh,
      clear,
    };
  }, [
    tender,
    status,
    review,
    preisspiegel,
    loading,
    working,
    error,
    errorDetail,
    upload,
    importTender,
    openTender,
    run,
    applyVaultFills,
    approve,
    exportOnlv,
    refresh,
    clear,
  ]);

  return <PipelineContext.Provider value={value}>{children}</PipelineContext.Provider>;
}

export function usePipeline(): PipelineContextValue {
  const ctx = useContext(PipelineContext);
  if (!ctx) throw new Error('usePipeline must be used inside <PipelineProvider>');
  return ctx;
}
