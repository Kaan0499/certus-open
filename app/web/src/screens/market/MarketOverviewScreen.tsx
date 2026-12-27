import { useEffect, useState, type ReactNode } from 'react';
import {
  ArrowDownRight,
  ArrowUpRight,
  BarChart3,
  FileText,
  Landmark,
  Loader2,
  MapPin,
  RefreshCw,
  TrendingUp,
  Trophy,
  Users,
} from 'lucide-react';
import {
  ApiError,
  AUSTRIAN_STATES,
  austrianStateName,
  fetchMarketOverview,
  fetchMarketRegional,
  fetchMarketTrends,
  type AwardRecordView,
  type Competitor,
  type MarketSnapshot,
  type MarketTrends,
} from '@/api';
import { CompetitorsPanel } from '@/components/intelligence/CompetitorsPanel';
import {
  ContractorDrawer,
  type ContractorCandidate,
} from '@/components/intelligence/ContractorDrawer';
import { MarketShareCard } from '@/components/intelligence/MarketShareCard';
import { RecentAwardsCard } from '@/components/intelligence/RecentAwardsCard';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Label } from '@/components/ui/label';
import { Select } from '@/components/ui/select';
import { formatDate, formatEur } from '@/lib/format';
import { t, lt } from '@/lib/i18n';
import { cn } from '@/lib/utils';

/**
 * MarketOverviewScreen — "Marktübersicht Österreich".
 *
 * Consumes the three OSINT market endpoints:
 *
 *   GET /intelligence/market/overview   Austrian headline snapshot
 *   GET /intelligence/market/regional   one snapshot per Austrian state
 *   GET /intelligence/market/trends     trending sectors + seasonality
 *
 * All three are fetched in parallel on mount (cookie-auth, so the screen is
 * honest about 401 / server-unreachable / backend-not-configured states).
 * The data is computed from PUBLIC TED award notices — see core/osint/
 * README.md for the legal constraints (no commercial aggregators).
 *
 * Per-state competitive landscape: the Bundesländer selector re-fetches
 * GET /intelligence/competitors and GET /intelligence/awards for the chosen
 * NUTS-2 region (rendered by CompetitorsPanel + RecentAwardsCard), turning
 * the static Austria-wide overview into a drill-down per-state view. The
 * MarketShareCard derives its data from the SAME competitors response via
 * the panel's onResult callback — no second request.
 *
 * Drill-down: clicking a Top-Auftragnehmer row — or ANY ranked competitor
 * in the per-state landscape (CompetitorsPanel rows, MarketShareCard rows,
 * AND resolved award rows in RecentAwardsCard) — opens the ContractorDrawer,
 * which fetches GET /intelligence/contractors/{entity_id} (quarterly trends,
 * top authorities, last-12m activity). The drawer's compare candidates are
 * the list the clicked row came from: the Austria-wide top 10 for Top-Auf-
 * tragnehmer rows, the per-state competitors for landscape rows, and the
 * other resolved winners of this region for award rows. Clicking a regional
 * bar selects that Bundesland (drills into its competitive landscape).
 * Changing the Bundesland closes any open drawer — its compare candidates
 * are a snapshot of the old region and must not linger.
 *
 * Swiss Ledger register: utility screen, zero brand accent — hierarchy via
 * ink weights, hairline ledger rows, mono data numbers, one quiet bar ramp.
 */

const MONTHS = lt(
  'Jän Feb Mär Apr Mai Jun Jul Aug Sep Okt Nov Dez',
  'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec',
).split(' ');

// Construction CPV prefix for the per-state competitor query (CPV 45*).
const CONSTRUCTION_CPV = '45';

const STATE_OPTIONS = Object.entries(AUSTRIAN_STATES).sort((a, b) =>
  a[1].localeCompare(b[1], 'de'),
);

