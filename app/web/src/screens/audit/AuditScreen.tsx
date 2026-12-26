import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { BadgeCheck, Clock, FileSearch, RefreshCw, ScrollText, TriangleAlert } from 'lucide-react';
import { ApiError, fetchLedger } from '@/api';
import { REVIEW_CONFIDENCE_THRESHOLD, type LedgerEntry } from '@/types/contracts';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-styles';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Table, TableBody, TableCell, TableRow } from '@/components/ui/table';
import { EventBadge } from '@/components/shared/StatusIndicators';
import { formatConfidence, formatStampDate, plural } from '@/lib/format';
import { germanError, t } from '@/lib/i18n';
import { formatCount } from '@/screens/pipeline/format';
import { cn } from '@/lib/utils';
import { EventFilter, type EventFilterValue } from './EventFilter';
import {
  AuditSkeletonRows,
  AuditTableHeader,
  SummaryCell,
  TooltipListCell,
  reviewerName,
} from './AuditShared';

function byNewest(a: LedgerEntry, b: LedgerEntry): number {
  return a.ts < b.ts ? 1 : a.ts > b.ts ? -1 : 0;
}

/**
 * Prüfprotokoll — the append-only audit ledger. The Freigaben section is the
 * liability-relevant human-confirmation trail (review_passed), kept unmissable
 * above the dense, filterable table of all entries. The trust group spends no
 * brand accent anywhere.
 */
