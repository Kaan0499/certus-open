import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  Check,
  CircleAlert,
  CircleCheck,
  Database,
  FileSearch,
  Loader2,
} from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { CitationDisplay } from '@/components/shared/CitationDisplay';
import { PagerBar, usePaging, useScrollToTableTop } from '@/components/shared/PagedRows';
import { useBeleg, type BelegSelection } from '@/state/BelegContext';
import { usePipeline } from '@/state/PipelineContext';
import { t } from '@/lib/i18n';
import { formatCount } from '@/screens/pipeline/format';
import { formatConfidence, formatEur, formatQty, plural } from '@/lib/format';
import { supplierName } from '@/lib/suppliers';
import { cn } from '@/lib/utils';
import {
  cheapestGrounded,
  preisspiegelCoverage,
  type PreisspiegelCell,
  type PreisspiegelRow,
  type Supplier,
} from '@/types/contracts';
import type { VaultFillsResult } from '@/api';
import { fetchAtlasLookup, parseMoney } from '@/api';
import type { AtlasMatch, AtlasRange } from '@/api';
import { AtlasRangeBar } from '@/screens/pricing/AtlasRangeBar';
import { EmptyState, ErrorBanner } from '@/screens/review/ReviewShared';

/**
 * Preisspiegel matrix: positions × suppliers with the grounded, cheapest and
 * selected offers highlighted. Native <table> in a bounded scroll region so
 * the header row AND the position column both stick; ungrounded cells are
 * dimmed, never selectable; nulls render per the null system (never like 0).
 * Rendered standalone under /preisspiegel and inside the Review screen.
 */
