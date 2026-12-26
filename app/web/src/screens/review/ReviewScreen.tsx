import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ChevronDown,
  CircleCheck,
  CircleX,
  FileSearch,
  ShieldAlert,
  ShieldCheck,
  TriangleAlert,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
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
import { Tabs, TabsList, TabsPanel, TabsTrigger } from '@/components/ui/tabs';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { CitationDisplay } from '@/components/shared/CitationDisplay';
import { SeverityBadge } from '@/components/shared/StatusIndicators';
import { PagerBar, usePaging, useScrollToTableTop } from '@/components/shared/PagedRows';
import { useBeleg, type BelegSelection } from '@/state/BelegContext';
import { usePipeline } from '@/state/PipelineContext';
import { formatConfidence, formatEur, formatQty, plural } from '@/lib/format';
import { formatCount } from '@/screens/pipeline/format';
import { t } from '@/lib/i18n';
import { pricedLvTotals } from '@/lib/pricing';
import { supplierName } from '@/lib/suppliers';
import { cn } from '@/lib/utils';
import {
  REVIEW_CONFIDENCE_THRESHOLD,
  exportBlocked,
  reportSummary,
  totalPrice,
  type PricedPosition,
  type Supplier,
  type Violation,
} from '@/types/contracts';
import type { ReviewBundle, UngroundedOffer } from '@/api/types';
import { PreisspiegelScreen } from '@/screens/preisspiegel/PreisspiegelScreen';
import { PositionDetail } from './PositionDetail';
import { EmptyState, ErrorBanner, PositionSkeletonRows } from './ReviewShared';

/* ---------------------------------------------------------------------- */
/* Decision routing (identical semantics to the engine: KO > needs-review  */
/* > ok; needs-review = low confidence OR unconfirmed estimate/historical) */
/* ---------------------------------------------------------------------- */

type PositionState = 'ok' | 'review' | 'ko';
type PositionFilter = 'all' | 'review' | 'ko';

/** Mirrors extraction: below the confidence threshold the position needs review. */
function needsReviewOf(p: PricedPosition): boolean {
  return (
    p.confidence < REVIEW_CONFIDENCE_THRESHOLD ||
    ((p.origin === 'estimate' || p.origin === 'historical') && !p.reviewed_by)
  );
}

function koNumbersOf(bundle: ReviewBundle): Set<string> {
  return new Set(
    bundle.report.violations
      .filter((v) => v.severity === 'KO' && v.position_number)
      .map((v) => v.position_number as string),
  );
}

interface ReviewCounts {
  total: number;
  ok: number;
  review: number;
  ko: number;
  blocked: boolean;
}

function reviewCounts(bundle: ReviewBundle): ReviewCounts {
  const koNumbers = koNumbersOf(bundle);
  let ok = 0;
  let review = 0;
  let ko = 0;
  for (const p of bundle.priced_lv.positions) {
    if (koNumbers.has(p.position_number)) ko += 1;
    else if (needsReviewOf(p)) review += 1;
    else ok += 1;
  }
  return {
    total: bundle.priced_lv.positions.length,
    ok,
    review,
    ko,
    blocked: exportBlocked(bundle.report),
  };
}

/**
 * Review screen — the core screen. Segmented control between the
 * Preisspiegel matrix and the priced positions view with the compliance
 * status, ungrounded offers and the Angebotssumme.
 */
export function ReviewScreen() {
  const { preisspiegel, review } = usePipeline();
  const [tab, setTab] = useState<string>(() => (preisspiegel ? 'preisspiegel' : 'positionen'));

  const counts = useMemo(() => (review ? reviewCounts(review) : null), [review]);

  return (
    <Tabs value={tab} onValueChange={setTab}>
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid min-w-0 gap-1">
          <h1 className="font-display text-xl font-semibold text-ink">{t('review.title')}</h1>
          {counts && <ReviewSummary counts={counts} />}
        </div>
        <TabsList aria-label={t('review.tabsAria')}>
          <TabsTrigger value="preisspiegel">{t('nav.preisspiegel')}</TabsTrigger>
          <TabsTrigger value="positionen">{t('home.stage.positions')}</TabsTrigger>
        </TabsList>
      </header>
      <TabsPanel>{tab === 'preisspiegel' ? <PreisspiegelScreen /> : <PositionsView />}</TabsPanel>
    </Tabs>
  );
}

