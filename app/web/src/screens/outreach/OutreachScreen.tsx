import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Bell,
  CircleCheck,
  CircleDashed,
  CircleSlash,
  CircleX,
  Clock,
  FileText,
  Loader2,
  MailOpen,
  RefreshCw,
  Send,
  TriangleAlert,
  type LucideIcon,
} from 'lucide-react';
import {
  ApiError,
  fetchEmailOutbox,
  fetchPipelineRequests,
  fetchPricingRfqDrafts,
  sendReminder,
} from '@/api';
import type {
  OutboxOverviewResponse,
  OutreachOverviewResponse,
  PricingRfqDraft,
  RequestStatusValue,
} from '@/api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { formatDate } from '@/lib/format';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { SkeletonRows } from '@/components/shared/SkeletonRows';
import { StatCell } from '@/components/shared/StatCell';
import { formatCount } from '@/screens/pipeline/format';
import { usePipeline } from '@/state/PipelineContext';

/**
 * Outreach dashboard — "Preisanfragen". Top section: the org's pricing-RFQ
 * drafts (created by the price engine via POST /pricing/rfq) with the honest
 * note that dispatch stays MANUAL here. The request table below rehydrates
 * the pipeline's requests; on any fetch failure this screen renders the
 * honest error state and never fabricates data. The real counts and request
 * ids come from usePipeline(). A quiet "Ausgehende E-Mails" section mirrors
 * the T04 email outbox (GET /email/outbox, single fetch on load — no polling):
 * pending/failed counts plus the gate state; dispatch itself stays the
 * operator-gated POST /outbound/dispatch action, so its affordance is a
 * disabled button that only EXPLAINS the gate. Swiss Ledger register: no
 * brand accent, hairline ledger rows, status as tint + icon + German label.
 */

function statusLabel(status: RequestStatusValue): string {
  return t(`outreach.status.${status}`);
}

// Keys mirror the API's lowercase RequestStatus values
// (spec/contracts/supplier.py). UPPERCASE keys never matched the wire format
// and made StatusChip destructure undefined — crashing the whole screen
// (visual E2E 2026-12-20: any user opening "Anfragen" with dispatched
// requests hit a blank page).
const STATUS_CHIP: Record<RequestStatusValue, { icon: LucideIcon; cls: string }> = {
  draft: { icon: FileText, cls: 'border border-rule text-ink-2' },
  sent: { icon: Send, cls: 'bg-accent text-ink' },
  opened: { icon: MailOpen, cls: 'border border-rule text-ink-2' },
  responded: { icon: CircleCheck, cls: 'bg-ok-bg text-ok' },
  declined: { icon: CircleSlash, cls: 'bg-warn-bg text-warn' },
  expired: { icon: Clock, cls: 'bg-warn-bg text-warn' },
  failed: { icon: CircleX, cls: 'bg-ko-bg text-ko' },
};

const FALLBACK_CHIP: { icon: LucideIcon; cls: string } = {
  icon: CircleDashed,
  cls: 'border border-rule text-ink-2',
};

function StatusChip({ status }: { status: RequestStatusValue }) {
  // A status the frontend does not know yet must degrade to a neutral chip,
  // never crash the screen (a backend enum extension would otherwise blank
  // the whole Anfragen page again).
  const { icon: Icon, cls } = STATUS_CHIP[status] ?? FALLBACK_CHIP;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-xs font-medium',
        cls,
      )}
    >
      <Icon className="size-3.5 shrink-0" aria-hidden />
      {statusLabel(status)}
    </span>
  );
}

type FetchState = 'idle' | 'loading' | 'ok' | 'failed';

interface Row {
  request_id: string;
  status: RequestStatusValue;
  due_at: string | null;
  subject: string | null;
}

interface RemindNote {
  tone: 'ok' | 'error';
  message: string;
  detail: string | null;
}

interface RemindState {
  sending: boolean;
  note: RemindNote | null;
}

function overviewErrorBanner(
  status: number | null,
  detail: string | null,
): { message: string; detail: string | null } | null {
  const mono = detail && detail !== 'network' ? detail : null;
  if (status === 0) return { message: t('error.network'), detail: mono };
  if (status === 404) return { message: t('outreach.errors.overviewUnavailable'), detail: mono };
  return { message: t('outreach.errors.overviewLoad'), detail: mono };
}

