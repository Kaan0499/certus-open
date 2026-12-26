import { useEffect, useState } from 'react';
import { CircleCheck, Database, Loader2, RefreshCw, TriangleAlert, TrendingUp } from 'lucide-react';
import { ApiError, fetchVault, parseMoney, seedVaultFromAtlas, type VaultRecord } from '@/api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { SkeletonRows } from '@/components/shared/SkeletonRows';
import { formatDate, formatEur, plural } from '@/lib/format';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';

interface VaultPanelProps {
  /** Bump to re-fetch (after confirm/correct write-backs). */
  reloadToken: number;
}

type FetchState = 'idle' | 'loading' | 'ok' | 'failed';

/** P2 locator line, e.g. "lv-2025.xlsx, S. 3, Zeile 12". */
function provenanceLocator(p: VaultRecord['provenance']): string {
  const parts = [p.doc];
  if (p.page != null) parts.push(`S. ${p.page}`);
  if (p.line != null) parts.push(`Zeile ${p.line}`);
  return parts.join(', ');
}

/** German labels for the known D3 quality codes; unknown codes stay visible. */
const QUALITY_LABEL: Record<string, string> = {
  'user-confirmed': t('vault.quality.userConfirmed'),
  missing_gaeb_code: t('vault.quality.missingGaeb'),
  unit_unknown: t('vault.quality.unitUnknown'),
  price_non_positive: t('vault.quality.priceNonPositive'),
  price_outlier: t('vault.quality.priceOutlier'),
};

type QualityChip = {
  label: string;
  tone: 'ok' | 'info' | 'warn' | 'plain';
  Icon?: typeof CircleCheck;
};

function qualityChip(q: string): QualityChip {
  if (q === 'valorized:none') {
    // Honest no-coverage marker: the price predates the index table.
    return { label: t('vault.quality.valorizedNone'), tone: 'warn', Icon: TriangleAlert };
  }
  if (q.startsWith('index_stale:')) {
    // The index table lags the record's target date (>=2 held quarters).
    return { label: t('vault.quality.indexStale'), tone: 'warn', Icon: TriangleAlert };
  }
  if (q.startsWith('valorized:')) {
    return { label: t('vault.quality.valorized'), tone: 'info', Icon: TrendingUp };
  }
  const label = QUALITY_LABEL[q];
  if (!label) return { label: q, tone: 'plain' };
  if (q === 'user-confirmed') return { label, tone: 'ok', Icon: CircleCheck };
  return { label, tone: 'warn', Icon: TriangleAlert };
}

function QualityBadge({ flag }: { flag: string }) {
  const chip = qualityChip(flag);
  if (chip.tone === 'plain') {
    return (
      <Badge variant="outline" className="px-1.5 py-0 font-mono text-[10px]">
        {chip.label}
      </Badge>
    );
  }
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-0 text-[10px] font-medium whitespace-nowrap',
        chip.tone === 'ok' && 'bg-ok-bg text-ok',
        chip.tone === 'info' && 'bg-info-bg text-info',
        chip.tone === 'warn' && 'bg-warn-bg text-warn',
      )}
    >
      {chip.Icon && <chip.Icon className="size-3 shrink-0" aria-hidden />}
      {chip.label}
    </span>
  );
}

/**
 * Vault panel — the org's priced-position memory (GET /vault). Newest
 * records first; quality flags rendered as chips with icon + label
 * (never color alone). Standalone (not tied to the current pipeline/tender).
 */