/** One-line state summary under the title: real data only, counts in mono. */
function ReviewSummary({ counts: c }: { counts: ReviewCounts }) {
  return (
    <p
      className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[13px] text-ink-2"
      data-testid="review-summary"
    >
      <span className="data-number text-ink">{formatCount(c.total)}</span>
      <span>{plural(c.total, t('review.summary.position'), t('home.stage.positions'))}</span>
      <span aria-hidden className="text-ink-3">
        ,
      </span>
      <span className="data-number">{formatCount(c.ok)}</span>
      <span>{t('review.summary.reviewed')}</span>
      <span aria-hidden className="text-ink-3">
        ,
      </span>
      <span className="data-number">{formatCount(c.review + c.ko)}</span>
      <span>{t('review.summary.outstanding')}</span>
      {c.blocked && (
        <Badge variant="destructive" className="ml-1 gap-1">
          <CircleX className="size-3" aria-hidden />
          {t('gate.locked')}
        </Badge>
      )}
    </p>
  );
}

function PositionsView() {
  const { review, loading, error, errorDetail, refresh, tender, status } = usePipeline();
  const { selectBeleg } = useBeleg();
  const navigate = useNavigate();
  const [filter, setFilter] = useState<PositionFilter>('all');
  // One expanded position detail at a time (pilot): the row click or the
  // chevron toggles it.
  const [expanded, setExpanded] = useState<string | null>(null);

  // Hooks MUST run unconditionally (rules of hooks): before any early return.
  // Windowed pagination — real tenders render 800+ positions; inert until
  // review data exists.
  const positions = useMemo(() => review?.priced_lv.positions ?? [], [review]);
  const positionsText = useMemo(() => review?.positions_text ?? {}, [review]);
  // The review flow keys on tender_id == pipeline_id (same derivation as the
  // pipeline context); the position actions take the same id as fetchReview.
  const apiTenderId = tender?.tender_id ?? status?.pipeline_id ?? null;
  const koByPosition = useMemo(() => {
    const map = new Map<string, Violation[]>();
    for (const v of review?.report.violations ?? []) {
      if (v.severity !== 'KO' || !v.position_number) continue;
      const list = map.get(v.position_number);
      if (list) list.push(v);
      else map.set(v.position_number, [v]);
    }
    return map;
  }, [review]);
  const filtered = useMemo(() => {
    if (filter === 'all') return positions;
    return positions.filter((p) => {
      const hasKo = koByPosition.has(p.position_number);
      return filter === 'ko' ? hasKo : !hasKo && needsReviewOf(p);
    });
  }, [positions, filter, koByPosition]);
  const paging = usePaging(filtered.length);
  const [tableRef, scrollToTop] = useScrollToTableTop();
  useEffect(() => {
    scrollToTop();
  }, [paging.page, scrollToTop]);

  const handleFilter = (next: PositionFilter) => {
    setFilter(next);
    paging.reset();
  };

  if (loading) {
    return (
      <Card className="overflow-hidden overflow-x-auto">
        <Table aria-label={t('review.tableAria')} aria-busy="true">
          <PositionLedgerHeader />
          <TableBody>
            <PositionSkeletonRows rows={8} />
          </TableBody>
        </Table>
      </Card>
    );
  }

  if (error)
    return <ErrorBanner message={error} detail={errorDetail} onRetry={() => void refresh()} />;

  if (!review) {
    return (
      <EmptyState
        title={t('app.noTender')}
        hint={t('review.empty.hint')}
        actionLabel={t('review.empty.action')}
        onAction={() => navigate('/upload')}
      />
    );
  }

  const { priced_lv, report, ungrounded_offers, suppliers } = review;
  const summary = reportSummary(report);
  const blocked = exportBlocked(report);
  const totals = pricedLvTotals(priced_lv);
  const pagePositions = filtered.slice(paging.from, paging.to);

  return (
    <div className="grid gap-4">
      <TotalsCard totals={totals} ustPercent={priced_lv.umsatzsteuer_percent} />

      <ComplianceStrip summary={summary} blocked={blocked} />

      <div ref={tableRef} className="grid scroll-mt-20 gap-0">
        <div className="flex flex-wrap items-center justify-between gap-2 px-1 pb-2">
          <PositionFilterBar
            filter={filter}
            positions={positions}
            koByPosition={koByPosition}
            onFilter={handleFilter}
          />
          <p className="text-[12px] text-ink-2" data-testid="filter-count">
            <span className="data-number font-medium text-ink">{formatCount(filtered.length)}</span>{' '}
            {plural(filtered.length, t('review.summary.position'), t('home.stage.positions'))}
          </p>
        </div>
        <Card className="overflow-hidden overflow-x-auto">
          <PagerBar paging={paging} label={t('home.stage.positions')} />
          <Table aria-label={t('review.tableAria')}>
            <caption className="sr-only">{t('review.tableAria')}</caption>
            <PositionLedgerHeader />
            <TableBody>
              {pagePositions.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={10} className="py-10 text-center">
                    <div className="grid justify-items-center gap-2">
                      <p className="text-[13px] text-ink-2">
                        {positions.length === 0
                          ? t('review.empty.title')
                          : t('review.empty.filtered')}
                      </p>
                      {positions.length === 0 ? (
                        <Button variant="outline" size="sm" onClick={() => navigate('/upload')}>
                          {t('review.empty.action')}
                        </Button>
                      ) : (
                        <Button variant="outline" size="sm" onClick={() => handleFilter('all')}>
                          {t('review.empty.showAll')}
                        </Button>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              ) : (
                pagePositions.map((p) => (
                  <PositionRow
                    key={p.position_number}
                    position={p}
                    koViolations={koByPosition.get(p.position_number) ?? []}
                    suppliers={suppliers}
                    langtext={positionsText[p.position_number]}
                    tenderId={apiTenderId}
                    expanded={expanded === p.position_number}
                    onToggle={() =>
                      setExpanded((cur) => (cur === p.position_number ? null : p.position_number))
                    }
                    onRefreshed={refresh}
                    onSelectBeleg={selectBeleg}
                  />
                ))
              )}
            </TableBody>
          </Table>
        </Card>
        <p className="flex items-center gap-1.5 px-1 pt-2 text-xs text-ink-3">
          <FileSearch className="size-3.5 shrink-0" aria-hidden />
          {t('review.belegHint')}
        </p>
      </div>

      <UngroundedCard offers={ungrounded_offers} suppliers={suppliers} />
    </div>
  );
}

/* ---------------------------------------------------------------------- */
/* Filter — segmented control (active = ink on surface, never brand; the    */
/* brand accent is reserved for the Freigabe gate)                          */
/* ---------------------------------------------------------------------- */

function PositionFilterBar({
  filter,
  positions,
  koByPosition,
  onFilter,
}: {
  filter: PositionFilter;
  positions: PricedPosition[];
  koByPosition: Map<string, Violation[]>;
  onFilter: (f: PositionFilter) => void;
}) {
  const counts = useMemo(() => {
    let review = 0;
    let ko = 0;
    for (const p of positions) {
      if (koByPosition.has(p.position_number)) ko += 1;
      else if (needsReviewOf(p)) review += 1;
    }
    return { review, ko };
  }, [positions, koByPosition]);

  const items: { key: PositionFilter; label: string; count: number }[] = [
    { key: 'all', label: t('common.all'), count: positions.length },
    { key: 'review', label: t('review.filter.review'), count: counts.review },
    { key: 'ko', label: t('severity.KO'), count: counts.ko },
  ];

  return (
    <div
      role="group"
      aria-label={t('review.filterAria')}
      data-testid="position-filter"
      className="inline-flex items-center rounded-md border border-rule bg-surface p-0.5"
    >
      {items.map((item) => {
        const active = filter === item.key;
        return (
          <button
            key={item.key}
            type="button"
            aria-pressed={active}
            onClick={() => onFilter(item.key)}
            className={cn(
              'focus-ring inline-flex h-7 items-center gap-1.5 rounded-sm border px-2.5 text-xs font-medium transition-colors',
              active
                ? 'border-rule-strong bg-surface text-ink'
                : 'border-transparent text-ink-2 hover:text-ink',
            )}
          >
            {item.label}
            <span
              className={cn('data-number text-[11px]', active ? 'text-ink-2' : 'text-ink-3')}
              data-testid={`filter-count-${item.key}`}
            >
              {formatCount(item.count)}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/* ---------------------------------------------------------------------- */
/* Position ledger — the Preisspiegel row system (hairlines, hover, mono)   */
/* ---------------------------------------------------------------------- */

function PositionLedgerHeader() {
  return (
    <TableHeader>
      <TableRow>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 w-20 bg-surface">
          {t('common.status')}
        </TableHead>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 bg-surface">
          {t('review.col.position')}
        </TableHead>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 bg-surface">
          {t('review.col.kurztext')}
        </TableHead>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 bg-surface text-right">
          {t('review.col.qty')}
        </TableHead>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 bg-surface">
          {t('review.col.unit')}
        </TableHead>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 bg-surface text-right">
          {t('review.col.ep')}
        </TableHead>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 bg-surface text-right">
          {t('review.col.total')}
        </TableHead>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 bg-surface">
          {t('review.col.origin')}
        </TableHead>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 bg-surface">
          {t('review.col.supplier')}
        </TableHead>
        <TableHead scope="col" className="sticky top-0 z-10 h-9 bg-surface">
          {t('review.col.beleg')}
        </TableHead>
      </TableRow>
    </TableHeader>
  );
}

function PositionRow({
  position: p,
  koViolations,
  suppliers,
  langtext,
  tenderId,
  expanded,
  onToggle,
  onRefreshed,
  onSelectBeleg,
}: {
  position: PricedPosition;
  koViolations: Violation[];
  suppliers: Supplier[];
  langtext: string | null | undefined;
  tenderId: string | null;
  expanded: boolean;
  onToggle: () => void;
  onRefreshed: () => Promise<void>;
  onSelectBeleg: (b: BelegSelection) => void;
}) {
  const state: PositionState = koViolations.length > 0 ? 'ko' : needsReviewOf(p) ? 'review' : 'ok';
  const eventual = p.item_type === 'Eventualposition';
  const detailId = `position-detail-${p.position_number}`;
  const toggleAria = t('review.row.expandAria').replace('{nr}', p.position_number);

  return (
    <>
      <TableRow
        className={cn('cursor-pointer', expanded && 'bg-muted/40')}
        onClick={(e) => {
          // Interactive children keep their own clicks (Beleg button, chevron).
          if ((e.target as HTMLElement).closest('button, a, input, textarea, select')) return;
          onToggle();
        }}
      >
        <TableCell className="py-1.5">
          <StatusCell state={state} confidence={p.confidence} kos={koViolations} />
        </TableCell>
        <TableCell className="py-1.5">
          <span className="grid gap-0.5">
            <span className="flex items-center gap-1">
              <Button
                variant="ghost"
                size="sm"
                className="size-6 p-0 text-ink-2"
                onClick={onToggle}
                aria-expanded={expanded}
                aria-controls={detailId}
                aria-label={toggleAria}
                data-testid={`row-toggle-${p.position_number}`}
              >
                <ChevronDown
                  className={cn('size-4 transition-transform', !expanded && '-rotate-90')}
                  aria-hidden
                />
              </Button>
              <span className="data-number whitespace-nowrap">{p.position_number}</span>
            </span>
            {eventual && (
              <span className="pl-7 text-[10px] text-ink-3">{t('item.Eventualposition')}</span>
            )}
          </span>
        </TableCell>
        <TableCell className="min-w-48 py-1.5 text-[13px]">{p.kurztext}</TableCell>
        <TableCell className="data-number py-1.5 text-right">{formatQty(p.quantity)}</TableCell>
        <TableCell className="py-1.5 text-[12px] text-ink-2">{p.unit}</TableCell>
        <TableCell className="data-number py-1.5 text-right">{formatEur(p.unit_price)}</TableCell>
        <TableCell
          className={cn('data-number py-1.5 text-right font-medium', state === 'ko' && 'text-ko')}
        >
          {formatEur(totalPrice(p))}
        </TableCell>
        <TableCell className="py-1.5">
          {p.origin === 'historical' ? (
            <Badge
              variant="secondary"
              className="px-1.5 py-0 text-[10px]"
              title={t('review.engine.historicalHint')}
            >
              {t('origin.historical')}
            </Badge>
          ) : p.origin === 'estimate' ? (
            <Badge
              variant="outline"
              className="px-1.5 py-0 text-[10px]"
              title={t('review.engine.estimateHint')}
            >
              {t('origin.estimate')}
            </Badge>
          ) : p.origin === 'manual' ? (
            <Badge
              variant="outline"
              className="px-1.5 py-0 text-[10px]"
              title={p.notes ?? t('origin.manual')}
            >
              {t('origin.manual')}
            </Badge>
          ) : (
            <span className="text-[12px] text-ink-2">{t(`origin.${p.origin}`)}</span>
          )}
        </TableCell>
        <TableCell className="min-w-32 py-1.5 text-[12px] text-ink-2">
          {p.source_supplier_id ? supplierName(suppliers, p.source_supplier_id) : '—'}
        </TableCell>
        <TableCell className="py-1.5">
          <CitationDisplay
            citation={p.citation}
            onSelect={(citation) =>
              onSelectBeleg({
                citation,
                meta: {
                  position: p.position_number,
                  supplier: p.source_supplier_id
                    ? supplierName(suppliers, p.source_supplier_id)
                    : null,
                  supplierId: p.source_supplier_id,
                  price: p.unit_price,
                  origin: p.origin,
                  quoteId: p.source_quote_id,
                  confidence: p.confidence,
                },
              })
            }
          />
        </TableCell>
      </TableRow>
      {expanded && tenderId != null && (
        <TableRow className="hover:bg-transparent">
          <TableCell colSpan={10} id={detailId} className="bg-muted/20 px-4 py-3">
            <PositionDetail
              position={p}
              langtext={langtext}
              tenderId={tenderId}
              showOverride={state !== 'ok' || p.origin === 'manual'}
              onRefreshed={onRefreshed}
            />
          </TableCell>
        </TableRow>
      )}
    </>
  );
}

/**
 * Status cell: tint + icon + short German label (never color alone) plus the
 * prefill confidence as mono %. KO carries the reason: code inline, full
 * message in the dismissible tooltip (focusable, Esc closes).
 */
function StatusCell({
  state,
  confidence,
  kos,
}: {
  state: PositionState;
  confidence: number;
  kos: Violation[];
}) {
  const pct = (
    <span
      className={cn(
        'data-number shrink-0',
        state === 'review' ? 'font-medium text-warn' : 'text-ink-2',
      )}
    >
      {formatConfidence(confidence)}
    </span>
  );

  if (state === 'ok') {
    return (
      <span className="inline-flex items-center gap-2 whitespace-nowrap">
        <span className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-ok-bg px-1.5 py-0.5 text-xs font-medium text-ok">
          <CircleCheck className="size-3.5 shrink-0" aria-hidden />
          {t('review.status.ok')}
        </span>
        {pct}
      </span>
    );
  }

  if (state === 'review') {
    return (
      <span className="inline-flex items-center gap-2 whitespace-nowrap">
        <span className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-warn-bg px-1.5 py-0.5 text-xs font-medium text-warn">
          <TriangleAlert className="size-3.5 shrink-0" aria-hidden />
          {t('confidence.needsReview')}
        </span>
        {pct}
      </span>
    );
  }

  const reason = kos.map((v) => v.message).join(' ');
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          tabIndex={0}
          aria-label={`${t('severity.KO')}: ${reason}`}
          className="focus-ring inline-flex cursor-help items-center gap-2 whitespace-nowrap rounded-sm"
          data-testid="status-ko"
        >
          <span className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-ko-bg px-1.5 py-0.5 text-xs font-medium text-ko">
            <CircleX className="size-3.5 shrink-0" aria-hidden />
            {t('severity.KO')}
          </span>
          <span className="data-number max-w-40 truncate text-ko">{kos[0]?.code}</span>
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-80">
        <ul className="grid gap-1.5">
          {kos.map((v) => (
            <li key={v.violation_id}>
              <p className="font-mono text-[11px]">{v.code}</p>
              <p className="text-[11px]">{v.message}</p>
            </li>
          ))}
        </ul>
      </TooltipContent>
    </Tooltip>
  );
}

function ComplianceStrip({
  summary,
  blocked,
}: {
  summary: { KO: number; WARNING: number; INFO: number };
  blocked: boolean;
}) {
  return (
    <div
      role="status"
      data-testid="compliance-strip"
      className={cn(
        'flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border px-4 py-3',
        blocked ? 'border-ko/40 bg-ko-bg' : 'border-ok/40 bg-ok-bg',
      )}
    >
      {blocked ? (
        <ShieldAlert className="size-5 shrink-0 text-ko" aria-hidden />
      ) : (
        <ShieldCheck className="size-5 shrink-0 text-ok" aria-hidden />
      )}
      <div className="grid min-w-0 gap-0.5">
        <p className={cn('text-[13px] font-medium', blocked ? 'text-ko' : 'text-ok')}>
          {blocked ? t('review.compliance.blockedTitle') : t('review.compliance.okTitle')}
        </p>
        <p className="text-xs text-ink-2">
          {blocked ? t('review.compliance.blockedBody') : t('review.compliance.okBody')}
        </p>
      </div>
      <div className="ml-auto flex items-center gap-4">
        {(['KO', 'WARNING', 'INFO'] as const).map((s) => (
          <span key={s} className="inline-flex items-center gap-1.5">
            <SeverityBadge severity={s} />
            <span className="data-number text-[12px] text-ink-2">{summary[s]}</span>
          </span>
        ))}
      </div>
    </div>
  );
}

/** Null figure: muted em-dash plus sr-only text (never "x", never like 0). */
function NullFig() {
  return (
    <>
      <span aria-hidden className="data-number text-ink-3">
        —
      </span>
      <span className="sr-only">{t('review.ungrounded.noData')}</span>
    </>
  );
}

function UngroundedCard({
  offers,
  suppliers,
}: {
  offers: UngroundedOffer[];
  suppliers: Supplier[];
}) {
  return (
    <Card>
      <CardHeader className="gap-1">
        <CardTitle className="font-display text-[13px] font-semibold tracking-wide">
          {t('review.ungrounded.title')}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">
          {t('review.ungrounded.desc')}
        </CardDescription>
      </CardHeader>
      <CardContent className="pb-4">
        {offers.length === 0 ? (
          <p className="text-xs text-ink-3">{t('review.ungrounded.empty')}</p>
        ) : (
          <ul className="divide-y divide-rule border-y border-rule">
            {offers.map((o) => (
              <li
                key={o.quote_id}
                className="grid gap-x-3 gap-y-0.5 px-2 py-1.5 text-[13px] sm:grid-cols-[auto_auto_1fr_auto]"
              >
                <Badge variant="warning" className="self-center">
                  {t('confidence.ungrounded')}
                </Badge>
                <span className="data-number self-center">{o.position_number}</span>
                <span className="min-w-0 self-center text-ink-2">
                  {supplierName(suppliers, o.supplier_id)}
                </span>
                <span className="data-number self-center text-right">
                  {formatEur(o.unit_price)}
                </span>
                <span className="col-span-full flex flex-wrap items-baseline gap-x-4 gap-y-0.5 text-xs text-ink-2">
                  <span>
                    <span className="text-ink-3">{t('review.col.qty')} </span>
                    {o.quantity != null ? (
                      <span className="data-number">{formatQty(o.quantity)}</span>
                    ) : (
                      <NullFig />
                    )}
                  </span>
                  <span>
                    <span className="text-ink-3">{t('review.col.unit')} </span>
                    {o.unit != null ? o.unit : <NullFig />}
                  </span>
                  <span>
                    <span className="text-ink-3">{t('review.ungrounded.total')} </span>
                    {o.total != null ? (
                      <span className="data-number">{formatEur(o.total)}</span>
                    ) : (
                      <NullFig />
                    )}
                  </span>
                </span>
                <span className="col-span-full text-xs text-ink-2">{o.reason}</span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function TotalsCard({
  totals,
  ustPercent,
}: {
  totals: { netto: number; eventual: number; ust: number; brutto: number };
  ustPercent: number;
}) {
  return (
    <Card data-testid="offer-totals">
      <CardHeader className="gap-1 pb-0">
        <CardTitle className="font-display text-[13px] font-semibold tracking-wide">
          {t('export.summary')}
        </CardTitle>
      </CardHeader>
      <CardContent className="pb-4 pt-2">
        <dl className="flex flex-wrap items-baseline gap-x-8 gap-y-2">
          <div className="grid gap-0.5">
            <dt className="text-[12px] text-ink-2">{t('export.netto')}</dt>
            <dd className="data-number text-[15px] font-medium text-ink">
              {formatEur(totals.netto)}
            </dd>
          </div>
          <div className="grid gap-0.5">
            <dt className="text-[12px] text-ink-2">{t('export.eventual')}</dt>
            <dd className="data-number text-ink-2">{formatEur(totals.eventual)}</dd>
          </div>
          <div className="grid gap-0.5">
            <dt className="text-[12px] text-ink-2">
              {t('export.ust')} (<span className="data-number">{ustPercent}</span> %)
            </dt>
            <dd className="data-number text-ink-2">{formatEur(totals.ust)}</dd>
          </div>
          <div className="grid gap-0.5">
            <dt className="text-[12px] font-medium text-ink">{t('export.brutto')}</dt>
            <dd className="data-number text-lg font-semibold text-ink">
              {formatEur(totals.brutto)}
            </dd>
          </div>
        </dl>
      </CardContent>
    </Card>
  );
}
