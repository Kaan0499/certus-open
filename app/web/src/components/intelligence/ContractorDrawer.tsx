import { useEffect, useRef, useState } from 'react';
import {
  Activity,
  BarChart3,
  Building2,
  Check,
  Landmark,
  MapPin,
  RefreshCw,
  Scale,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import { ApiError, austrianStateName, fetchContractor, type ContractorDetail } from '@/api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';
import { Select } from '@/components/ui/select';
import { formatDate, formatEur, formatTs, plural } from '@/lib/format';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';

/**
 * ContractorDrawer — the competitor drill-down, with compare mode.
 *
 * A right-side drawer (Radix Dialog re-positioned with tailwind-merge) that
 * fetches GET /api/v1/intelligence/contractors/{entity_id} for the clicked
 * contractor and renders the FULL computed profile:
 *
 *   - headline stats (lifetime + last-12m activity, median, win-rate)
 *   - quarterly award counts/values bar chart (last 8 quarters, profile_data)
 *   - top authorities (who gives them the most work)
 *   - active regions / CPV sectors + average-value trend badge
 *
 * Compare mode: the ``candidates`` prop (entities the screen knows about)
 * powers a "Mit vergleichen" selector. Choosing a second contractor fetches
 * its profile and renders a side-by-side diff — per-metric winner highlights,
 * two quarterly charts aligned on a SHARED quarter axis (union, zero-filled),
 * and the region union — with the drawer widening so both columns fit. Both
 * fetches carry their own request-sequence guards so rapid clicks can never
 * surface a stale profile.
 *
 * Honest states: network-down / 401 / 503 / 404 (unknown contractor) map to
 * German messages with a retry button; skeletons render while loading.
 *
 * Swiss Ledger register: utility drawer, zero brand accent — ink stat tiles,
 * hairline rules, a Check icon (not a glyph) marks the leading compare value.
 */

export interface ContractorCandidate {
  entityId: string;
  name: string;
}

interface ContractorDrawerProps {
  /** Entity id to load; null closes the drawer. */
  entityId: string | null;
  /** Display name while loading (from the list row). */
  name: string | null;
  /** Close handler (ESC, backdrop, X button). */
  onClose: () => void;
  /** Other known contractors offered in the compare selector. */
  candidates?: ContractorCandidate[];
}

export function ContractorDrawer({
  entityId,
  name,
  onClose,
  candidates = [],
}: ContractorDrawerProps) {
  const [detail, setDetail] = useState<ContractorDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  // ---- compare mode (second contractor, fetched independently) ----
  const [compareTarget, setCompareTarget] = useState<ContractorCandidate | null>(null);
  const [compareDetail, setCompareDetail] = useState<ContractorDetail | null>(null);
  const [compareLoading, setCompareLoading] = useState(false);
  const [compareFailed, setCompareFailed] = useState(false);
  const [compareError, setCompareError] = useState<string | null>(null);
  const [compareErrorDetail, setCompareErrorDetail] = useState<string | null>(null);
  const [compareAttempt, setCompareAttempt] = useState(0);

  // Sequence guards: a stale response must never overwrite a newer entity's
  // profile when the user clicks through the list (or compare targets) fast.
  const requestSeqRef = useRef(0);
  const compareSeqRef = useRef(0);

  // Primary profile.
  useEffect(() => {
    if (entityId == null) return;
    // Narrow once here: the async closure below loses the prop narrowing.
    const targetId = entityId;
    const seq = ++requestSeqRef.current;
    let cancelled = false;
    async function load() {
      setLoading(true);
      setFailed(false);
      setErrorMessage(null);
      setErrorDetail(null);
      try {
        const d = await fetchContractor(targetId);
        if (cancelled || seq !== requestSeqRef.current) return;
        setDetail(d);
      } catch (err) {
        if (cancelled || seq !== requestSeqRef.current) return;
        const m = mapProfileError(err);
        setFailed(true);
        setErrorMessage(m.message);
        setErrorDetail(m.detail);
      } finally {
        if (!cancelled && seq === requestSeqRef.current) setLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [entityId, attempt]);

  // A new primary entity must not keep the previous comparison open.
  useEffect(() => {
    setCompareTarget(null);
    setCompareDetail(null);
    setCompareFailed(false);
    setCompareError(null);
    setCompareErrorDetail(null);
    setCompareLoading(false);
  }, [entityId]);

  // Compare profile (only when a comparison target is chosen).
  useEffect(() => {
    if (!compareTarget) return;
    const targetId = compareTarget.entityId;
    const seq = ++compareSeqRef.current;
    let cancelled = false;
    async function load() {
      setCompareLoading(true);
      setCompareFailed(false);
      setCompareError(null);
      setCompareErrorDetail(null);
      try {
        const d = await fetchContractor(targetId);
        if (cancelled || seq !== compareSeqRef.current) return;
        setCompareDetail(d);
      } catch (err) {
        if (cancelled || seq !== compareSeqRef.current) return;
        const m = mapProfileError(err);
        setCompareFailed(true);
        setCompareError(m.message);
        setCompareErrorDetail(m.detail);
      } finally {
        if (!cancelled && seq === compareSeqRef.current) setCompareLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [compareTarget, compareAttempt]);

  const title = compareTarget
    ? `${detail?.name ?? name ?? 'A'} vs ${compareDetail?.name ?? compareTarget.name}`
    : (detail?.name ?? name ?? t('market.stat.contractors'));

  const compareOptions = candidates.filter((c) => c.entityId !== entityId);

  return (
    <Dialog
      open={entityId != null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent
        className={cn(
          'inset-y-0 right-0 left-auto top-0 h-full max-w-md translate-x-0 translate-y-0 gap-0 overflow-y-auto rounded-none border-rule bg-surface p-0 sm:max-w-md',
          compareTarget && 'sm:max-w-2xl',
        )}
      >
        <DialogHeader className="sticky top-0 z-10 gap-1.5 border-b border-rule bg-surface px-5 py-4">
          <DialogTitle className="font-display text-[15px] font-semibold text-ink">
            <span className="flex items-center gap-2">
              <Building2 className="size-4 shrink-0 text-ink-2" aria-hidden />
              <span className="truncate">{title}</span>
            </span>
          </DialogTitle>
          <DialogDescription className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-2">
            {entityId && (
              <span className="data-number text-[10px] text-ink-3">{entityId.slice(0, 8)}…</span>
            )}
            {detail?.is_active != null && (
              <Badge
                variant={detail.is_active ? 'success' : 'outline'}
                className="px-1.5 py-0 text-[10px]"
              >
                {detail.is_active ? t('drawer.activeBadge') : t('competitors.inactive')}
              </Badge>
            )}
            {detail && (
              <span>
                {t('drawer.profileAsOf')}{' '}
                <span className="data-number">{formatTs(detail.computed_at)}</span>
              </span>
            )}
          </DialogDescription>
          {compareOptions.length > 0 && (
            <div className="grid gap-1 pt-1">
              <Label htmlFor="drawer-compare" className="text-[10px] text-ink-2">
                {t('drawer.compareLabel')}
              </Label>
              <Select
                id="drawer-compare"
                value={compareTarget?.entityId ?? ''}
                onChange={(e) => {
                  const id = e.target.value;
                  if (!id) {
                    setCompareTarget(null);
                    return;
                  }
                  const cand = compareOptions.find((c) => c.entityId === id);
                  if (cand) setCompareTarget({ entityId: cand.entityId, name: cand.name });
                }}
                aria-label={t('drawer.compareAria')}
                className="h-8"
              >
                <option value="">{t('drawer.compareNone')}</option>
                {compareOptions.map((c) => (
                  <option key={c.entityId} value={c.entityId}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </div>
          )}
        </DialogHeader>

        <div className="grid gap-4 px-5 py-4">
          {loading && (
            <div className="grid gap-4" aria-label={t('drawer.loadingAria')} aria-busy="true">
              <div className="grid grid-cols-2 gap-2">
                {Array.from({ length: 8 }, (_, i) => (
                  <div
                    key={i}
                    className="h-20 animate-pulse rounded-md border border-rule bg-muted/60"
                  />
                ))}
              </div>
              <div className="h-40 animate-pulse rounded-md border border-rule bg-muted/60" />
              <div className="h-24 animate-pulse rounded-md border border-rule bg-muted/60" />
            </div>
          )}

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

          {!loading && !failed && detail && (
            <>
              {/* Headline stats */}
              <div className="grid grid-cols-2 gap-2">
                <Stat label={t('drawer.stat.awardsTotal')} value={String(detail.total_awards)} />
                <Stat
                  label={t('market.stat.volume')}
                  value={formatEur(detail.total_award_value)}
                  emphasize
                />
                <Stat label={t('market.stat.avg')} value={formatEur(detail.avg_contract_value)} />
                <Stat
                  label={t('drawer.stat.median')}
                  value={formatEur(detail.median_contract_value)}
                />
                <Stat
                  label={t('drawer.stat.winRate')}
                  value={
                    detail.win_rate_estimate != null
                      ? `${Math.round(detail.win_rate_estimate * 100)} %`
                      : '—'
                  }
                />
                <Stat
                  label={t('drawer.stat.last12m')}
                  value={`${detail.awards_last_12m} ${plural(detail.awards_last_12m, t('market.awardOne'), t('market.stat.awards'))}`}
                />
                <Stat label={t('drawer.stat.volume12m')} value={formatEur(detail.value_last_12m)} />
                <Stat
                  label={t('drawer.stat.lastAward')}
                  value={detail.last_award_date ? formatDate(detail.last_award_date) : '—'}
                />
              </div>

              {/* Quarterly trends */}
              <QuarterlyTrendsCard data={detail.profile_data} />

              {/* Top authorities */}
              <TopAuthoritiesCard data={detail.profile_data} />

              {/* Regions + sectors */}
              <div className="grid gap-2">
                <p className="flex items-center gap-1.5 text-[11px] font-semibold text-ink">
                  <MapPin className="size-3.5 text-ink-2" aria-hidden />
                  {t('drawer.regions.title')}
                </p>
                {detail.active_regions.length === 0 ? (
                  <p className="text-[11px] text-ink-3">—</p>
                ) : (
                  <div className="flex flex-wrap gap-1">
                    {detail.active_regions.map((r) => (
                      <Badge
                        key={r}
                        variant="outline"
                        className="px-1.5 py-0 text-[10px] text-ink-2"
                      >
                        {austrianStateName(r)}
                      </Badge>
                    ))}
                  </div>
                )}
                <p className="mt-2 flex items-center gap-1.5 text-[11px] font-semibold text-ink">
                  <Activity className="size-3.5 text-ink-2" aria-hidden />
                  {t('drawer.cpv.title')}
                </p>
                {detail.active_cpv_codes.length === 0 ? (
                  <p className="text-[11px] text-ink-3">—</p>
                ) : (
                  <div className="flex flex-wrap gap-1">
                    {detail.active_cpv_codes.map((c) => (
                      <Badge
                        key={c}
                        variant="outline"
                        className="px-1.5 py-0 font-mono text-[10px]"
                      >
                        {c}
                      </Badge>
                    ))}
                  </div>
                )}
                {detail.first_award_date && (
                  <p className="mt-2 text-[11px] text-ink-3">
                    {t('drawer.firstAward')} {formatDate(detail.first_award_date)}
                  </p>
                )}
              </div>
            </>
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

          {/* Compare section (only when a second contractor is chosen) */}
          {!loading && !failed && detail && compareTarget && (
            <div className="grid gap-4 border-t border-rule pt-4">
              <p className="flex items-center gap-1.5 text-[11px] font-semibold text-ink">
                <Scale className="size-3.5 text-ink-2" aria-hidden />
                {t('drawer.compareTitle')}
              </p>
              {compareLoading && (
                <div
                  className="grid gap-3"
                  aria-label={t('drawer.compareLoadingAria')}
                  aria-busy="true"
                >
                  <div className="h-44 animate-pulse rounded-md border border-rule bg-muted/60" />
                  <div className="grid grid-cols-2 gap-3">
                    <div className="h-28 animate-pulse rounded-md border border-rule bg-muted/60" />
                    <div className="h-28 animate-pulse rounded-md border border-rule bg-muted/60" />
                  </div>
                </div>
              )}

              {compareFailed && (
                <>
                  <Alert variant="destructive">
                    <AlertTitle>{compareError ?? t('common.error')}</AlertTitle>
                    {compareErrorDetail && (
                      <AlertDescription className="font-mono text-[12px] break-all">
                        {compareErrorDetail}
                      </AlertDescription>
                    )}
                  </Alert>
                  <div>
                    <Button
                      variant="outline"
                      size="sm"
                      type="button"
                      onClick={() => setCompareAttempt((a) => a + 1)}
                    >
                      <RefreshCw className="size-3.5" aria-hidden />
                      {t('common.retry')}
                    </Button>
                  </div>
                </>
              )}

              {!compareLoading && !compareFailed && compareDetail && (
                <CompareSection a={detail} b={compareDetail} />
              )}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** Shared honest error mapping for the profile fetch (primary + compare). */
function mapProfileError(err: unknown): { message: string; detail: string | null } {
  if (err instanceof ApiError) {
    if (err.status === 0) {
      return { message: t('error.network'), detail: null };
    } else if (err.status === 401) {
      return {
        message: t('drawer.errAuth'),
        detail: err.message === 'network' ? null : err.message,
      };
    } else if (err.status === 404) {
      return { message: t('drawer.errNotFound'), detail: null };
    } else if (err.status === 503) {
      return {
        message: t('market.error.unavailable'),
        detail: err.message === 'network' ? null : err.message,
      };
    }
    return {
      message: t('drawer.errHttp').replace('{status}', String(err.status)),
      detail: err.message === 'network' ? null : err.message,
    };
  }
  return {
    message: t('drawer.errUnexpected'),
    detail: err instanceof Error ? err.message : null,
  };
}

function Stat({ label, value, emphasize }: { label: string; value: string; emphasize?: boolean }) {
  return (
    <div className="grid gap-1 rounded-md border border-rule bg-surface px-3 py-2.5">
      <span className="text-[11px] text-ink-2">{label}</span>
      <span
        className={cn('data-number text-[13px] font-medium text-ink', emphasize && 'font-semibold')}
      >
        {value}
      </span>
    </div>
  );
}

/** Last-8-quarters bar chart from profile_data (counts + values). */
function QuarterlyTrendsCard({ data }: { data: ContractorDetail['profile_data'] }) {
  if (!data) {
    return <EmptyBlock text={t('drawer.quarters.empty')} />;
  }
  const counts = Object.entries(data.quarterly_award_counts ?? {});
  if (counts.length === 0) {
    return <EmptyBlock text={t('drawer.quarters.empty')} />;
  }
  const max = Math.max(1, ...counts.map(([, c]) => c));
  return (
    <div className="grid gap-2">
      <p className="flex items-center gap-1.5 text-[11px] font-semibold text-ink">
        <BarChart3 className="size-3.5 text-ink-2" aria-hidden />
        {t('drawer.quarters.title')}
      </p>
      <div
        className="flex h-28 items-end gap-1.5 rounded-md border border-rule bg-surface px-3 py-2"
        role="img"
        aria-label={t('drawer.quarters.aria')}
      >
        {counts.map(([label, count]) => (
          <div key={label} className="flex min-w-0 flex-1 flex-col items-center gap-1">
            <span className="data-number text-[10px] text-ink-3">{count > 0 ? count : ''}</span>
            <div className="flex h-16 w-full items-end rounded-sm bg-secondary/60">
              <div
                className="w-full rounded-sm bg-ink-3/60"
                style={{ height: `${Math.max(2, (count / max) * 100)}%` }}
              />
            </div>
            <span className="data-number text-[10px] text-ink-3">
              {label.replace('20', "'").replace('-Q', ' Q')}
            </span>
          </div>
        ))}
      </div>
      <div className="flex items-center gap-1.5">
        <TrendBadge trend={data.average_award_value_trend} />
      </div>
    </div>
  );
}

/** Average-value trend badge (rising / falling / stable). */
function TrendBadge({
  trend,
}: {
  trend: NonNullable<ContractorDetail['profile_data']>['average_award_value_trend'];
}) {
  if (!trend || trend === 'stable') {
    return (
      <Badge variant="outline" className="px-1.5 py-0 text-[10px] text-ink-2">
        {t('drawer.trend.stable')}
      </Badge>
    );
  }
  const up = trend === 'rising';
  return (
    <Badge variant={up ? 'success' : 'destructive'} className="px-1.5 py-0 text-[11px]">
      {up ? (
        <TrendingUp className="size-3" aria-hidden />
      ) : (
        <TrendingDown className="size-3" aria-hidden />
      )}
      {up ? t('drawer.trend.rising') : t('drawer.trend.falling')}
    </Badge>
  );
}

/** Who gives the contractor the most work (top 5 by award count). */
function TopAuthoritiesCard({ data }: { data: ContractorDetail['profile_data'] }) {
  const authorities = data?.top_authorities ?? [];
  return (
    <div className="grid gap-2">
      <p className="flex items-center gap-1.5 text-[11px] font-semibold text-ink">
        <Landmark className="size-3.5 text-ink-2" aria-hidden />
        {t('drawer.authorities.title')}
      </p>
      {authorities.length === 0 ? (
        <EmptyBlock text={t('drawer.authorities.empty')} />
      ) : (
        <ul className="grid divide-y divide-rule rounded-md border border-rule bg-surface px-3">
          {authorities.map((a, i) => (
            <li
              key={a.entity_id}
              className="grid grid-cols-[20px_minmax(0,1fr)_auto] items-center gap-2 py-1.5"
            >
              <span className="data-number text-[11px] text-ink-3">{i + 1}.</span>
              <span className="truncate text-[12px] font-medium text-ink" title={a.name}>
                {a.name}
              </span>
              <span className="data-number whitespace-nowrap text-ink-2">
                {a.awards} {plural(a.awards, t('market.awardOne'), t('market.stat.awards'))}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Compare mode
// ---------------------------------------------------------------------------

/** Which contractor leads a metric (higher is better; later date = more active). */
function pickWinner(
  a: number | string | null | undefined,
  b: number | string | null | undefined,
): 'a' | 'b' | null {
  if (a == null || b == null || a === b) return null;
  return a > b ? 'a' : 'b';
}

interface CompareStatRow {
  label: string;
  a: string;
  b: string;
  winner: 'a' | 'b' | null;
}

function buildCompareRows(a: ContractorDetail, b: ContractorDetail): CompareStatRow[] {
  const eur = (v: number | null | undefined) => formatEur(v ?? null);
  const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)} %`);
  const date = (v: string | null | undefined) => (v ? formatDate(v) : '—');

  return [
    {
      label: t('drawer.stat.awardsTotal'),
      a: String(a.total_awards),
      b: String(b.total_awards),
      winner: pickWinner(a.total_awards, b.total_awards),
    },
    {
      label: t('market.stat.volume'),
      a: eur(a.total_award_value),
      b: eur(b.total_award_value),
      winner: pickWinner(a.total_award_value, b.total_award_value),
    },
    {
      label: t('market.stat.avg'),
      a: eur(a.avg_contract_value),
      b: eur(b.avg_contract_value),
      winner: pickWinner(a.avg_contract_value, b.avg_contract_value),
    },
    {
      label: t('drawer.stat.median'),
      a: eur(a.median_contract_value),
      b: eur(b.median_contract_value),
      winner: pickWinner(a.median_contract_value, b.median_contract_value),
    },
    {
      label: t('drawer.stat.winRate'),
      a: pct(a.win_rate_estimate),
      b: pct(b.win_rate_estimate),
      winner: pickWinner(a.win_rate_estimate, b.win_rate_estimate),
    },
    {
      label: t('drawer.stat.last12m'),
      a: String(a.awards_last_12m),
      b: String(b.awards_last_12m),
      winner: pickWinner(a.awards_last_12m, b.awards_last_12m),
    },
    {
      label: t('drawer.stat.volume12m'),
      a: eur(a.value_last_12m),
      b: eur(b.value_last_12m),
      winner: pickWinner(a.value_last_12m, b.value_last_12m),
    },
    {
      label: t('drawer.stat.lastAward'),
      a: date(a.last_award_date),
      b: date(b.last_award_date),
      winner: pickWinner(a.last_award_date, b.last_award_date),
    },
  ];
}

/** Side-by-side diff of the two full profiles. */
function CompareSection({ a, b }: { a: ContractorDetail; b: ContractorDetail }) {
  const rows = buildCompareRows(a, b);
  const regions = Array.from(new Set([...a.active_regions, ...b.active_regions])).sort((x, y) =>
    austrianStateName(x).localeCompare(austrianStateName(y), 'de'),
  );
  const aName = a.name ?? 'A';
  const bName = b.name ?? 'B';

  // Shared quarter axis: the union of both profiles' quarters, zero-filled, so
  // the two charts align bar-for-bar even when the profiles were computed at
  // different times (each profile_data stores its own "last 8 quarters").
  const aCounts = a.profile_data?.quarterly_award_counts ?? {};
  const bCounts = b.profile_data?.quarterly_award_counts ?? {};
  const sharedQuarters = Array.from(
    new Set([...Object.keys(aCounts), ...Object.keys(bCounts)]),
  ).sort();

  return (
    <div className="grid gap-4">
      <p className="text-[10px] text-ink-3">
        {t('drawer.compare.legend').replace('{a}', aName).replace('{b}', bName)}
      </p>

      {/* Stat diff */}
      <div className="overflow-hidden rounded-md border border-rule bg-surface">
        <div className="grid grid-cols-[1fr_auto_auto] items-center gap-3 border-b border-rule bg-muted/40 px-3 py-2">
          <span className="text-[10px] font-semibold text-ink-2">{t('drawer.compare.metric')}</span>
          <span className="w-28 text-right font-mono text-[10px] text-ink-2">A</span>
          <span className="w-28 text-right font-mono text-[10px] text-ink-2">B</span>
        </div>
        {rows.map((r) => (
          <div
            key={r.label}
            className="grid grid-cols-[1fr_auto_auto] items-center gap-3 border-b border-rule px-3 py-2 last:border-b-0"
          >
            <span className="text-[11px] text-ink-2">{r.label}</span>
            <CompareValue value={r.a} leading={r.winner === 'a'} />
            <CompareValue value={r.b} leading={r.winner === 'b'} />
          </div>
        ))}
      </div>

      {/* Quarterly trends side by side */}
      <div className="grid gap-3 sm:grid-cols-2">
        <MiniQuarterlyChart
          name={aName}
          counts={aCounts}
          quarters={sharedQuarters}
          color="bg-ink-2"
        />
        <MiniQuarterlyChart
          name={bName}
          counts={bCounts}
          quarters={sharedQuarters}
          color="bg-ink-3"
        />
      </div>

      {/* Region union */}
      <div className="grid gap-2">
        <p className="flex items-center gap-1.5 text-[11px] font-semibold text-ink">
          <MapPin className="size-3.5 text-ink-2" aria-hidden />
          {t('drawer.compare.regionsTitle')}
        </p>
        {regions.length === 0 ? (
          <p className="text-[11px] text-ink-3">{t('drawer.compare.regionsEmpty')}</p>
        ) : (
          <div className="flex flex-wrap gap-1">
            {regions.map((r) => {
              const inA = a.active_regions.includes(r);
              const inB = b.active_regions.includes(r);
              const both = inA && inB;
              return (
                <Badge
                  key={r}
                  variant={both ? 'success' : 'outline'}
                  className="px-1.5 py-0 text-[10px]"
                  aria-label={
                    both
                      ? t('drawer.compare.ariaBoth').replace('{name}', austrianStateName(r))
                      : t('drawer.compare.ariaOnly')
                          .replace('{name}', austrianStateName(r))
                          .replace('{side}', inA ? 'A' : 'B')
                  }
                >
                  {austrianStateName(r)}
                  {both
                    ? ` ${t('drawer.compare.suffixBoth')}`
                    : ` ${inA ? t('drawer.compare.suffixOnlyA') : t('drawer.compare.suffixOnlyB')}`}
                </Badge>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

/** One compare-cell: the leading value is marked with a Check icon (never color alone). */
function CompareValue({ value, leading }: { value: string; leading: boolean }) {
  return (
    <span className="w-28 text-right">
      <span className={cn('data-number text-[11px] text-ink', leading && 'font-semibold')}>
        {value}
      </span>
      {leading && (
        <Check
          size={12}
          aria-label={t('drawer.compare.leadingAria')}
          className="ml-1 inline shrink-0 text-ink"
        />
      )}
    </span>
  );
}

/** Compact quarterly chart for one side of the comparison (shared quarter axis). */
function MiniQuarterlyChart({
  name,
  counts,
  quarters,
  color,
}: {
  name: string;
  counts: Record<string, number>;
  quarters: string[];
  color: string;
}) {
  if (quarters.length === 0) {
    return (
      <div className="grid gap-1.5 rounded-md border border-rule bg-surface p-2.5">
        <p className="truncate text-[11px] font-semibold text-ink" title={name}>
          {name}
        </p>
        <p className="text-[10px] text-ink-3">{t('drawer.compare.noQuarterData')}</p>
      </div>
    );
  }
  const max = Math.max(1, ...quarters.map((q) => counts[q] ?? 0));
  return (
    <div className="grid gap-1.5 rounded-md border border-rule bg-surface p-2.5">
      <p className="truncate text-[11px] font-semibold text-ink" title={name}>
        {name}
      </p>
      <div
        className="flex h-20 items-end gap-1"
        role="img"
        aria-label={t('drawer.quarters.ariaNamed').replace('{name}', name)}
      >
        {quarters.map((label) => {
          const count = counts[label] ?? 0;
          return (
            <div key={label} className="flex min-w-0 flex-1 flex-col items-center gap-0.5">
              <span className="data-number text-[10px] text-ink-3">{count > 0 ? count : ''}</span>
              <div className="flex h-12 w-full items-end rounded-sm bg-secondary/60">
                <div
                  className={cn('w-full rounded-sm', color)}
                  style={{ height: `${Math.max(2, (count / max) * 100)}%` }}
                />
              </div>
              <span className="data-number text-[10px] text-ink-3">
                {label.replace('20', "'").replace('-Q', ' Q')}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function EmptyBlock({ text }: { text: string }) {
  return (
    <p className="rounded-md border border-dashed border-rule px-4 py-6 text-center text-xs text-ink-2">
      {text}
    </p>
  );
}