export function VaultPanel({ reloadToken }: VaultPanelProps) {
  const [state, setState] = useState<FetchState>('loading');
  const [records, setRecords] = useState<VaultRecord[]>([]);
  const [status, setStatus] = useState<number | null>(null);
  const [detail, setDetail] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [seedBusy, setSeedBusy] = useState(false);
  const [seedNote, setSeedNote] = useState<{ tone: 'ok' | 'error'; message: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchVault()
      .then((v) => {
        if (cancelled) return;
        setRecords(v.records);
        setState('ok');
        setStatus(null);
        setDetail(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setRecords([]);
        setState('failed');
        setStatus(err instanceof ApiError ? err.status : null);
        setDetail(err instanceof Error && err.message ? err.message : null);
      });
    return () => {
      cancelled = true;
    };
  }, [reloadToken, attempt]);

  const reload = () => {
    setState('loading');
    setAttempt((a) => a + 1);
  };

  /**
   * "Aus Atlas befüllen": seed this org's vault from the packaged example
   * atlas (idempotent — skipped entries are reported), then refresh the
   * table in place (attempt bump keeps the rows visible; no skeleton swap).
   */
  const runSeed = async () => {
    if (seedBusy) return;
    setSeedBusy(true);
    setSeedNote(null);
    try {
      const res = await seedVaultFromAtlas({ atlas_source: 'EXAMPLE' });
      setSeedNote({
        tone: 'ok',
        message: t('vault.seedAtlasDone')
          .replace('{seeded}', String(res.seeded))
          .replace('{skipped}', String(res.skipped_existing)),
      });
      setAttempt((a) => a + 1);
    } catch {
      setSeedNote({ tone: 'error', message: t('vault.seedAtlasFailed') });
    } finally {
      setSeedBusy(false);
    }
  };

  const busy = state === 'loading';
  // KPI header strip: count, newest date and how many records a human
  // confirmed/corrected ("user-confirmed" is written back into quality).
  const confirmedCount = records.filter((r) => r.quality.includes('user-confirmed')).length;
  const newestDate = records.reduce<string | null>(
    (acc, r) => (r.date && (!acc || r.date > acc) ? r.date : acc),
    null,
  );
  const banner =
    state === 'failed'
      ? status === 0
        ? { message: t('error.network'), detail: null }
        : status === 404
          ? { message: t('vault.error.unavailable'), detail }
          : { message: t('vault.error.failed'), detail }
      : null;

  const tableHead = 'sticky top-12 z-10 h-9 bg-surface';

  return (
    <Card className="overflow-hidden border-rule bg-surface">
      <CardHeader className="flex-row items-center justify-between gap-3 px-4 py-3">
        <div className="grid gap-1">
          <CardTitle className="font-display text-[13px] font-semibold tracking-wide text-ink">
            {t('vault.title')}
          </CardTitle>
          <CardDescription className="text-xs text-ink-2">{t('vault.desc')}</CardDescription>
        </div>
        <span className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void runSeed()}
            disabled={seedBusy || busy}
            data-testid="vault-seed-atlas"
          >
            {seedBusy ? (
              <Loader2 className="size-3.5 animate-spin" aria-hidden />
            ) : (
              <Database className="size-3.5" aria-hidden />
            )}
            {t('vault.seedAtlas')}
          </Button>
          <Button variant="outline" size="sm" onClick={reload} disabled={busy}>
            <RefreshCw className={cn('size-3.5', busy && 'animate-spin')} aria-hidden />
            {t('pipeline.refresh')}
          </Button>
        </span>
      </CardHeader>

      {seedNote && (
        <p
          data-testid="vault-seed-note"
          role="status"
          className={cn('px-4 pb-2 text-[11px]', seedNote.tone === 'ok' ? 'text-ok' : 'text-ko')}
        >
          {seedNote.message}
        </p>
      )}

      {banner && (
        <div className="px-3 pb-3">
          <Alert variant="destructive">
            <TriangleAlert className="size-4" aria-hidden />
            <AlertTitle>{banner.message}</AlertTitle>
            <AlertDescription className="mt-1.5">
              {banner.detail && (
                <span className="mb-2 block break-all font-mono text-[12px]">{banner.detail}</span>
              )}
              <Button variant="outline" size="sm" onClick={reload} disabled={busy}>
                {t('common.retry')}
              </Button>
            </AlertDescription>
          </Alert>
        </div>
      )}

      {busy ? (
        <Table aria-label={t('vault.table.loadingAria')} aria-busy="true">
          <TableHeader>
            <TableRow>
              <TableHead scope="col" className={tableHead}>
                {t('review.col.position')}
              </TableHead>
              <TableHead scope="col" className={tableHead}>
                {t('vault.col.gaeb')}
              </TableHead>
              <TableHead scope="col" className={tableHead}>
                {t('review.col.unit')}
              </TableHead>
              <TableHead scope="col" className={`${tableHead} text-right`}>
                {t('vault.col.price')}
              </TableHead>
              <TableHead scope="col" className={tableHead}>
                {t('vault.col.date')}
              </TableHead>
              <TableHead scope="col" className={tableHead}>
                {t('review.col.beleg')}
              </TableHead>
              <TableHead scope="col" className={tableHead}>
                {t('vault.col.quality')}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody className="[&_tr:last-child]:border-b">
            <SkeletonRows rows={6} cols={7} />
          </TableBody>
        </Table>
      ) : records.length === 0 ? (
        <div className="grid justify-items-center gap-2 px-4 py-14 text-center">
          <p className="font-display text-base font-semibold text-ink">{t('vault.empty.title')}</p>
          <p className="max-w-md text-sm text-ink-2">{t('vault.empty.body')}</p>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              const el = document.getElementById('pricing-input');
              el?.scrollIntoView({ block: 'center' });
              el?.focus();
            }}
          >
            {t('pricing.input.title')}
          </Button>
        </div>
      ) : (
        <div className="grid">
          <div
            data-testid="vault-kpi-strip"
            className="hairline-t flex flex-wrap items-center gap-x-8 gap-y-2 bg-surface px-4 py-2.5"
          >
            <div className="grid gap-0.5">
              <span className="eyebrow">{t('vault.kpi.entries')}</span>
              <span className="data-number text-ink">{records.length}</span>
            </div>
            <div className="grid gap-0.5">
              <span className="eyebrow">{t('vault.kpi.newest')}</span>
              <span className="data-number text-ink">
                {newestDate ? formatDate(newestDate) : '—'}
              </span>
            </div>
            <div className="grid gap-0.5">
              <span className="eyebrow">{t('vault.kpi.confirmed')}</span>
              <span className="data-number text-ink">{confirmedCount}</span>
            </div>
          </div>
          <Table aria-label={t('vault.table.aria')}>
            <caption className="sr-only">{t('vault.table.aria')}</caption>
            <TableHeader>
              <TableRow>
                <TableHead scope="col" className={tableHead}>
                  {t('review.col.position')}
                </TableHead>
                <TableHead scope="col" className={tableHead}>
                  {t('vault.col.gaeb')}
                </TableHead>
                <TableHead scope="col" className={tableHead}>
                  {t('review.col.unit')}
                </TableHead>
                <TableHead scope="col" className={`${tableHead} text-right`}>
                  {t('vault.col.price')}
                </TableHead>
                <TableHead scope="col" className={tableHead}>
                  {t('vault.col.date')}
                </TableHead>
                <TableHead scope="col" className={tableHead}>
                  {t('review.col.beleg')}
                </TableHead>
                <TableHead scope="col" className={tableHead}>
                  {t('vault.col.quality')}
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody className="[&_tr:last-child]:border-b">
              {records.map((r) => (
                <TableRow key={r.id}>
                  <TableCell className="min-w-0 max-w-72 px-2 py-1.5 text-[12px]">
                    <span className="block leading-snug">{r.position_text}</span>
                    {r.supplier && (
                      <span className="text-[11px] text-ink-3">
                        {t('vault.supplier').replace('{name}', r.supplier)}
                      </span>
                    )}
                  </TableCell>
                  <TableCell className="px-2 py-1.5 font-mono text-[12px] whitespace-nowrap text-ink-2">
                    {r.gaeb_code ?? '—'}
                  </TableCell>
                  <TableCell className="px-2 py-1.5 text-[12px] whitespace-nowrap text-ink-2">
                    {r.unit}
                  </TableCell>
                  <TableCell className="data-number px-2 py-1.5 text-right whitespace-nowrap">
                    {formatEur(parseMoney(r.price_valorized ?? r.price_raw))}
                  </TableCell>
                  <TableCell className="px-2 py-1.5 text-[12px] whitespace-nowrap text-ink-2">
                    {formatDate(r.date)}
                  </TableCell>
                  <TableCell className="px-2 py-1.5">
                    <span className="block font-mono text-[11px] whitespace-nowrap text-ink-3">
                      {provenanceLocator(r.provenance)}
                    </span>
                  </TableCell>
                  <TableCell className="px-2 py-1.5">
                    <span className="flex flex-wrap gap-1">
                      {r.quality.length > 0 ? (
                        r.quality.map((q) => <QualityBadge key={q} flag={q} />)
                      ) : (
                        <span className="text-[11px] text-ink-3">—</span>
                      )}
                    </span>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {!busy && records.length > 0 && (
        <div className="hairline-t flex flex-wrap items-center justify-between gap-2 bg-surface px-3 py-2 text-[11px] text-ink-2">
          <span>
            {plural(records.length, t('vault.footer.countOne'), t('vault.footer.count')).replace(
              '{n}',
              String(records.length),
            )}
          </span>
          {records.some((r) => r.provenance?.doc?.startsWith('demo-')) && (
            <span className="rounded-sm bg-warn-bg px-1.5 py-0.5 text-[10px] font-medium text-warn">
              {t('vault.demo.note')}
            </span>
          )}
        </div>
      )}
    </Card>
  );
}
