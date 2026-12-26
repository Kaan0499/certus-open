import { useEffect, useRef, useState } from 'react';
import { FileText, RefreshCw } from 'lucide-react';
import { ApiError, fetchAwards, type AwardRecordView } from '@/api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { formatDate, formatEur } from '@/lib/format';
import { t } from '@/lib/i18n';
import { SkeletonRows } from '@/components/shared/SkeletonRows';
import { cn } from '@/lib/utils';

/**
 * RecentAwardsCard — "Zuschläge in dieser Region".
 *
 * Calls GET /api/v1/intelligence/awards filtered by a NUTS-2 region code
 * (e.g. "AT22") and renders the most recent award records: when the award
 * was made, the Leistung, winner, contracting authority and value. Re-fetches
 * when the ``region`` prop changes (the per-state landscape view).
 *
 * Drill-down: every award whose winner has been entity-resolved (the API
 * returns ``winner_entity_id``) renders the winner as a button; the parent
 * passes ``onSelect`` to open the ContractorDrawer for that winner. The
 * fetched rows are ALSO reported via ``onResult`` so the parent can build
 * the drawer's compare candidates from the other winners of this region
 * (and ``null`` on failure, so a failed refetch never leaves stale
 * candidates behind). ``onResult`` is kept in a ref (like CompetitorsPanel)
 * so an inline callback never re-triggers the fetch.
 *
 * Cookie-auth like all intelligence endpoints; states are honest German
 * error/empty messages (network-down, 401, backend-not-configured).
 */

const AWARDS_HEADERS = [
  { key: 'date', label: t('awards.col.date'), align: 'right' as const },
  { key: 'title', label: t('awards.col.title'), align: 'left' as const },
  { key: 'winner', label: t('market.stat.contractors'), align: 'left' as const },
  { key: 'authority', label: t('market.stat.authorities'), align: 'left' as const },
  { key: 'value', label: t('awards.col.value'), align: 'right' as const },
];

export interface RecentAwardsCardProps {
  /** NUTS-2 region code, e.g. "AT22" (Steiermark). */
  region: string;
  /** Max awards returned (server caps at 200). */
  limit?: number;
  /** Override the card title (screen copy stays German). */
  title?: string;
  /** Fired with the fetched rows (drill-down compare candidates); null on error. */
  onResult?: (awards: AwardRecordView[] | null) => void;
  /** Fired when a resolved winner is clicked (open the ContractorDrawer). */
  onSelect?: (award: AwardRecordView) => void;
}

