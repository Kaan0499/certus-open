import { useState, useEffect, useCallback } from 'react';
import { Bell, BookmarkPlus, Clock, RefreshCw, Search, X } from 'lucide-react';
import {
  ApiError,
  fetchTenders,
  fetchSavedSearches,
  createSavedSearch,
  deleteSavedSearch,
  fetchAlerts,
  type TenderListItem,
  type SavedSearchOut,
  type AlertItem,
} from '@/api';
import { t } from '@/lib/i18n';
import { formatEur, formatDate } from '@/lib/format';
import { formatCount } from '@/screens/pipeline/format';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select } from '@/components/ui/select';
import { cn } from '@/lib/utils';

/**
 * DiscoveryScreen — "Ausschreibungen". Search + filters over the ingested
 * TED/USP notices; saved searches and matched-notice alerts. Swiss Ledger
 * register: utility screen, zero brand accent — labeled filter bar, hairline
 * ledger rows with row hover, mono values right-aligned, deadline as a tint +
 * icon + label chip (never color alone).
 */

const SOURCES = ['ted', 'usp'];

type DisplayTender = TenderListItem & { daysLeft: number | null };

export function DiscoveryScreen() {
  const [items, setItems] = useState<DisplayTender[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(25);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [q, setQ] = useState('');
  const [cpv, setCpv] = useState('');
  const [deadlineAfter, setDeadlineAfter] = useState('');
  const [deadlineBefore, setDeadlineBefore] = useState('');
  const [authority, setAuthority] = useState('');
  const [source, setSource] = useState('');
  const [sort, setSort] = useState('-publication_date');

  const [savedSearches, setSavedSearches] = useState<SavedSearchOut[]>([]);
  const [saveName, setSaveName] = useState('');
  const [showSaveDialog, setShowSaveDialog] = useState(false);

  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [alertCount, setAlertCount] = useState(0);
  const [showAlerts, setShowAlerts] = useState(false);

  const loadTenders = useCallback(() => {
    setLoading(true);
    setError(null);
    const params: Record<string, string | number | boolean | undefined> = {
      page,
      page_size: pageSize,
      sort,
    };
    if (q) params.q = q;
    if (cpv) params.cpv = cpv;
    if (deadlineAfter) params.deadline_after = deadlineAfter;
    if (deadlineBefore) params.deadline_before = deadlineBefore;
    if (authority) params.authority = authority;
    if (source) params.source = source;
    // Days-left is computed in the load callback (not during render) to keep
    // the render function pure — react-compiler/impure-functions rule.
    const nowMs = Date.now();
    return fetchTenders(params as never)
      .then((data) => {
        const withDays: DisplayTender[] = data.items.map((n) => ({
          ...n,
          daysLeft: n.deadline
            ? Math.ceil((new Date(n.deadline).getTime() - nowMs) / 86400000)
            : null,
        }));
        setItems(withDays);
        setTotal(data.total);
        setError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof ApiError && err.status === 0) {
          setError(t('error.network'));
        } else if (err instanceof ApiError) {
          setError(err.message);
        } else {
          setError(t('error.unexpected'));
        }
      })
      .finally(() => {
        setLoading(false);
      });
  }, [page, pageSize, q, cpv, deadlineAfter, deadlineBefore, authority, source, sort]);

  useEffect(() => {
    void loadTenders();
  }, [loadTenders]);

  const loadSavedSearches = useCallback(
    () =>
      fetchSavedSearches()
        .then(setSavedSearches)
        .catch(() => {
          // silent
        }),
    [],
  );

  useEffect(() => {
    void loadSavedSearches();
  }, [loadSavedSearches]);

  const loadAlerts = useCallback(
    () =>
      fetchAlerts(14)
        .then((data) => {
          setAlerts(data.alerts);
          setAlertCount(data.alerts.reduce((s, a) => s + a.matched_count, 0));
        })
        .catch(() => {
          // silent
        }),
    [],
  );

  useEffect(() => {
    void loadAlerts();
    const interval = setInterval(() => void loadAlerts(), 60000);
    return () => clearInterval(interval);
  }, [loadAlerts]);

  const handleSaveSearch = async () => {
    if (!saveName.trim()) return;
    try {
      await createSavedSearch({
        name: saveName.trim(),
        filters: {
          q,
          cpv,
          deadline_after: deadlineAfter,
          deadline_before: deadlineBefore,
          authority,
          source,
        },
      });
      setSaveName('');
      setShowSaveDialog(false);
      void loadSavedSearches();
    } catch {
      // silent
    }
  };

  const handleDeleteSearch = async (id: string) => {
    try {
      await deleteSavedSearch(id);
      void loadSavedSearches();
    } catch {
      // silent
    }
  };

  const getDaysLeft = (n: DisplayTender): number | null => n.daysLeft;

  const totalPages = Math.ceil(total / pageSize);

  const resetFilters = () => {
    setQ('');
    setCpv('');
    setAuthority('');
    setSource('');
    setDeadlineAfter('');
    setDeadlineBefore('');
    setPage(1);
  };

  return (
    <div className="grid gap-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid min-w-0 gap-1">
          <h1 className="font-display text-xl font-semibold text-ink">{t('nav.tenders')}</h1>
          <p className="flex items-center gap-1.5 text-[13px] text-ink-2">
            <span className="data-number font-medium text-ink">{formatCount(total)}</span>
            {t('discovery.results')}
          </p>
        </div>
      </header>

      {/* Search + filters */}
      <Card className="border-rule bg-surface">
        <CardContent className="grid gap-3 p-4">
          <div className="grid gap-x-3 gap-y-2 sm:grid-cols-2 lg:grid-cols-4">
            <div className="grid gap-1.5">
              <Label htmlFor="discovery-q" className="text-[11px] text-ink-2">
                {t('discovery.search')}
              </Label>
              <Input
                id="discovery-q"
                placeholder={t('discovery.searchPlaceholder')}
                value={q}
                onChange={(e) => setQ(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') setPage(1);
                }}
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="discovery-cpv" className="text-[11px] text-ink-2">
                {t('discovery.cpv')}
              </Label>
              <Input
                id="discovery-cpv"
                placeholder={t('discovery.cpv')}
                value={cpv}
                onChange={(e) => setCpv(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') setPage(1);
                }}
                className="font-mono"
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="discovery-deadline-after" className="text-[11px] text-ink-2">
                {t('discovery.deadlineFrom')}
              </Label>
              <Input
                id="discovery-deadline-after"
                type="date"
                value={deadlineAfter}
                onChange={(e) => setDeadlineAfter(e.target.value)}
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="discovery-deadline-before" className="text-[11px] text-ink-2">
                {t('discovery.deadlineTo')}
              </Label>
              <Input
                id="discovery-deadline-before"
                type="date"
                value={deadlineBefore}
                onChange={(e) => setDeadlineBefore(e.target.value)}
              />
            </div>
          </div>
          <div className="grid gap-x-3 gap-y-2 sm:grid-cols-2 lg:grid-cols-5">
            <div className="grid gap-1.5">
              <Label htmlFor="discovery-authority" className="text-[11px] text-ink-2">
                {t('discovery.authority')}
              </Label>
              <Input
                id="discovery-authority"
                placeholder={t('discovery.authority')}
                value={authority}
                onChange={(e) => setAuthority(e.target.value)}
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="discovery-source" className="text-[11px] text-ink-2">
                {t('discovery.source')}
              </Label>
              <Select
                id="discovery-source"
                value={source}
                onChange={(e) => setSource(e.target.value)}
              >
                <option value="">{t('common.all')}</option>
                {SOURCES.map((s) => (
                  <option key={s} value={s}>
                    {s === 'ted' ? t('discovery.sourceTed') : t('discovery.sourceUsp')}
                  </option>
                ))}
              </Select>
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="discovery-sort" className="text-[11px] text-ink-2">
                {t('discovery.sort')}
              </Label>
              <Select
                id="discovery-sort"
                value={sort}
                onChange={(e) => setSort(e.target.value)}
                aria-label={t('discovery.sort')}
              >
                <option value="-publication_date">{t('discovery.sortNewest')}</option>
                <option value="-estimated_value">{t('discovery.sortValue')}</option>
                <option value="deadline">{t('discovery.sortDeadline')}</option>
              </Select>
            </div>
            <div className="grid content-end gap-1.5">
              <Button variant="outline" onClick={resetFilters} className="justify-start">
                <RefreshCw className="size-3.5" aria-hidden />
                {t('discovery.reset')}
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Alerts + save search bar */}
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 flex-1 items-center gap-3">
          <div className="relative shrink-0">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setShowAlerts(!showAlerts)}
              aria-expanded={showAlerts}
            >
              <Bell className="size-4" aria-hidden />
              {t('discovery.alerts')}
              {alertCount > 0 && (
                <Badge variant="destructive" className="ml-1">
                  {alertCount}
                </Badge>
              )}
            </Button>
            {showAlerts && alerts.length > 0 && (
              <div className="absolute right-0 top-9 z-20 w-80 rounded-md border border-rule bg-popover p-3 shadow-popover">
                {alerts.map((a) => (
                  <div key={a.search_id} className="mb-2 grid gap-0.5 last:mb-0">
                    <p className="text-[13px] font-medium text-ink">{a.search_name}</p>
                    <p className="text-[11px] text-ink-2">
                      <span className="data-number">{a.matched_count}</span>{' '}
                      {t('discovery.results').toLowerCase()}
                    </p>
                    {a.notices.slice(0, 3).map((n) => (
                      <p key={n.id} className="truncate text-[11px] text-ink-3" title={n.title}>
                        {n.title}
                      </p>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </div>
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {savedSearches.map((s) => (
              <Badge key={s.id} variant="secondary" className="gap-1">
                <Search className="size-3" aria-hidden />
                {s.name}
                <button
                  type="button"
                  onClick={() => handleDeleteSearch(s.id)}
                  className="ml-0.5 rounded-sm text-ink-3 hover:text-ink focus-ring"
                  aria-label={t('discovery.deleteSearchAria').replace('{name}', s.name)}
                >
                  <X className="size-3" aria-hidden />
                </button>
              </Badge>
            ))}
          </div>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="shrink-0"
          onClick={() => setShowSaveDialog(!showSaveDialog)}
        >
          <BookmarkPlus className="size-3.5" aria-hidden />
          {t('discovery.saveSearch')}
        </Button>
      </div>

      {showSaveDialog && (
        <div className="grid max-w-md gap-2">
          <Label htmlFor="discovery-save-name" className="text-[11px] text-ink-2">
            {t('discovery.savedSearches')}
          </Label>
          <Input
            id="discovery-save-name"
            placeholder={t('discovery.saveSearchPlaceholder')}
            value={saveName}
            onChange={(e) => setSaveName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void handleSaveSearch();
            }}
          />
          <div className="flex gap-2">
            <Button size="sm" onClick={() => void handleSaveSearch()}>
              {t('common.save')}
            </Button>
            <Button variant="outline" size="sm" onClick={() => setShowSaveDialog(false)}>
              {t('common.cancel')}
            </Button>
          </div>
        </div>
      )}

      {/* Results */}
      {error && (
        <div className="grid gap-2">
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
          <div>
            <Button variant="outline" size="sm" onClick={() => void loadTenders()}>
              <RefreshCw className="size-3.5" aria-hidden />
              {t('common.retry')}
            </Button>
          </div>
        </div>
      )}
      {!error && loading && items.length === 0 && (
        <div
          className="grid gap-0 divide-y divide-rule rounded-md border border-rule bg-surface"
          aria-busy="true"
          aria-label={t('discovery.loading')}
        >
          {Array.from({ length: 6 }, (_, i) => (
            <div key={i} className="flex items-center justify-between gap-3 px-4 py-2.5">
              <div className="grid min-w-0 flex-1 gap-1">
                <div
                  className="h-3.5 animate-pulse rounded-sm bg-muted"
                  style={{ width: `${58 - i * 4}%` }}
                />
                <div className="h-2.5 w-40 animate-pulse rounded-sm bg-muted" />
              </div>
              <div className="h-3 w-20 shrink-0 animate-pulse rounded-sm bg-muted" />
            </div>
          ))}
        </div>
      )}
      {!error && !loading && items.length === 0 && (
        <div className="grid justify-items-center gap-2 rounded-md border border-dashed border-rule px-4 py-12 text-center">
          <Search className="size-5 text-ink-3" aria-hidden />
          <p className="font-display text-base font-semibold text-ink">
            {t('discovery.noResults')}
          </p>
          <p className="max-w-md text-sm text-ink-2">{t('discovery.emptyHint')}</p>
          <Button variant="outline" size="sm" className="mt-2" onClick={resetFilters}>
            <RefreshCw className="size-3.5" aria-hidden />
            {t('discovery.reset')}
          </Button>
        </div>
      )}
      {!error && items.length > 0 && (
        <Card className="overflow-hidden border-rule bg-surface">
          <ul className={cn('divide-y divide-rule', loading && 'opacity-60')} aria-busy={loading}>
            {items.map((n) => {
              const dr = getDaysLeft(n);
              return (
                <li
                  key={n.id}
                  className="grid gap-x-4 gap-y-1 px-4 py-2.5 transition-colors hover:bg-accent sm:grid-cols-[minmax(0,1fr)_auto]"
                >
                  <div className="min-w-0">
                    <p className="truncate text-[13px] font-medium text-ink" title={n.title}>
                      {n.title}
                    </p>
                    <p className="truncate text-xs text-ink-3" title={n.authority ?? undefined}>
                      {n.authority}
                    </p>
                  </div>
                  <div className="flex items-center gap-3 sm:justify-end">
                    {n.deadline && <DeadlineChip dr={dr} deadline={n.deadline} />}
                    {n.estimated_value != null && (
                      <span className="data-number whitespace-nowrap text-ink-2">
                        {formatEur(n.estimated_value)}
                      </span>
                    )}
                    <Badge variant="outline" className="text-[11px] text-ink-2">
                      {n.source === 'TED'
                        ? t('discovery.sourceTed')
                        : n.source === 'USP'
                          ? t('discovery.sourceUsp')
                          : n.source}
                    </Badge>
                  </div>
                </li>
              );
            })}
          </ul>
        </Card>
      )}

      {/* Pagination */}
      {totalPages > 1 && (
        <div className="flex items-center justify-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={page <= 1}
            onClick={() => setPage(page - 1)}
          >
            {t('common.back')}
          </Button>
          <span className="text-xs text-ink-2">
            <span className="data-number">{page}</span>
            {' / '}
            <span className="data-number">{totalPages}</span>
          </span>
          <Button
            variant="outline"
            size="sm"
            disabled={page >= totalPages}
            onClick={() => setPage(page + 1)}
          >
            {t('common.next')}
          </Button>
        </div>
      )}
    </div>
  );
}

/**
 * Deadline chip: tint + clock icon + German label (never color alone).
 * ko tint within 7 days, warn within 14, plain ink otherwise.
 */
function DeadlineChip({ dr, deadline }: { dr: number | null; deadline: string }) {
  const urgent = dr != null && dr <= 7;
  const soon = dr != null && dr > 7 && dr <= 14;
  const label =
    dr == null
      ? formatDate(deadline)
      : dr <= 0
        ? t('discovery.expired')
        : t('discovery.daysRemaining').replace('{n}', String(Math.abs(dr)));
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-0.5 text-xs font-medium whitespace-nowrap',
        urgent && 'bg-ko-bg text-ko',
        soon && 'bg-warn-bg text-warn',
        !urgent && !soon && 'text-ink-2',
      )}
    >
      <Clock className="size-3.5 shrink-0" aria-hidden />
      <span className="data-number">{label}</span>
    </span>
  );
}