export function AuditScreen() {
  const [entries, setEntries] = useState<LedgerEntry[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [textFilter, setTextFilter] = useState('');
  const [eventFilter, setEventFilter] = useState<EventFilterValue>('all');

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setFailed(false);
    fetchLedger()
      .then((data) => {
        if (cancelled) return;
        setEntries(data ?? []);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        // 404 = the ledger file does not exist yet: the protocol simply has
        // not started — that is the empty state, not an error.
        if (err instanceof ApiError && err.status === 404) {
          setEntries([]);
          return;
        }
        const g = germanError(err);
        setErrorMessage(g.message);
        setErrorDetail(g.detail);
        setFailed(true);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  const reload = () => setAttempt((a) => a + 1);

  const approvals = useMemo(
    () => (entries ?? []).filter((e) => e.event === 'review_passed').sort(byNewest),
    [entries],
  );

  const visible = useMemo(() => {
    if (!entries) return [];
    const query = textFilter.trim().toLowerCase();
    return entries
      .filter((e) => eventFilter === 'all' || e.event === eventFilter)
      .filter((e) => {
        if (!query) return true;
        return (
          e.summary.toLowerCase().includes(query) ||
          e.agent_id.toLowerCase().includes(query) ||
          e.task_id.toLowerCase().includes(query)
        );
      })
      .sort(byNewest);
  }, [entries, textFilter, eventFilter]);

  const newestTs = useMemo(() => {
    if (!entries || entries.length === 0) return null;
    return entries.reduce((max, e) => (e.ts > max ? e.ts : max), entries[0].ts);
  }, [entries]);

  return (
    <div className="grid gap-6">
      {/* ---------------------------------------------------------------- */}
      {/* Kopf                                                             */}
      {/* ---------------------------------------------------------------- */}
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="grid min-w-0 gap-1">
          <h1 className="font-display text-xl font-semibold text-ink">{t('audit.title')}</h1>
          <p className="max-w-2xl text-[13px] leading-snug text-ink-2">{t('audit.subtitle')}</p>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          {newestTs && (
            <span className="text-xs text-ink-3">
              {t('audit.updated')}: <span className="data-number">{formatStampDate(newestTs)}</span>
            </span>
          )}
          <Button variant="outline" size="sm" onClick={reload} disabled={loading}>
            <RefreshCw className={cn('size-3.5', loading && 'animate-spin')} aria-hidden />
            {t('pipeline.refresh')}
          </Button>
        </div>
      </header>

      {failed ? (
        <Alert variant="destructive" data-testid="audit-error">
          <TriangleAlert className="size-4" aria-hidden />
          <AlertTitle>{errorMessage}</AlertTitle>
          {errorDetail && (
            <AlertDescription className="font-mono text-[12px] break-all">
              {errorDetail}
            </AlertDescription>
          )}
          <Button
            variant="outline"
            size="sm"
            className="col-start-2 mt-2 w-fit"
            onClick={reload}
            disabled={loading}
          >
            {t('common.retry')}
          </Button>
        </Alert>
      ) : loading ? (
        <Card className="overflow-hidden overflow-x-auto border-rule bg-surface">
          <Table aria-label={t('audit.loadingAria')} aria-busy="true">
            <AuditTableHeader />
            <TableBody>
              <AuditSkeletonRows rows={8} cols={9} />
            </TableBody>
          </Table>
        </Card>
      ) : entries == null || entries.length === 0 ? (
        <Card className="border-rule bg-surface" data-testid="audit-empty">
          <CardContent className="grid justify-items-center gap-2 px-6 py-14 text-center">
            <ScrollText className="size-8 text-ink-3" aria-hidden />
            <p className="font-display text-lg font-semibold tracking-wide">
              {t('audit.empty.title')}
            </p>
            <p className="max-w-md text-[13px] leading-snug text-ink-2">{t('audit.empty.body')}</p>
            <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
              <Link to="/pipeline" className={buttonVariants({ size: 'sm' })}>
                {t('compliance.notRun.action')}
              </Link>
              <Button variant="outline" size="sm" onClick={reload}>
                {t('pipeline.refresh')}
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : (
        <>
          {/* ------------------------------------------------------------ */}
          {/* Freigaben — der Haftungs-Nachweis                             */}
          {/* ------------------------------------------------------------ */}
          <section aria-label={t('audit.approvals.title')} className="grid gap-2">
            <div className="flex flex-wrap items-baseline justify-between gap-2 px-1">
              <h2 className="text-[13px] font-semibold text-ink-2">{t('audit.approvals.title')}</h2>
              {approvals.length > 0 && (
                <span className="text-[12px] text-ink-2">
                  <span className="data-number">{formatCount(approvals.length)}</span>{' '}
                  {plural(
                    approvals.length,
                    t('audit.approvals.countOne'),
                    t('audit.approvals.countMany'),
                  )}
                </span>
              )}
            </div>
            {approvals.length === 0 ? (
              <Card className="border-rule bg-surface" data-testid="approvals-empty">
                <CardContent className="px-4 py-4 text-[13px] leading-snug text-ink-2">
                  {t('audit.approvals.empty')}
                </CardContent>
              </Card>
            ) : (
              <Card className="overflow-hidden border-rule bg-surface">
                <ol className="divide-y divide-rule">
                  {approvals.map((entry) => (
                    <ApprovalRow key={entry.id} entry={entry} />
                  ))}
                </ol>
              </Card>
            )}
          </section>

          {/* ------------------------------------------------------------ */}
          {/* Alle Einträge — dichte, filterbare Tabelle                    */}
          {/* ------------------------------------------------------------ */}
          <section aria-label={t('audit.all.title')} className="grid gap-2">
            <div className="flex flex-wrap items-baseline justify-between gap-2 px-1">
              <h2 className="text-[13px] font-semibold text-ink-2">{t('audit.all.title')}</h2>
              <p className="text-[12px] text-ink-2" data-testid="audit-count">
                <span className="data-number font-medium text-ink">
                  {formatCount(visible.length)}
                </span>{' '}
                {t('audit.all.shownOf')}{' '}
                <span className="data-number">{formatCount(entries.length)}</span>{' '}
                {plural(entries.length, t('audit.entry'), t('audit.entries'))}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                value={textFilter}
                onChange={(e) => setTextFilter(e.target.value)}
                placeholder={t('audit.filter.searchPlaceholder')}
                aria-label={t('audit.filter.searchAria')}
                className="max-w-72"
              />
              <EventFilter value={eventFilter} onChange={setEventFilter} />
            </div>
            {visible.length === 0 ? (
              <Card className="border-rule bg-surface" data-testid="audit-filter-empty">
                <CardContent className="grid justify-items-center gap-1.5 px-6 py-10 text-center">
                  <p className="text-[13px] font-medium text-ink">{t('audit.all.empty.title')}</p>
                  <p className="text-[13px] text-ink-2">{t('audit.all.empty.body')}</p>
                </CardContent>
              </Card>
            ) : (
              <Card className="overflow-hidden overflow-x-auto border-rule bg-surface">
                <Table aria-label={t('audit.tableAria')} data-testid="audit-table">
                  <AuditTableHeader />
                  <TableBody>
                    {visible.map((entry) => (
                      <TableRow key={entry.id}>
                        <TableCell className="whitespace-nowrap px-2 py-1.5">
                          <span className="data-number text-[12px] text-ink-2">
                            {formatStampDate(entry.ts)}
                          </span>
                        </TableCell>
                        <TableCell className="px-2 py-1.5">
                          <span className="font-mono text-[12px]">{entry.task_id}</span>
                        </TableCell>
                        <TableCell className="px-2 py-1.5">
                          <span className="font-mono text-[12px] text-ink-2">{entry.agent_id}</span>
                        </TableCell>
                        <TableCell className="px-2 py-1.5">
                          <EventBadge event={entry.event} />
                        </TableCell>
                        <TableCell className="px-2 py-1.5">
                          <SummaryCell summary={entry.summary} />
                        </TableCell>
                        <TableCell className="px-2 py-1.5 text-right">
                          <TooltipListCell
                            label={t('audit.col.decisions')}
                            items={entry.decisions}
                          />
                        </TableCell>
                        <TableCell className="px-2 py-1.5 text-right">
                          <TooltipListCell
                            label={t('audit.col.artifacts')}
                            items={entry.artifacts}
                          />
                        </TableCell>
                        <TableCell className="px-2 py-1.5 text-right">
                          <span
                            className={cn(
                              'data-number text-[12px]',
                              entry.confidence < REVIEW_CONFIDENCE_THRESHOLD
                                ? 'font-medium text-warn'
                                : 'text-ink-2',
                            )}
                          >
                            {formatConfidence(entry.confidence)}
                          </span>
                        </TableCell>
                        <TableCell className="px-2 py-1.5 text-right">
                          <TooltipListCell
                            label={t('audit.col.citations')}
                            items={entry.citations}
                          />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </Card>
            )}
          </section>
        </>
      )}
    </div>
  );
}

/**
 * Eine menschliche Freigabe: Haarlinien-Zeile mit Stempel-Anmutung — Person,
 * Zeitpunkt und Belege auf einen Blick (Tamper-Evidenz durch Präsenz).
 */
function ApprovalRow({ entry }: { entry: LedgerEntry }) {
  return (
    <li data-testid="approval-card" className="px-4 py-3.5 transition-colors hover:bg-muted/50">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="inline-flex items-center gap-2 text-[13px] font-medium text-ink">
          <BadgeCheck className="size-4 shrink-0 text-ok" aria-hidden />
          {t('audit.approval.by').replace('{name}', reviewerName(entry.summary, entry.agent_id))}
        </span>
        <span
          aria-hidden
          className="-rotate-2 rounded-sm border-2 border-ok/60 px-1.5 py-0.5 font-display text-[10px] font-semibold tracking-[0.14em] text-ok uppercase"
        >
          {t('gate.released')}
        </span>
      </div>
      <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-2">
        <span className="inline-flex items-center gap-1">
          <Clock className="size-3.5 text-ink-3" aria-hidden />
          <span className="data-number">{formatStampDate(entry.ts)}</span>
        </span>
        <span className="font-mono text-[11px] text-ink-3">{entry.id}</span>
      </p>
      {(entry.decisions.length > 0 || entry.citations.length > 0) && (
        <div className="hairline-t mt-2.5 grid gap-2.5 pt-2.5">
          {entry.decisions.length > 0 && (
            <div className="grid gap-1">
              <p className="text-[11px] font-medium text-ink-2">{t('audit.col.decisions')}</p>
              <ul className="grid gap-1 text-[13px] leading-snug text-ink">
                {entry.decisions.map((decision, i) => (
                  <li key={i}>{decision}</li>
                ))}
              </ul>
            </div>
          )}
          {entry.citations.length > 0 && (
            <div className="grid gap-1.5">
              <p className="text-[11px] font-medium text-ink-2">{t('audit.approvals.citations')}</p>
              <ul className="flex flex-wrap gap-1.5">
                {entry.citations.map((citation, i) => (
                  <li
                    key={i}
                    className="inline-flex items-center gap-1 rounded-sm border border-rule bg-surface px-1.5 py-0.5 font-mono text-[11px] text-ink-2"
                  >
                    <FileSearch className="size-3 shrink-0 text-ink-3" aria-hidden />
                    {citation}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </li>
  );
}