export function OutreachScreen() {
  const navigate = useNavigate();
  const { tender, status, loading, working, refresh } = usePipeline();

  const hasTender = Boolean(tender || status);
  const tenderId = tender?.tender_id ?? status?.pipeline_id ?? null;
  // (request_ids from status are no longer used as a fallback source —
  // see the `rows` note below on why fabrication was removed.)

  const [fetchState, setFetchState] = useState<FetchState>('idle');
  const [overview, setOverview] = useState<OutreachOverviewResponse | null>(null);
  const [fetchStatus, setFetchStatus] = useState<number | null>(null);
  const [fetchDetail, setFetchDetail] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [remind, setRemind] = useState<Record<string, RemindState>>({});

  const [drafts, setDrafts] = useState<PricingRfqDraft[] | null>(null);
  const [draftsState, setDraftsState] = useState<FetchState>('loading');
  const [draftsDetail, setDraftsDetail] = useState<string | null>(null);

  const [outbox, setOutbox] = useState<OutboxOverviewResponse | null>(null);
  const [outboxState, setOutboxState] = useState<FetchState>('idle');
  const [outboxDetail, setOutboxDetail] = useState<string | null>(null);

  // Org-level drafts (pricing engine) — independent of the loaded tender.
  useEffect(() => {
    let cancelled = false;
    fetchPricingRfqDrafts()
      .then((res) => {
        if (cancelled) return;
        setDrafts(res.drafts);
        setDraftsState('ok');
        setDraftsDetail(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setDrafts(null);
        setDraftsState('failed');
        setDraftsDetail(
          err instanceof ApiError && err.message && err.message !== 'network' ? err.message : null,
        );
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  // Email outbox (T04) — one fetch per load/reload, never a background poll.
  useEffect(() => {
    let cancelled = false;
    setOutboxState('loading');
    fetchEmailOutbox()
      .then((res) => {
        if (cancelled) return;
        setOutbox(res);
        setOutboxState('ok');
        setOutboxDetail(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setOutbox(null);
        setOutboxState('failed');
        setOutboxDetail(
          err instanceof ApiError && err.message && err.message !== 'network' ? err.message : null,
        );
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  useEffect(() => {
    if (!tenderId) return;
    let cancelled = false;
    setFetchState('loading');
    fetchPipelineRequests(tenderId)
      .then((o) => {
        if (cancelled) return;
        setOverview(o);
        setFetchState('ok');
        setFetchStatus(null);
        setFetchDetail(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setOverview(null);
        setFetchState('failed');
        setFetchStatus(err instanceof ApiError ? err.status : null);
        setFetchDetail(err instanceof Error && err.message ? err.message : null);
      });
    return () => {
      cancelled = true;
    };
  }, [tenderId, attempt]);

  const reload = () => {
    setDraftsState('loading');
    setAttempt((a) => a + 1);
    void refresh();
  };

  const onRemind = async (requestId: string) => {
    if (remind[requestId]?.sending) return;
    setRemind((prev) => ({ ...prev, [requestId]: { sending: true, note: null } }));
    try {
      await sendReminder(requestId);
      setRemind((prev) => ({
        ...prev,
        [requestId]: {
          sending: false,
          note: { tone: 'ok', message: t('outreach.remindOk'), detail: null },
        },
      }));
    } catch (err) {
      const statusCode = err instanceof ApiError ? err.status : null;
      const detail =
        err instanceof Error && err.message && err.message !== 'network' ? err.message : null;
      let message = t('outreach.remindFailed');
      if (statusCode === 404) message = t('outreach.remindUnavailable');
      else if (statusCode === 0) message = t('error.network');
      setRemind((prev) => ({
        ...prev,
        [requestId]: { sending: false, note: { tone: 'error', message, detail } },
      }));
    }
  };

  const fetchedRows = overview?.requests ?? null;
  // Reliability 2026-12-20: while loading, the `busy` table (below) renders
  // instead of `rows`. When the overview fetch FAILED, the old fallback
  // fabricated one row per request id with status 'sent' — claiming price
  // requests were dispatched when the app had NO data (contradicting the
  // component's own docstring). Failure now renders the error banner plus
  // an honest empty table (the error banner explains why it is empty).
  const rows: Row[] = fetchedRows
    ? fetchedRows.map((r) => ({
        request_id: r.request_id,
        status: r.status,
        due_at: r.due_at,
        subject: r.subject,
      }))
    : [];

  const banner = fetchState === 'failed' ? overviewErrorBanner(fetchStatus, fetchDetail) : null;
  const busy = fetchState === 'loading';

  const outboxQueued = outbox?.entries.filter((e) => e.status === 'queued').length ?? 0;
  const outboxFailed = outbox?.entries.filter((e) => e.status === 'failed').length ?? 0;

  if (!hasTender) {
    if (loading) {
      return (
        <div className="flex items-center gap-2 py-10 text-sm text-ink-2">
          <Loader2 className="size-4 animate-spin text-ink-2" aria-hidden />
          <span>{t('common.loading')}</span>
        </div>
      );
    }
    return (
      <div className="mx-auto grid max-w-md gap-4">
        <Card className="border-rule bg-surface">
          <CardContent className="grid gap-2 px-6 py-10 text-center">
            <p className="font-display text-lg font-semibold text-ink">
              {t('outreach.noTender.title')}
            </p>
            <p className="text-sm text-ink-2">{t('outreach.noTender.body')}</p>
            <div className="mt-2 flex justify-center">
              <Button size="sm" onClick={() => navigate('/upload')}>
                {t('outreach.noTender.cta')}
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="grid gap-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="grid gap-1">
          <h1 className="font-display text-xl font-semibold text-ink">{t('outreach.title')}</h1>
          <p className="text-[13px] text-ink-2">{t('outreach.subtitle')}</p>
        </div>
        <Button variant="outline" size="sm" onClick={reload} disabled={busy || working || loading}>
          <RefreshCw
            className={cn('size-3.5', (busy || working || loading) && 'animate-spin')}
            aria-hidden
          />
          {t('pipeline.refresh')}
        </Button>
      </header>

      <Card
        className="overflow-hidden border-rule bg-surface"
        data-testid="outreach-drafts-section"
      >
        <CardHeader className="gap-1 px-4 py-3">
          <CardTitle className="font-display text-[13px] font-semibold text-ink">
            {t('outreach.drafts.title')}
          </CardTitle>
          <CardDescription className="text-xs text-ink-2">
            {t('outreach.drafts.note')}
          </CardDescription>
        </CardHeader>
        {draftsState === 'loading' ? (
          <div className="grid gap-2 px-4 pb-4" aria-busy="true" aria-label={t('common.loading')}>
            {[0, 1, 2].map((i) => (
              <div
                key={i}
                className="h-3 animate-pulse rounded-sm bg-muted"
                style={{ width: `${70 - i * 15}%` }}
              />
            ))}
          </div>
        ) : draftsState === 'failed' ? (
          <div className="px-3 pb-3">
            <Alert variant="destructive">
              <TriangleAlert className="size-4" aria-hidden />
              <AlertTitle>{t('outreach.drafts.loadError')}</AlertTitle>
              {draftsDetail && (
                <AlertDescription className="font-mono text-[12px] break-all">
                  {draftsDetail}
                </AlertDescription>
              )}
            </Alert>
          </div>
        ) : (drafts?.length ?? 0) === 0 ? (
          <div className="grid justify-items-center gap-2 px-4 pb-6 pt-1 text-center">
            <p className="text-sm text-ink-2">{t('outreach.drafts.empty')}</p>
            <Button
              variant="outline"
              size="sm"
              className="mt-1"
              onClick={() => navigate('/pricing')}
            >
              {t('home.engine.cta')}
            </Button>
          </div>
        ) : (
          <ul className="grid gap-px bg-rule">
            {drafts!.map((draft) => (
              <li
                key={draft.request_id}
                data-testid="outreach-draft-item"
                className="bg-surface px-4 py-2.5"
              >
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="text-sm font-medium text-ink">{draft.position_text}</span>
                  <StatusChip status="draft" />
                </div>
                <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-ink-2">
                  {draft.gaeb_code && (
                    <span className="data-number font-mono text-[11px]">{draft.gaeb_code}</span>
                  )}
                  <span>{formatDate(draft.created_at)}</span>
                </p>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card
        className="overflow-hidden border-rule bg-surface"
        data-testid="outreach-outbox-section"
      >
        <CardHeader className="flex flex-wrap items-start justify-between gap-2 px-4 py-3">
          <div className="grid gap-1">
            <CardTitle className="font-display text-[13px] font-semibold text-ink">
              {t('outreach.outbox.title')}
            </CardTitle>
            <CardDescription className="text-xs text-ink-2">
              {t('outreach.outbox.desc')}
            </CardDescription>
          </div>
          <Tooltip>
            <TooltipTrigger asChild>
              <span data-testid="outreach-dispatch-gate" className="inline-flex">
                <Button variant="outline" size="sm" disabled>
                  <Send className="size-3.5" aria-hidden />
                  {t('outreach.outbox.dispatch')}
                </Button>
              </span>
            </TooltipTrigger>
            <TooltipContent>
              {outbox?.dispatch_enabled
                ? t('outreach.outbox.dispatchOperator')
                : t('outreach.outbox.dispatchDisabled')}
            </TooltipContent>
          </Tooltip>
        </CardHeader>
        {outboxState === 'loading' ? (
          <div className="grid gap-2 px-4 pb-4" aria-busy="true" aria-label={t('common.loading')}>
            {[0, 1].map((i) => (
              <div
                key={i}
                className="h-3 animate-pulse rounded-sm bg-muted"
                style={{ width: `${55 - i * 20}%` }}
              />
            ))}
          </div>
        ) : outboxState === 'failed' ? (
          <div className="px-3 pb-3">
            <Alert variant="destructive">
              <TriangleAlert className="size-4" aria-hidden />
              <AlertTitle>{t('outreach.outbox.loadError')}</AlertTitle>
              {outboxDetail && (
                <AlertDescription className="font-mono text-[12px] break-all">
                  {outboxDetail}
                </AlertDescription>
              )}
            </Alert>
          </div>
        ) : (outbox?.entries.length ?? 0) === 0 ? (
          <p className="px-4 pb-4 text-sm text-ink-2">{t('outreach.outbox.empty')}</p>
        ) : (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 pb-4 text-sm">
            <span className="inline-flex items-center gap-1.5">
              <Clock className="size-3.5 shrink-0 text-ink-2" aria-hidden />
              <span className="text-ink-2">{t('outreach.outbox.queued')}</span>
              <span className="data-number font-mono text-ink">{outboxQueued}</span>
            </span>
            {outboxFailed > 0 && (
              <span className="inline-flex items-center gap-1.5 rounded-sm bg-ko-bg px-1.5 py-0.5 text-xs font-medium text-ko">
                <CircleX className="size-3.5 shrink-0" aria-hidden />
                {t('outreach.outbox.failed')}:{' '}
                <span className="data-number font-mono">{outboxFailed}</span>
              </span>
            )}
          </div>
        )}
      </Card>

      <Card className="overflow-hidden border-rule bg-surface">
        <div className="grid grid-cols-2 gap-px bg-rule sm:grid-cols-4">
          <StatCell
            label={t('pipeline.stats.requests')}
            value={formatCount(status?.request_count)}
          />
          <StatCell label={t('pipeline.stats.replies')} value={formatCount(status?.quote_count)} />
        </div>
        <div className="hairline-t flex flex-wrap items-center gap-x-3 gap-y-1.5 bg-surface px-3 py-2.5">
          <span className="text-xs text-ink-2">{t('outreach.hint.pipeline')}</span>
          <Button variant="outline" size="sm" onClick={() => navigate('/pipeline')}>
            {t('outreach.cta.pipeline')}
          </Button>
        </div>
      </Card>

      <Card className="overflow-hidden overflow-x-auto border-rule bg-surface">
        <CardHeader className="gap-1 px-4 py-3">
          <CardTitle className="font-display text-[13px] font-semibold text-ink">
            {t('outreach.requests.title')}
          </CardTitle>
          <CardDescription className="text-xs text-ink-2">
            {t('outreach.requests.desc')}
          </CardDescription>
        </CardHeader>

        {banner && (
          <div className="px-3 pb-3">
            <Alert variant="destructive">
              <TriangleAlert className="size-4" aria-hidden />
              <AlertTitle>{banner.message}</AlertTitle>
              {banner.detail && (
                <AlertDescription className="font-mono text-[12px] break-all">
                  {banner.detail}
                </AlertDescription>
              )}
            </Alert>
          </div>
        )}

        {busy ? (
          <Table aria-label={t('outreach.table.loadingAria')} aria-busy="true">
            <TableHeader>
              <TableRow>
                <TableHead scope="col" className="h-9">
                  {t('outreach.col.requestId')}
                </TableHead>
                <TableHead scope="col" className="h-9">
                  {t('common.status')}
                </TableHead>
                <TableHead scope="col" className="h-9">
                  {t('outreach.col.due')}
                </TableHead>
                <TableHead scope="col" className="h-9">
                  {t('outreach.col.subject')}
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <SkeletonRows rows={6} cols={4} />
            </TableBody>
          </Table>
        ) : rows.length === 0 ? (
          <div className="grid justify-items-center gap-2 px-6 py-10 text-center">
            <p className="font-display text-base font-semibold text-ink">
              {t('outreach.requests.empty')}
            </p>
            <p className="max-w-md text-sm text-ink-2">{t('outreach.requests.emptyHint')}</p>
            <Button
              variant="outline"
              size="sm"
              className="mt-2"
              onClick={() => navigate('/pipeline')}
            >
              {t('outreach.cta.pipeline')}
            </Button>
          </div>
        ) : (
          <Table aria-label={t('outreach.table.aria')}>
            <TableHeader>
              <TableRow>
                <TableHead scope="col" className="h-9">
                  {t('outreach.col.requestId')}
                </TableHead>
                <TableHead scope="col" className="h-9">
                  {t('common.status')}
                </TableHead>
                <TableHead scope="col" className="h-9">
                  {t('outreach.col.due')}
                </TableHead>
                <TableHead scope="col" className="h-9">
                  {t('outreach.col.subject')}
                </TableHead>
                {fetchedRows != null && (
                  <TableHead scope="col" className="h-9">
                    <span className="sr-only">{t('outreach.col.actions')}</span>
                  </TableHead>
                )}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.request_id}>
                  <TableCell className="data-number px-2 py-1.5 font-mono text-[12px]">
                    {row.request_id}
                  </TableCell>
                  <TableCell className="px-2 py-1.5">
                    <StatusChip status={row.status} />
                  </TableCell>
                  <TableCell className="data-number px-2 py-1.5 text-[12px]">
                    {row.due_at ? formatDate(row.due_at) : '—'}
                  </TableCell>
                  <TableCell className="px-2 py-1.5 text-[12px]">
                    {row.subject ?? <span className="text-ink-3">—</span>}
                  </TableCell>
                  {fetchedRows != null && (
                    <TableCell className="px-2 py-1.5">
                      <div className="grid justify-items-start gap-1">
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => void onRemind(row.request_id)}
                          disabled={remind[row.request_id]?.sending}
                        >
                          {remind[row.request_id]?.sending ? (
                            <Loader2 className="size-3.5 animate-spin" aria-hidden />
                          ) : (
                            <Bell className="size-3.5" aria-hidden />
                          )}
                          {t('outreach.remind')}
                        </Button>
                        {remind[row.request_id]?.note && (
                          <span className="grid gap-0.5">
                            <span
                              className={cn(
                                'text-[11px]',
                                remind[row.request_id]?.note?.tone === 'ok' ? 'text-ok' : 'text-ko',
                              )}
                            >
                              {remind[row.request_id]?.note?.message}
                            </span>
                            {remind[row.request_id]?.note?.detail && (
                              <span className="font-mono text-[11px] break-all text-ink-2">
                                {remind[row.request_id]?.note?.detail}
                              </span>
                            )}
                          </span>
                        )}
                      </div>
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
    </div>
  );
}