export function MarketOverviewScreen() {
  const [overview, setOverview] = useState<MarketSnapshot | null>(null);
  const [regional, setRegional] = useState<MarketSnapshot[]>([]);
  const [trends, setTrends] = useState<MarketTrends | null>(null);
  const [selectedRegion, setSelectedRegion] = useState<string | null>(null);
  // Competitor list shared from CompetitorsPanel (null while loading).
  const [landscapeCompetitors, setLandscapeCompetitors] = useState<Competitor[] | null>(null);
  // Award rows shared from RecentAwardsCard (drill-down compare candidates).
  const [landscapeAwards, setLandscapeAwards] = useState<AwardRecordView[] | null>(null);
  // Contractor drill-down: the clicked contractor plus the compare candidates
  // from the list it was clicked in (top-10, per-state landscape or awards).
  const [selectedContractor, setSelectedContractor] = useState<{
    entityId: string;
    name: string;
    candidates: ContractorCandidate[];
  } | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setFailed(false);
      setErrorMessage(null);
      setErrorDetail(null);
      try {
        const [ov, reg, tr] = await Promise.all([
          fetchMarketOverview(),
          fetchMarketRegional(),
          fetchMarketTrends(6),
        ]);
        if (cancelled) return;
        setOverview(ov);
        setRegional(reg);
        setTrends(tr);
      } catch (err) {
        if (cancelled) return;
        setFailed(true);
        if (err instanceof ApiError) {
          if (err.status === 0) {
            setErrorMessage(t('error.network'));
            setErrorDetail(null);
          } else if (err.status === 401) {
            setErrorMessage(t('market.error.auth'));
            setErrorDetail(err.message === 'network' ? null : err.message);
          } else if (err.status === 503) {
            setErrorMessage(t('market.error.unavailable'));
            setErrorDetail(err.message === 'network' ? null : err.message);
          } else {
            setErrorMessage(t('market.error.http').replace('{status}', String(err.status)));
            setErrorDetail(err.message === 'network' ? null : err.message);
          }
        } else {
          setErrorMessage(t('market.error.unexpected'));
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
  }, [attempt]);

  if (loading && !overview) {
    return (
      <div className="grid gap-4" aria-label={t('market.loadingAria')} aria-busy="true">
        <div className="grid gap-1.5">
          <div className="h-6 w-64 animate-pulse rounded-sm bg-muted" />
          <div className="h-3.5 w-96 animate-pulse rounded-sm bg-muted" />
        </div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          {Array.from({ length: 6 }, (_, i) => (
            <div key={i} className="h-20 animate-pulse rounded-md border border-rule bg-surface" />
          ))}
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          {Array.from({ length: 4 }, (_, i) => (
            <div key={i} className="h-56 animate-pulse rounded-md border border-rule bg-surface" />
          ))}
        </div>
      </div>
    );
  }

  if (failed && !overview) {
    return (
      <div className="grid gap-3">
        <Alert variant="destructive">
          <AlertTitle>{errorMessage ?? t('common.error')}</AlertTitle>
          {errorDetail && (
            <AlertDescription className="font-mono text-[12px] break-all">
              {errorDetail}
            </AlertDescription>
          )}
        </Alert>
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
      </div>
    );
  }

  if (!overview) return null;

  const asOf = trends?.as_of ?? overview.period_end;
  const monthsWindow = t('market.periodRange')
    .replace('{from}', formatDate(overview.period_start))
    .replace('{to}', formatDate(overview.period_end));
  const regionLabel = selectedRegion ? austrianStateName(selectedRegion) : null;

  // Compare candidates for the drawer: the Austria-wide top contractors.
  const compareCandidates = overview.top_contractors.map((c) => ({
    entityId: c.entity_id,
    name: c.name ?? c.entity_id.slice(0, 8),
  }));

  // A click on a landscape row opens the drawer with the per-state
  // competitors as compare candidates (not the Austria-wide top 10).
  const openLandscapeDrawer = (c: Competitor) =>
    setSelectedContractor({
      entityId: c.entity_id,
      name: c.name,
      candidates: toCandidates(landscapeCompetitors ?? []),
    });

  // A click on an award row opens the drawer for the winner, with the other
  // entity-resolved winners of this region as compare candidates.
  const openAwardDrawer = (a: AwardRecordView) => {
    if (!a.winner_entity_id || !a.winner_name) return;
    setSelectedContractor({
      entityId: a.winner_entity_id,
      name: a.winner_name,
      candidates: toAwardCandidates(landscapeAwards ?? []),
    });
  };

  // Switching the Bundesland resets the landscape AND closes any open
  // drawer: its candidates are a snapshot of the old region's list.
  const changeRegion = (region: string | null) => {
    setSelectedRegion(region);
    setLandscapeCompetitors(null);
    setLandscapeAwards(null);
    setSelectedContractor(null);
  };

  return (
    <div className="grid gap-4">
      {/* Header */}
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid min-w-0 gap-1">
          <h1 className="font-display text-xl font-semibold text-ink">{t('market.title')}</h1>
          <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[13px] text-ink-2">
            <span>{t('market.subtitle')}</span>
            <span aria-hidden className="text-ink-3">
              ·
            </span>
            <span className="data-number">{monthsWindow}</span>
            <span aria-hidden className="text-ink-3">
              ·
            </span>
            <span>
              {t('market.asOf')} <span className="data-number text-ink">{formatDate(asOf)}</span>
            </span>
          </p>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <div className="grid gap-1.5">
            <Label htmlFor="market-region" className="text-[11px] text-ink-2">
              {t('market.bundesland')}
            </Label>
            <Select
              id="market-region"
              value={selectedRegion ?? ''}
              onChange={(e) => changeRegion(e.target.value || null)}
              aria-label={t('market.bundeslandAria')}
            >
              <option value="">{t('market.allAustria')}</option>
              {STATE_OPTIONS.map(([code, name]) => (
                <option key={code} value={code}>
                  {name} ({code})
                </option>
              ))}
            </Select>
          </div>
          <Button
            variant="outline"
            size="sm"
            type="button"
            onClick={() => setAttempt((a) => a + 1)}
            disabled={loading}
          >
            {loading ? (
              <Loader2 className="size-3.5 animate-spin" aria-hidden />
            ) : (
              <RefreshCw className="size-3.5" aria-hidden />
            )}
            {t('pipeline.refresh')}
          </Button>
        </div>
      </header>

      {failed && (
        <Alert variant="warning">
          <AlertTitle>{errorMessage ?? t('common.error')}</AlertTitle>
          {errorDetail && (
            <AlertDescription className="font-mono text-[12px] break-all">
              {errorDetail}
            </AlertDescription>
          )}
        </Alert>
      )}

      {/* Per-state competitive landscape (only when a Bundesland is chosen) */}
      {selectedRegion && regionLabel && (
        <section
          aria-label={`${t('market.landscape')} ${regionLabel} (${selectedRegion})`}
          className="grid gap-4"
        >
          <div className="flex items-center gap-2">
            <MapPin className="size-4 text-ink-2" aria-hidden />
            <h2 className="font-display text-[13px] font-semibold text-ink">
              {t('market.landscape')} {regionLabel} ({selectedRegion})
            </h2>
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            <CompetitorsPanel
              cpvCodes={[CONSTRUCTION_CPV]}
              region={selectedRegion}
              limit={10}
              title={t('competitors.inRegion').replace('{region}', regionLabel)}
              onResult={setLandscapeCompetitors}
              onSelect={openLandscapeDrawer}
            />
            <div className="grid gap-4">
              <MarketShareCard competitors={landscapeCompetitors} onSelect={openLandscapeDrawer} />
              <RecentAwardsCard
                region={selectedRegion}
                limit={20}
                title={t('awards.inRegion').replace('{region}', regionLabel)}
                onResult={setLandscapeAwards}
                onSelect={openAwardDrawer}
              />
            </div>
          </div>
        </section>
      )}

      {/* Headline stat cards */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <StatCard
          icon={<FileText className="size-3.5" aria-hidden />}
          label={t('market.stat.notices')}
          value={String(overview.total_notices)}
        />
        <StatCard
          icon={<Trophy className="size-3.5" aria-hidden />}
          label={t('market.stat.awards')}
          value={String(overview.total_awards)}
        />
        <StatCard
          icon={<BarChart3 className="size-3.5" aria-hidden />}
          label={t('market.stat.volume')}
          value={formatEur(overview.total_award_value)}
        />
        <StatCard
          icon={<TrendingUp className="size-3.5" aria-hidden />}
          label={t('market.stat.avg')}
          value={formatEur(overview.avg_award_value)}
        />
        <StatCard
          icon={<Users className="size-3.5" aria-hidden />}
          label={t('market.stat.contractors')}
          value={String(overview.unique_contractors)}
        />
        <StatCard
          icon={<Landmark className="size-3.5" aria-hidden />}
          label={t('market.stat.authorities')}
          value={String(overview.unique_authorities)}
        />
      </div>

      {/* Top contractors + top authorities */}
      <div className="grid gap-4 lg:grid-cols-2">
        <TopListCard
          title={t('market.top.contractors')}
          subtitle={t('market.top.contractorsHint')}
          icon={<Trophy className="size-4 text-ink-2" aria-hidden />}
          entries={overview.top_contractors.map((c) => ({
            id: c.entity_id,
            name: c.name ?? c.entity_id.slice(0, 8),
            value: c.value != null ? formatEur(c.value) : '—',
            sortValue: c.value ?? 0,
          }))}
          onSelect={(entityId, name) =>
            setSelectedContractor({ entityId, name, candidates: compareCandidates })
          }
        />
        <TopListCard
          title={t('market.top.authorities')}
          subtitle={t('market.top.authoritiesHint')}
          icon={<Landmark className="size-4 text-ink-2" aria-hidden />}
          entries={overview.top_authorities.map((a) => ({
            id: a.entity_id,
            name: a.name ?? a.entity_id.slice(0, 8),
            value: a.awards != null ? `${a.awards} ${t('market.stat.notices')}` : '—',
            sortValue: a.awards ?? 0,
          }))}
        />
      </div>

      {/* Regional breakdown */}
      <Card className="border-rule bg-surface">
        <CardHeader className="gap-1 px-4 py-3">
          <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold text-ink">
            <MapPin className="size-4 text-ink-2" aria-hidden />
            {t('market.regional.title')}
          </CardTitle>
          <CardDescription className="text-xs text-ink-2">
            {t('market.regional.desc')}{' '}
            {selectedRegion && (
              <span className="font-medium text-ink">
                {t('market.regional.selected').replace('{name}', regionLabel ?? '')}
              </span>
            )}
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-0 px-0 pb-0">
          {regional.length === 0 && (
            <p className="mx-4 mb-4 rounded-md border border-dashed border-rule px-4 py-6 text-center text-xs text-ink-2">
              {t('market.regional.empty')}
            </p>
          )}
          {regional.length > 0 && (
            <RegionalBars snapshots={regional} highlight={selectedRegion} onSelect={changeRegion} />
          )}
        </CardContent>
      </Card>

      {/* Trends + seasonality */}
      <div className="grid gap-4 lg:grid-cols-2">
        <TrendingSectorsCard sectors={trends?.trending_sectors ?? []} />
        <SeasonalityCard
          monthlyAverages={trends?.seasonality.monthly_averages ?? {}}
          peak={trends?.seasonality.peak ?? null}
          trough={trends?.seasonality.trough ?? null}
          note={trends?.seasonality.note ?? null}
        />
      </div>

      <p className="text-[11px] text-ink-3">{t('market.sourceNote')}</p>

      {/* Contractor drill-down drawer (compare candidates = the source list
          of the clicked row: Austria-wide top 10, per-state landscape or
          per-state award winners) */}
      <ContractorDrawer
        entityId={selectedContractor?.entityId ?? null}
        name={selectedContractor?.name ?? null}
        onClose={() => setSelectedContractor(null)}
        candidates={selectedContractor?.candidates ?? []}
      />
    </div>
  );
}

/** Competitor[] → ContractorCandidate[] (drawer compare candidates). */
function toCandidates(list: Competitor[]): ContractorCandidate[] {
  return list.map((c) => ({ entityId: c.entity_id, name: c.name }));
}

/** AwardRecordView[] → ContractorCandidate[] (deduped by resolved winner). */
function toAwardCandidates(list: AwardRecordView[]): ContractorCandidate[] {
  const seen = new Set<string>();
  const out: ContractorCandidate[] = [];
  for (const a of list) {
    if (!a.winner_entity_id || !a.winner_name) continue;
    if (seen.has(a.winner_entity_id)) continue;
    seen.add(a.winner_entity_id);
    out.push({ entityId: a.winner_entity_id, name: a.winner_name });
  }
  return out;
}

function StatCard({ icon, label, value }: { icon: ReactNode; label: string; value: string }) {
  return (
    <div className="grid gap-1.5 rounded-md border border-rule bg-surface px-3 py-3">
      <div className="flex items-center gap-1.5 text-[11px] text-ink-2">
        <span className="text-ink-3">{icon}</span>
        {label}
      </div>
      <div className="data-number text-[15px] font-medium text-ink">{value}</div>
    </div>
  );
}

function TopListCard({
  title,
  subtitle,
  icon,
  entries,
  onSelect,
}: {
  title: string;
  subtitle: string;
  icon: ReactNode;
  entries: { id: string; name: string; value: string; sortValue: number }[];
  onSelect?: (entityId: string, name: string) => void;
}) {
  const sorted = [...entries].sort((a, b) => b.sortValue - a.sortValue).slice(0, 10);
  return (
    <Card className="border-rule bg-surface">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold text-ink">
          {icon}
          {title}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">{subtitle}</CardDescription>
      </CardHeader>
      <CardContent className="px-0 pb-0">
        {sorted.length === 0 && (
          <p className="mx-4 mb-4 rounded-md border border-dashed border-rule px-4 py-6 text-center text-xs text-ink-2">
            {t('market.empty')}
          </p>
        )}
        {sorted.length > 0 && (
          <ul className="divide-y divide-rule">
            {sorted.map((e, i) => (
              <li
                key={e.id}
                className="grid grid-cols-[24px_minmax(0,1fr)_auto] items-center gap-2 px-4 py-1.5 transition-colors hover:bg-accent"
              >
                <span className="data-number text-[11px] text-ink-3">{i + 1}.</span>
                {onSelect ? (
                  <button
                    type="button"
                    onClick={() => onSelect(e.id, e.name)}
                    className="min-w-0 truncate rounded-sm text-left text-[13px] font-medium text-ink underline-offset-2 transition-colors hover:underline focus-ring"
                    aria-label={t('market.profileAria').replace('{name}', e.name)}
                    title={e.name}
                  >
                    {e.name}
                  </button>
                ) : (
                  <span
                    className="min-w-0 truncate text-[13px] font-medium text-ink"
                    title={e.name}
                  >
                    {e.name}
                  </span>
                )}
                <span className="data-number whitespace-nowrap text-ink-2">{e.value}</span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function RegionalBars({
  snapshots,
  highlight,
  onSelect,
}: {
  snapshots: MarketSnapshot[];
  highlight?: string | null;
  onSelect?: (region: string) => void;
}) {
  const maxAwards = Math.max(1, ...snapshots.map((s) => s.total_awards));
  return (
    <ul className="divide-y divide-rule">
      {snapshots.map((snap) => {
        const region = snap.region ?? 'at';
        // Narrow the code into a const: the onClick closure loses the
        // narrowing from the ternary below.
        const regionCode = snap.region;
        const pct = Math.round((snap.total_awards / maxAwards) * 100);
        const active = snap.region != null && snap.region === highlight;
        return (
          <li
            key={region}
            className={cn(
              'grid grid-cols-[130px_minmax(0,1fr)_auto] items-center gap-3 px-4 py-1.5',
              active && 'bg-accent',
            )}
          >
            {onSelect && regionCode ? (
              <button
                type="button"
                onClick={() => onSelect(regionCode)}
                className={cn(
                  'truncate rounded-sm text-left text-[13px] font-medium text-ink transition-colors hover:underline underline-offset-2 focus-ring',
                  active && 'font-semibold',
                )}
                aria-label={t('market.landscapeAria').replace(
                  '{name}',
                  austrianStateName(regionCode),
                )}
              >
                {austrianStateName(regionCode)}
              </button>
            ) : (
              <span
                className={cn(
                  'truncate text-[13px] font-medium text-ink',
                  active && 'font-semibold',
                )}
              >
                {snap.region ? austrianStateName(snap.region) : t('market.regional.total')}
              </span>
            )}
            <div className="h-2 overflow-hidden rounded-sm bg-secondary">
              <div
                className={cn('h-full rounded-sm', active ? 'bg-primary' : 'bg-ink-3/50')}
                style={{ width: `${Math.max(3, pct)}%` }}
              />
            </div>
            <span className="data-number w-44 text-right whitespace-nowrap text-ink-2">
              {snap.total_awards} {t('market.stat.awards')} · {formatEur(snap.total_award_value)}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function TrendingSectorsCard({ sectors }: { sectors: MarketTrends['trending_sectors'] }) {
  return (
    <Card className="border-rule bg-surface">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold text-ink">
          <TrendingUp className="size-4 text-ink-2" aria-hidden />
          {t('market.trends.title')}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">{t('market.trends.desc')}</CardDescription>
      </CardHeader>
      <CardContent className="px-0 pb-0">
        {sectors.length === 0 && (
          <p className="mx-4 mb-4 rounded-md border border-dashed border-rule px-4 py-6 text-center text-xs text-ink-2">
            {t('market.trends.empty')}
          </p>
        )}
        {sectors.length > 0 && (
          <ul className="divide-y divide-rule">
            {sectors.map((s) => {
              const up = s.change_pct >= 0;
              return (
                <li
                  key={s.cpv_prefix}
                  className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-4 py-1.5 transition-colors hover:bg-accent"
                >
                  <div className="min-w-0">
                    <p className="truncate text-[13px] font-medium text-ink">{s.name}</p>
                    <p className="data-number text-[10px] text-ink-3">
                      {t('market.trends.cpvLine')
                        .replace('{cpv}', s.cpv_prefix)
                        .replace('{prior}', String(s.prior_count))
                        .replace('{current}', String(s.current_count))}
                    </p>
                  </div>
                  <Badge
                    variant={up ? 'success' : 'destructive'}
                    className="px-1.5 py-0 text-[11px]"
                    aria-label={`${lt('Veränderung', 'Change')} ${s.change_pct} %`}
                  >
                    {up ? (
                      <ArrowUpRight className="size-3" aria-hidden />
                    ) : (
                      <ArrowDownRight className="size-3" aria-hidden />
                    )}
                    <span className="data-number">
                      {up ? '+' : ''}
                      {s.change_pct.toLocaleString('de-AT', {
                        maximumFractionDigits: 1,
                      })}
                      %
                    </span>
                  </Badge>
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function SeasonalityCard({
  monthlyAverages,
  peak,
  trough,
  note,
}: {
  monthlyAverages: Record<string, number>;
  peak: string | null;
  trough: string | null;
  note: string | null;
}) {
  const hasData = Object.keys(monthlyAverages).length > 0;
  const max = Math.max(1, ...Object.values(monthlyAverages));
  const peakMonth = peak ? Number(peak.replace('month-', '')) : null;
  const troughMonth = trough ? Number(trough.replace('month-', '')) : null;

  return (
    <Card className="border-rule bg-surface">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold text-ink">
          <BarChart3 className="size-4 text-ink-2" aria-hidden />
          {t('market.season.title')}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">{t('market.season.desc')}</CardDescription>
      </CardHeader>
      <CardContent className="px-4 pb-4">
        {!hasData && (
          <p className="rounded-md border border-dashed border-rule px-4 py-6 text-center text-xs text-ink-2">
            {t('market.season.empty')}
          </p>
        )}
        {hasData && (
          <div className="grid gap-2">
            <div
              className="flex h-28 items-end gap-1.5"
              role="img"
              aria-label={t('market.season.aria')}
            >
              {MONTHS.map((label, idx) => {
                const key = String(idx + 1).padStart(2, '0');
                const value = monthlyAverages[key] ?? 0;
                const height = Math.round((value / max) * 100);
                const isPeak = peakMonth === idx + 1;
                const isTrough = troughMonth === idx + 1;
                return (
                  <div key={key} className="flex min-w-0 flex-1 flex-col items-center gap-1">
                    <span className="data-number text-[10px] text-ink-3">
                      {value > 0 ? value.toLocaleString('de-AT') : ''}
                    </span>
                    <div className="flex h-20 w-full items-end rounded-sm bg-secondary/60">
                      <div
                        className={cn(
                          'w-full rounded-sm',
                          isPeak ? 'bg-primary' : isTrough ? 'bg-warn' : 'bg-ink-3/40',
                        )}
                        style={{ height: `${Math.max(2, height)}%` }}
                      />
                    </div>
                    <span
                      className={cn(
                        'data-number text-[10px]',
                        isPeak
                          ? 'font-semibold text-ink'
                          : isTrough
                            ? 'font-semibold text-warn'
                            : 'text-ink-3',
                      )}
                    >
                      {label}
                    </span>
                  </div>
                );
              })}
            </div>
            {note && <p className="text-[10px] text-ink-3">{note}</p>}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