export function RecentAwardsCard({
  region,
  limit = 20,
  title = t('awards.defaultTitle'),
  onResult,
  onSelect,
}: RecentAwardsCardProps) {
  const [awards, setAwards] = useState<AwardRecordView[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  // onResult in a ref: an inline parent callback must not re-run the fetch.
  // Assigned in an effect (never during render): every reader of this ref
  // runs inside async callbacks that execute after effects flush.
  const onResultRef = useRef(onResult);
  useEffect(() => {
    onResultRef.current = onResult;
  }, [onResult]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setFailed(false);
      setErrorMessage(null);
      setErrorDetail(null);
      try {
        const rows = await fetchAwards({ region, limit });
        if (cancelled) return;
        setAwards(rows);
        onResultRef.current?.(rows);
      } catch (err) {
        if (cancelled) return;
        setFailed(true);
        // A failed refetch must not leave the parent holding stale
        // region awards as drill-down candidates.
        onResultRef.current?.(null);
        if (err instanceof ApiError) {
          if (err.status === 0) {
            setErrorMessage(t('error.network'));
            setErrorDetail(null);
          } else if (err.status === 401) {
            setErrorMessage(t('awards.errAuth'));
            setErrorDetail(err.message === 'network' ? null : err.message);
          } else if (err.status === 503) {
            setErrorMessage(t('market.error.unavailable'));
            setErrorDetail(err.message === 'network' ? null : err.message);
          } else {
            setErrorMessage(t('awards.errHttp').replace('{status}', String(err.status)));
            setErrorDetail(err.message === 'network' ? null : err.message);
          }
        } else {
          setErrorMessage(t('awards.errUnexpected'));
          setErrorDetail(err instanceof Error ? err.message : null);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [region, limit, attempt]);

  return (
    <Card className="border-rule bg-surface">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold text-ink">
          <FileText className="size-4 text-ink-2" aria-hidden />
          {title}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">{t('awards.desc')}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3 px-4 pb-4">
        {failed && (
          <Alert variant="destructive">
            <AlertTitle>{errorMessage ?? t('common.error')}</AlertTitle>
            {errorDetail && (
              <AlertDescription className="font-mono text-[12px] break-all">
                {errorDetail}
              </AlertDescription>
            )}
          </Alert>
        )}

        {failed && (
          <div>
            <Button
              variant="outline"
              size="sm"
              type="button"
              onClick={() => setAttempt((a) => a + 1)}
            >
              <RefreshCw className="size-3.5" aria-hidden />
              {t('common.retry')}
            </Button>
          </div>
        )}

        {!failed && loading && !awards && (
          <Table aria-label={t('awards.loadingAria')} aria-busy="true">
            <TableHeader>
              <TableRow>
                {AWARDS_HEADERS.map((h) => (
                  <TableHead
                    key={h.key}
                    scope="col"
                    className={h.align === 'right' ? 'text-right' : undefined}
                  >
                    {h.label}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              <SkeletonRows rows={4} cols={5} />
            </TableBody>
          </Table>
        )}

        {!failed && !loading && awards && awards.length === 0 && (
          <div className="grid gap-1 rounded-md border border-dashed border-rule px-4 py-8 text-center">
            <p className="text-[13px] font-medium text-ink">{t('awards.emptyTitle')}</p>
            <p className="text-xs text-ink-2">{t('awards.emptyBody')}</p>
          </div>
        )}

        {!failed && !loading && awards && awards.length > 0 && (
          <div className="overflow-x-auto rounded-md border border-rule">
            <Table aria-label={t('awards.tableAria')}>
              <TableHeader>
                <TableRow>
                  {AWARDS_HEADERS.map((h) => (
                    <TableHead
                      key={h.key}
                      scope="col"
                      className={cn('h-9 bg-surface', h.align === 'right' && 'text-right')}
                    >
                      {h.label}
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {awards.map((a, i) => {
                  const winnerId = a.winner_entity_id;
                  const winnerName = a.winner_name;
                  // Only resolved winners can open a profile; unresolved rows
                  // (winner_entity_id null) stay plain text.
                  const drillable = onSelect != null && winnerId != null && winnerName != null;
                  return (
                    <TableRow key={a.notice_id ?? `${a.tender_title}-${i}`}>
                      <TableCell className="data-number text-right text-[12px] whitespace-nowrap text-ink-2">
                        {formatDate(a.award_date)}
                      </TableCell>
                      <TableCell className="max-w-80">
                        <span
                          className="block truncate text-[13px] font-medium text-ink"
                          title={a.tender_title}
                        >
                          {a.tender_title}
                        </span>
                      </TableCell>
                      <TableCell className="max-w-64">
                        {drillable ? (
                          <button
                            type="button"
                            aria-label={t('market.profileAria').replace('{name}', winnerName)}
                            title={winnerName}
                            onClick={() => onSelect?.(a)}
                            className="block w-full truncate rounded-sm text-left text-[13px] text-ink underline-offset-2 transition-colors hover:underline focus-ring"
                          >
                            {winnerName}
                          </button>
                        ) : (
                          <span
                            className="block truncate text-[13px] text-ink"
                            title={a.winner_name ?? '—'}
                          >
                            {a.winner_name ?? '—'}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="max-w-64">
                        <span
                          className="block truncate text-[12px] text-ink-2"
                          title={a.authority_name ?? '—'}
                        >
                          {a.authority_name ?? '—'}
                        </span>
                      </TableCell>
                      <TableCell className="data-number text-right">
                        {formatEur(a.award_value)}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        )}

        {!failed && !loading && awards && awards.length > 0 && (
          <p className="text-[11px] text-ink-3">{t('awards.sourceNote')}</p>
        )}
      </CardContent>
    </Card>
  );
}