export function PreisspiegelScreen() {
  const { preisspiegel, loading, error, errorDetail, refresh, tender, status } = usePipeline();
  const { selectBeleg } = useBeleg();
  const navigate = useNavigate();

  // Hooks MUST run unconditionally (rules of hooks): they live at the top of
  // the component, before any early return. The paging window is inert until
  // data exists (usePaging(0) is a no-op).
  // Windowed pagination — real tenders render 800+ rows × N suppliers.
  const rowCount = preisspiegel?.preisspiegel.rows.length ?? 0;
  const paging = usePaging(rowCount);
  const [tableRef, scrollToTop] = useScrollToTableTop();
  const scrollRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    scrollToTop();
    // Optional call: jsdom (tests) does not implement Element.scrollTo.
    scrollRef.current?.scrollTo?.({ top: 0 });
  }, [paging.page, scrollToTop]);

  // Atlas prefill lookups for the current paged window, cached by position
  // number across pages. Hooks stay above the early returns (rules of hooks).
  const psPreisspiegel = preisspiegel?.preisspiegel ?? null;
  const psRows = psPreisspiegel?.rows ?? EMPTY_ROWS;
  const pageRows = useMemo(
    () => psRows.slice(paging.from, paging.to),
    [psRows, paging.from, paging.to],
  );
  const atlas = useAtlasLookups(psPreisspiegel?.preisspiegel_id ?? null, pageRows);

  if (loading) return <MatrixSkeleton />;

  if (error)
    return <ErrorBanner message={error} detail={errorDetail} onRetry={() => void refresh()} />;

  // Three empty branches with one obvious, working CTA each — no dead-ends:
  // 1. No tender at all (no tender AND no status in context, mirroring the
  //    context's tenderId derivation): the only next step is the upload.
  // 2. Tender loaded but no Preisspiegel yet: the pipeline is the right place.
  // 3. Preisspiegel exists but has zero rows: start the processing (pipeline).
  if (!preisspiegel) {
    if (tender == null && status == null) {
      return (
        <div data-testid="ps-empty-no-tender">
          <EmptyState
            title={t('ps.empty.noTenderTitle')}
            hint={t('ps.empty.noTenderHint')}
            actionLabel={t('nav.upload')}
            onAction={() => navigate('/upload')}
          />
        </div>
      );
    }
    return (
      <div data-testid="ps-empty-pipeline">
        <EmptyState
          title={t('ps.empty.title')}
          hint={t('ps.empty.hint')}
          actionLabel={t('home.next.pipelineCta')}
          onAction={() => navigate('/pipeline')}
        />
      </div>
    );
  }

  const ps = preisspiegel.preisspiegel;
  const suppliers = preisspiegel.suppliers;

  if (ps.rows.length === 0) {
    return (
      <div data-testid="ps-empty-rows">
        <EmptyState
          title={t('ps.empty.rowsTitle')}
          hint={t('ps.empty.rowsHint')}
          actionLabel={t('home.next.pipelineCta')}
          onAction={() => navigate('/pipeline')}
        />
      </div>
    );
  }

  const coverage = preisspiegelCoverage(ps);
  const colCount = 4 + ps.supplier_ids.length;
  const GAP_CAP = 25;
  const gapsShown = ps.gaps.slice(0, GAP_CAP);
  const gapsHidden = ps.gaps.length - gapsShown.length;

  return (
    <div className="grid gap-4">
      <header className="grid gap-1">
        <h1 className="font-display text-xl font-semibold text-ink">{t('nav.preisspiegel')}</h1>
        <p
          className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[13px] text-ink-2"
          data-testid="ps-summary"
        >
          <span className="data-number text-ink">{formatCount(ps.rows.length)}</span>
          <span>
            {plural(ps.rows.length, t('review.summary.position'), t('home.stage.positions'))}
          </span>
          <span aria-hidden>×</span>
          <span className="data-number text-ink">{formatCount(ps.supplier_ids.length)}</span>
          <span>
            {plural(ps.supplier_ids.length, t('ps.summary.supplier'), t('ps.summary.suppliers'))}
          </span>
          <span aria-hidden className="text-ink-3">
            ,
          </span>
          <span>{t('ps.summary.coverage')}</span>
          <span className="data-number text-ink">{formatConfidence(coverage)}</span>
        </p>
      </header>

      {ps.gaps.length > 0 && (
        <Alert variant="warning">
          <AlertTriangle className="size-4" aria-hidden />
          <AlertTitle>
            <span className="data-number font-medium">{formatCount(ps.gaps.length)}</span>{' '}
            {plural(ps.gaps.length, t('ps.gaps.titleOne'), t('ps.gaps.titleMany'))}
          </AlertTitle>
          <AlertDescription>
            {t('ps.gaps.body')}
            <span className="mt-1.5 block font-mono text-[12px]">
              {gapsShown.join(' · ')}
              {gapsHidden > 0 && (
                <span className="text-ink-2">
                  {' '}
                  · {t('ps.gaps.more').replace('{n}', String(gapsHidden))}
                </span>
              )}
            </span>
          </AlertDescription>
        </Alert>
      )}

      <div ref={tableRef} className="grid scroll-mt-20 gap-0">
        <Card className="gap-0 overflow-hidden">
          <PagerBar paging={paging} label={t('home.stage.positions')} />
          <div
            ref={scrollRef}
            role="region"
            aria-label={t('ps.tableAria')}
            tabIndex={0}
            data-testid="ps-scroll-region"
            className="relative max-h-[70vh] overflow-auto focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          >
            <table className="w-full min-w-[40rem] border-separate border-spacing-0 text-sm">
              <caption className="sr-only">{t('ps.tableAria')}</caption>
              <thead>
                <tr>
                  <th
                    scope="col"
                    className="sticky left-0 top-0 z-30 w-28 min-w-28 border-b border-r border-rule bg-surface px-3 py-2 text-left text-xs font-medium text-ink-2"
                  >
                    {t('review.col.position')}
                  </th>
                  <th
                    scope="col"
                    className="sticky top-0 z-20 border-b border-rule bg-surface px-2 py-2 text-right text-xs font-medium text-ink-2"
                  >
                    {t('review.col.qty')}
                  </th>
                  <th
                    scope="col"
                    className="sticky top-0 z-20 border-b border-rule bg-surface px-2 py-2 text-left text-xs font-medium text-ink-2"
                  >
                    {t('review.col.unit')}
                  </th>
                  <th
                    scope="col"
                    data-testid="ps-col-atlas"
                    className="sticky top-0 z-20 min-w-20 border-b border-rule bg-surface px-2 py-2 text-left text-xs font-medium text-ink-2"
                  >
                    {t('ps.atlas.column')}
                  </th>
                  {ps.supplier_ids.map((sid) => (
                    <SupplierHeader key={sid} name={supplierName(suppliers, sid)} />
                  ))}
                </tr>
              </thead>
              <tbody>
                {pageRows.map((row) => (
                  <MatrixRow
                    key={row.position_number}
                    row={row}
                    suppliers={suppliers}
                    supplierIds={ps.supplier_ids}
                    colCount={colCount}
                    atlas={atlas.map.get(row.position_number)}
                    onSelect={selectBeleg}
                  />
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        <p className="flex items-center gap-1.5 px-1 pt-1 text-xs text-ink-3">
          <FileSearch className="size-3.5 shrink-0" aria-hidden />
          {t('review.belegHint')}
        </p>
      </div>

      <VaultFillsCard gapCount={ps.gaps.length} />
    </div>
  );
}

const EMPTY_ROWS: PreisspiegelRow[] = [];

/** Atlas lookups of one Preisspiegel window: match or null (no match). */
interface AtlasCache {
  psId: string | null;
  map: Map<string, AtlasMatch | null>;
}

/** The LV row carries no short text; if the contract ever ships a
 *  position_text field it becomes the lookup text, else the atlas endpoint
 *  matches the position number textually. */
function atlasLookupText(row: PreisspiegelRow): string {
  const maybe = (row as { position_text?: unknown }).position_text;
  return typeof maybe === 'string' && maybe.length > 0 ? maybe : row.position_number;
}

/** True when a unit price falls strictly outside the atlas corridor [low, high]. */
function isOutsideAtlasRange(price: number, range: AtlasRange): boolean {
  const low = parseMoney(range.low);
  const high = parseMoney(range.high);
  if (low == null || high == null) return false;
  return price < low || price > high;
}

/** Tooltip copy for the outside-range chip, e.g. "Korridor 40–120". */
function atlasRangeTitle(range: AtlasRange): string {
  const template = t('ps.atlas.rangeTitle');
  return template
    ? template.replace('{low}', range.low).replace('{high}', range.high)
    : `${range.low}–${range.high}`;
}

/** Parallel atlas lookups for the current paged window: one fetch per
 *  position on mount and whenever the window changes, cached in a Map keyed
 *  by position number across pages (no refetch within one Preisspiegel).
 *  404 and network errors collapse to null — the cell renders a muted
 *  em-dash, never an error. Results are applied per row as they arrive so
 *  the column fills progressively instead of blocking behind a spinner. */
function useAtlasLookups(psId: string | null, rows: PreisspiegelRow[]): AtlasCache {
  const [cache, setCache] = useState<AtlasCache>(() => ({ psId: null, map: new Map() }));

  useEffect(() => {
    if (psId == null || rows.length === 0) return;
    let cancelled = false;
    const cached = cache.psId === psId ? cache.map : new Map<string, AtlasMatch | null>();
    if (cache.psId !== psId) setCache({ psId, map: new Map() });
    for (const row of rows) {
      if (cached.has(row.position_number)) continue;
      const apply = (match: AtlasMatch | null) => {
        if (cancelled) return;
        setCache((prev) => {
          if (prev.psId !== psId) return prev;
          const map = new Map(prev.map);
          map.set(row.position_number, match);
          return { psId, map };
        });
      };
      fetchAtlasLookup(atlasLookupText(row), { unit: row.unit }).then(apply, () => apply(null));
    }
    return () => {
      cancelled = true;
    };
  }, [psId, rows]);

  return cache;
}

/** Supplier column header: medium ink, truncated with an Esc-dismissible tooltip. */
function SupplierHeader({ name }: { name: string }) {
  return (
    <th
      scope="col"
      className="sticky top-0 z-20 min-w-44 border-b border-rule bg-surface px-2 py-2 text-right align-bottom"
    >
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            tabIndex={0}
            className="focus-ring block truncate text-right text-xs font-medium text-ink"
          >
            {name}
          </span>
        </TooltipTrigger>
        <TooltipContent className="max-w-72">{name}</TooltipContent>
      </Tooltip>
    </th>
  );
}

function MatrixRow({
  row,
  suppliers,
  supplierIds,
  colCount,
  atlas,
  onSelect,
}: {
  row: PreisspiegelRow;
  suppliers: Supplier[];
  supplierIds: string[];
  colCount: number;
  atlas?: AtlasMatch | null;
  onSelect: (b: BelegSelection) => void;
}) {
  const selId = row.selected_supplier_id ?? null;

  return (
    <Fragment>
      <tr className="group hover:bg-accent">
        <td className="sticky left-0 z-10 border-b border-r border-rule bg-surface px-3 py-1.5 group-hover:bg-accent">
          <span className="data-number block text-[12px] whitespace-nowrap">
            {row.position_number}
          </span>
        </td>
        <td className="border-b border-rule px-2 py-1.5 text-right">
          <span className="data-number whitespace-nowrap">{formatQty(row.quantity)}</span>
        </td>
        <td className="border-b border-rule px-2 py-1.5 text-[12px] whitespace-nowrap text-ink-2">
          {row.unit}
        </td>
        <td
          data-testid={`ps-atlas-${row.position_number}`}
          className="border-b border-rule px-2 py-1.5"
        >
          <AtlasCell
            match={atlas}
            cheapest={parseMoney(cheapestGrounded(row)?.unit_price ?? null)}
          />
        </td>
        {supplierIds.map((sid) => {
          const cell = row.cells.find((c) => c.supplier_id === sid);
          return (
            <td key={sid} className="border-b border-rule px-1.5 py-1">
              {cell ? (
                <PriceCell
                  row={row}
                  cell={cell}
                  suppliers={suppliers}
                  atlas={atlas ?? null}
                  onSelect={onSelect}
                />
              ) : (
                <NoOfferCell />
              )}
            </td>
          );
        })}
      </tr>
      {selId && (
        <tr>
          <td
            colSpan={colCount}
            className="border-b border-rule bg-muted/30 px-3 py-1 text-[11px] text-ink-2"
          >
            <span className="font-medium text-ink">{t('ps.row.selectionLabel')}:</span>{' '}
            {supplierName(suppliers, selId)}
            {row.selection_rationale ? ` · ${row.selection_rationale}` : ''}
          </td>
        </tr>
      )}
    </Fragment>
  );
}

/** Atlas corridor cell: the shared range bar with the row's cheapest grounded
 *  unit price as the dot; a subtle spinner while the lookup is in flight, a
 *  muted em-dash when the atlas knows the position (or errors). */
function AtlasCell({
  match,
  cheapest,
}: {
  match: AtlasMatch | null | undefined;
  cheapest: number | null;
}) {
  if (match === undefined) {
    return (
      <div className="flex min-h-8 items-center justify-center">
        <Loader2 className="size-3 animate-spin text-ink-3" aria-hidden />
      </div>
    );
  }
  if (match == null) {
    return (
      <div className="flex min-h-8 items-center justify-center" title={t('ps.atlas.noRange')}>
        <span aria-hidden className="data-number text-ink-3">
          —
        </span>
        <span className="sr-only">{t('ps.atlas.noRange')}</span>
      </div>
    );
  }
  return (
    <AtlasRangeBar range={match.price_range} price={cheapest} className="mx-auto w-full max-w-24" />
  );
}

/** Null cell: em-dash (never "x"/"-", never like 0), sr-only text, tooltip. */
function NoOfferCell() {
  return (
    <span title={t('ps.cell.noOfferHint')} className="flex min-h-8 items-center justify-end">
      <span aria-hidden className="data-number text-ink-3">
        —
      </span>
      <span className="sr-only">{t('ps.cell.noOffer')}</span>
    </span>
  );
}

/** Quiet audit hint on a comparison cell: chip label + full remark in the
 *  tooltip (and for screen readers). Audit information, not an alarm. */
function RemarkChip({ remark }: { remark: string }) {
  return (
    <span
      data-testid="ps-remark"
      title={remark}
      className="rounded-sm bg-muted px-1 py-px text-[10px] leading-tight font-medium whitespace-nowrap text-ink-2"
    >
      <span aria-hidden>{t('ps.cell.remark')}</span>
      <span className="sr-only">{remark}</span>
    </span>
  );
}

/** Ungrounded price: present but excluded from selection, never selectable. */
function UngroundedPriceCell({
  price,
  range,
  remark,
}: {
  price: number;
  range: AtlasRange | null;
  remark?: string | null;
}) {
  const parsed = parseMoney(price);
  const outside = range != null && parsed != null && isOutsideAtlasRange(parsed, range);
  return (
    <div
      title={t('ps.cell.ungroundedHint')}
      className="grid min-h-8 content-center gap-0.5 px-1.5 py-1"
    >
      <span className="flex items-center justify-end gap-1.5">
        {outside && (
          <span
            data-testid="ps-atlas-outside"
            title={atlasRangeTitle(range)}
            className="rounded-sm bg-warn-bg px-1 py-px text-[10px] leading-tight font-medium whitespace-nowrap text-warn"
          >
            {t('ps.atlas.outside')}
          </span>
        )}
        {remark != null && remark !== '' && <RemarkChip remark={remark} />}
        <span className="data-number text-right text-[12px] text-ink-3">{formatEur(price)}</span>
      </span>
      <span className="flex justify-end">
        <Badge variant="warning" className="px-1.5 py-0 text-[10px]">
          {t('confidence.ungrounded')}
        </Badge>
      </span>
    </div>
  );
}

function PriceCell({
  row,
  cell,
  suppliers,
  atlas,
  onSelect,
}: {
  row: PreisspiegelRow;
  cell: PreisspiegelCell;
  suppliers: Supplier[];
  atlas: AtlasMatch | null;
  onSelect: (b: BelegSelection) => void;
}) {
  const { citation, unit_price } = cell;

  if (unit_price == null) return <NoOfferCell />;
  if (citation == null) {
    return (
      <UngroundedPriceCell
        price={unit_price}
        range={atlas?.price_range ?? null}
        remark={cell.remark}
      />
    );
  }

  const cheapest = cheapestGrounded(row);
  const isCheapest = cheapest != null && cheapest.quote_id === cell.quote_id;
  const selected = row.selected_supplier_id === cell.supplier_id;
  const supplier = supplierName(suppliers, cell.supplier_id);
  const parsedPrice = parseMoney(unit_price);
  const range = atlas?.price_range ?? null;
  const outside = range != null && parsedPrice != null && isOutsideAtlasRange(parsedPrice, range);
  const remark = cell.remark != null && cell.remark !== '' ? cell.remark : null;
  const label = [
    `${supplier}: ${formatEur(unit_price)}`,
    selected ? t('ps.row.selected') : null,
    cell.is_outlier ? t('ps.cell.outlier') : null,
    outside ? t('ps.atlas.outside') : null,
    remark,
    t('ps.cell.belegAction'),
  ]
    .filter((part): part is string => part != null)
    .join(', ');

  return (
    <button
      type="button"
      onClick={() =>
        onSelect({
          citation,
          meta: {
            position: row.position_number,
            supplier,
            supplierId: cell.supplier_id,
            price: unit_price,
            origin: 'supplier_quote',
            quoteId: cell.quote_id,
            confidence: cell.confidence,
          },
        })
      }
      aria-label={label}
      title={label}
      className={cn(
        'grid w-full gap-0.5 rounded-sm px-1.5 py-1 text-left transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring',
        selected ? 'bg-brand-bg ring-1 ring-brand' : 'hover:bg-surface',
      )}
    >
      <span className="flex items-center justify-end gap-1.5">
        {isCheapest && (
          <span className="rounded-sm bg-ok-bg px-1 py-px text-[10px] leading-tight font-medium whitespace-nowrap text-ok">
            {t('ps.cell.cheapest')}
          </span>
        )}
        {cell.is_outlier && (
          <span
            title={t('ps.cell.outlierHint')}
            className="rounded-sm bg-warn-bg px-1 py-px text-[10px] leading-tight font-medium whitespace-nowrap text-warn"
          >
            {t('ps.cell.outlier')}
          </span>
        )}
        {outside && (
          <span
            data-testid="ps-atlas-outside"
            title={atlasRangeTitle(range)}
            className="rounded-sm bg-warn-bg px-1 py-px text-[10px] leading-tight font-medium whitespace-nowrap text-warn"
          >
            {t('ps.atlas.outside')}
          </span>
        )}
        {remark != null && <RemarkChip remark={remark} />}
        {selected && <Check className="size-3.5 shrink-0 text-brand" aria-hidden />}
        <span className="data-number text-[12px] whitespace-nowrap">{formatEur(unit_price)}</span>
      </span>
      <span className="flex items-center justify-between gap-1">
        <span className="data-number text-[10px] text-ink-3">
          {formatConfidence(cell.confidence)}
        </span>
        <CitationDisplay citation={citation} compact />
      </span>
    </button>
  );
}

/** Loading skeleton: same region, same column profile, sticky first column,
 *  two-line supplier cells — heights stay stable when data arrives. */
function MatrixSkeleton() {
  return (
    <Card className="gap-0 overflow-hidden" data-testid="ps-skeleton">
      <div
        role="region"
        aria-label={t('ps.loadingAria')}
        aria-busy="true"
        className="relative max-h-[70vh] overflow-auto"
      >
        <table className="w-full min-w-[40rem] border-separate border-spacing-0 text-sm">
          <thead>
            <tr>
              <th
                scope="col"
                className="sticky left-0 top-0 z-30 w-28 min-w-28 border-b border-r border-rule bg-surface px-3 py-2 text-left"
              >
                <div className="h-3 w-16 animate-pulse rounded-sm bg-muted" />
              </th>
              <th
                scope="col"
                className="sticky top-0 z-20 border-b border-rule bg-surface px-2 py-2 text-right"
              >
                <div className="ml-auto h-3 w-10 animate-pulse rounded-sm bg-muted" />
              </th>
              <th
                scope="col"
                className="sticky top-0 z-20 border-b border-rule bg-surface px-2 py-2"
              >
                <div className="h-3 w-8 animate-pulse rounded-sm bg-muted" />
              </th>
              <th
                scope="col"
                data-testid="ps-col-atlas"
                className="sticky top-0 z-20 min-w-20 border-b border-rule bg-surface px-2 py-2"
              >
                <div className="h-3 w-12 animate-pulse rounded-sm bg-muted" />
              </th>
              {Array.from({ length: 2 }, (_, i) => (
                <th
                  key={i}
                  scope="col"
                  className="sticky top-0 z-20 min-w-44 border-b border-rule bg-surface px-2 py-2"
                >
                  <div className="ml-auto h-3 w-28 animate-pulse rounded-sm bg-muted" />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: 8 }, (_, r) => (
              <tr key={r}>
                <td className="border-b border-r border-rule bg-surface px-3 py-1.5">
                  <div className="h-3 w-24 animate-pulse rounded-sm bg-muted" />
                </td>
                <td className="border-b border-rule px-2 py-1.5 text-right">
                  <div className="ml-auto h-3 w-12 animate-pulse rounded-sm bg-muted" />
                </td>
                <td className="border-b border-rule px-2 py-1.5">
                  <div className="h-3 w-8 animate-pulse rounded-sm bg-muted" />
                </td>
                <td className="border-b border-rule px-2 py-1.5">
                  <div className="mx-auto h-2 w-16 animate-pulse rounded-full bg-muted" />
                </td>
                {Array.from({ length: 2 }, (_, c) => (
                  <td key={c} className="border-b border-rule px-2 py-1">
                    <div className="grid justify-items-end gap-1.5">
                      <div className="h-3 w-16 animate-pulse rounded-sm bg-muted" />
                      <div className="h-2 w-12 animate-pulse rounded-sm bg-muted" />
                    </div>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function VaultFillsCard({ gapCount }: { gapCount: number }) {
  const { status, stage, working, applyVaultFills, errorDetail, refresh } = usePipeline();
  const [reviewer, setReviewer] = useState('');
  const [result, setResult] = useState<VaultFillsResult | null>(null);
  const [failed, setFailed] = useState(false);

  const atReconciled = stage === 'reconciled';
  const fillable = status?.vault_fill_available ?? gapCount;
  const blockedReason = !atReconciled
    ? t('ps.vault.blockedStage')
    : fillable === 0
      ? t('ps.vault.blockedNone')
      : null;

  const run = async () => {
    if (blockedReason || working || reviewer.trim() === '') return;
    setFailed(false);
    const res = await applyVaultFills(reviewer.trim());
    if (res) {
      setResult(res);
      await refresh();
    } else {
      setFailed(true);
    }
  };

  return (
    <Card data-testid="vault-fills-card">
      <CardHeader className="gap-1">
        <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold tracking-wide">
          <Database className="size-4 text-ink-2" aria-hidden />
          {t('ps.vault.title')}
        </CardTitle>
        <CardDescription>{t('ps.vault.desc')}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3 pb-4">
        <p className="text-[13px]" data-testid="vault-fills-count">
          <span className="data-number font-medium">{fillable}</span>{' '}
          {plural(fillable, t('ps.vault.candidatesOne'), t('ps.vault.candidatesMany'))}
        </p>

        <div className="grid max-w-sm gap-1.5">
          <Label htmlFor="vault-fills-reviewer" className="text-xs text-ink-2">
            {t('ps.vault.reviewerLabel')}
          </Label>
          <Input
            id="vault-fills-reviewer"
            data-testid="vault-fills-reviewer"
            value={reviewer}
            onChange={(e) => setReviewer(e.target.value)}
            placeholder={t('ps.vault.reviewerPlaceholder')}
            disabled={working}
            spellCheck={false}
            aria-label={t('ps.vault.reviewerAria')}
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <Button
            size="sm"
            data-testid="vault-fills-button"
            onClick={() => void run()}
            disabled={Boolean(blockedReason) || working || reviewer.trim() === ''}
            aria-label={t('ps.vault.buttonAria')}
          >
            {working && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            {t('ps.vault.button')}
          </Button>
          {blockedReason && <span className="text-xs text-ink-3">{blockedReason}</span>}
          {!blockedReason && reviewer.trim() === '' && (
            <span className="text-xs text-ink-3">{t('ps.vault.needReviewer')}</span>
          )}
        </div>

        <div aria-live="polite">
          {result && result.filled.length > 0 && (
            <div
              data-testid="vault-fills-result"
              className="grid gap-1 rounded-md border border-ok/40 bg-ok-bg px-3 py-2.5 text-[13px] text-ok"
            >
              <span className="flex items-center gap-1.5 font-medium">
                <CircleCheck className="size-4" aria-hidden />
                {result.filled.length}{' '}
                {plural(
                  result.filled.length,
                  t('review.summary.position'),
                  t('home.stage.positions'),
                )}{' '}
                {t('ps.vault.filledSuffix')}
              </span>
              <span className="font-mono text-[12px] text-ink-2">{result.filled.join(' · ')}</span>
              <span className="text-[12px] text-ink-2">{t('ps.vault.nextStep')}</span>
            </div>
          )}
          {failed && (
            <div
              data-testid="vault-fills-result"
              className="grid gap-0.5 rounded-md border border-ko/40 bg-ko-bg px-3 py-2.5 text-[13px] text-ko"
            >
              <span className="flex items-center gap-1.5 font-medium">
                <CircleAlert className="size-4" aria-hidden />
                {t('ps.vault.errorTitle')}
              </span>
              {errorDetail && <span className="text-[12px] text-ink-2">{errorDetail}</span>}
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
