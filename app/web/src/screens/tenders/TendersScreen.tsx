import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Circle, CircleCheck, CircleX, FileUp, Search } from 'lucide-react';
import { fetchMyTenders, type MyTenderItem, type TenderUploadResult } from '@/api';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { PagerBar, usePaging, useScrollToTableTop } from '@/components/shared/PagedRows';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { formatStampDate, plural } from '@/lib/format';
import { t } from '@/lib/i18n';
import { stageLabel, STAGE_ACTIONS, type StageValue } from '@/lib/pipeline';
import { cn } from '@/lib/utils';
import { formatCount } from '@/screens/pipeline/format';
import { ErrorBanner } from '@/screens/review/ReviewShared';
import { usePipeline } from '@/state/PipelineContext';

const PAGE_SIZE = 20;

/**
 * A list row carries the upload-contract fields verbatim (GET /tenders/mine
 * mirrors TenderUploadResult), so opening a tender hydrates the pipeline
 * context with backend data only - no fabrication, no second round-trip.
 */
function toUploadResult(item: MyTenderItem): TenderUploadResult {
  return {
    pipeline_id: item.pipeline_id,
    stage: item.stage,
    tender_id: item.pipeline_id,
    source_document_id: item.source_document_id ?? '',
    title: item.title,
    auftraggeber: item.auftraggeber,
    position_count: item.position_count,
    trade_package_count: item.trade_package_count,
    price_status: item.price_status as TenderUploadResult['price_status'],
    onlv_version: item.onlv_version,
  };
}

/**
 * "Meine Angebote" - the overview of ALL uploaded tenders (Phase C1). One
 * hairline ledger: title, Auftraggeber, stage chip, position count and last
 * activity, with the stage-dependent "Öffnen" action HomeScreen's next-action
 * card uses (STAGE_ACTIONS). Client-side search over title/Auftraggeber,
 * windowed pagination, full loading/empty/error cycle.
 */
export function TendersScreen() {
  const navigate = useNavigate();
  const { openTender } = usePipeline();
  const [state, setState] = useState<'loading' | 'error' | 'ready'>('loading');
  const [items, setItems] = useState<MyTenderItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');

  const load = useCallback(async () => {
    setState('loading');
    setError(null);
    try {
      const body = await fetchMyTenders({ limit: 100 });
      setItems(body.items);
      setState('ready');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setState('error');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (item) =>
        item.title.toLowerCase().includes(q) || (item.auftraggeber ?? '').toLowerCase().includes(q),
    );
  }, [items, query]);

  const rowCount = state === 'ready' ? filtered.length : 0;
  const paging = usePaging(rowCount, PAGE_SIZE);
  const [tableRef, scrollToTop] = useScrollToTableTop();
  useEffect(() => {
    scrollToTop();
  }, [paging.page, scrollToTop]);

  const pageRows = filtered.slice(paging.from, paging.to);

  const open = (item: MyTenderItem) => {
    openTender(toUploadResult(item));
    navigate(STAGE_ACTIONS[item.stage].to);
  };

  return (
    <div className="grid gap-4" data-testid="tenders-screen">
      <header className="grid gap-1">
        <h1 className="font-display text-xl font-semibold text-ink">{t('tenders.title')}</h1>
        <p
          className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[13px] text-ink-2"
          data-testid="tenders-summary"
        >
          {state === 'ready' && (
            <>
              <span className="data-number text-ink">{formatCount(filtered.length)}</span>
              <span>
                {plural(filtered.length, t('tenders.summary.tender'), t('tenders.summary.tenders'))}
              </span>
            </>
          )}
          {state !== 'ready' && <span>{t('tenders.subtitle')}</span>}
        </p>
      </header>

      {state === 'error' ? (
        <ErrorBanner message={t('tenders.error.load')} detail={error} onRetry={() => void load()} />
      ) : state === 'loading' ? (
        <TendersSkeleton />
      ) : items.length === 0 ? (
        <TendersBlankslate />
      ) : (
        <>
          <div className="relative">
            <Search
              className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-ink-3"
              aria-hidden
            />
            <Input
              type="search"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                paging.reset();
              }}
              aria-label={t('tenders.searchAria')}
              placeholder={t('tenders.searchPlaceholder')}
              data-testid="tenders-search"
              className="max-w-sm pl-8"
            />
          </div>

          <div ref={tableRef} className="grid scroll-mt-20 gap-0">
            <Card className="gap-0 overflow-hidden">
              <PagerBar paging={paging} label={t('tenders.summary.tenders')} />
              {filtered.length === 0 ? (
                <p
                  className="px-4 py-10 text-center text-sm text-ink-2"
                  data-testid="tenders-filtered-empty"
                >
                  {t('tenders.filtered.empty')}
                </p>
              ) : (
                <Table aria-label={t('tenders.tableAria')}>
                  <caption className="sr-only">{t('tenders.tableAria')}</caption>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead scope="col" className="h-9">
                        {t('tenders.col.title')}
                      </TableHead>
                      <TableHead scope="col" className="h-9 w-56">
                        {t('tenders.col.auftraggeber')}
                      </TableHead>
                      <TableHead scope="col" className="h-9 w-48">
                        {t('tenders.col.stage')}
                      </TableHead>
                      <TableHead scope="col" className="h-9 w-24 text-right">
                        {t('home.stage.positions')}
                      </TableHead>
                      <TableHead scope="col" className="h-9 w-40">
                        {t('tenders.col.activity')}
                      </TableHead>
                      <TableHead scope="col" className="h-9 w-24">
                        {t('tenders.col.actions')}
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {pageRows.map((item) => (
                      <TenderRow key={item.tender_id} item={item} onOpen={open} />
                    ))}
                  </TableBody>
                </Table>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}

/**
 * Stage chip: tint + icon + German label (status never color alone). Green
 * only where the tender is released/exported, KO red only where halted.
 */
function StageChip({ stage }: { stage: StageValue }) {
  const done = stage === 'exported' || stage === 'human_confirmed';
  const halted = stage === 'halted';
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-xs font-medium whitespace-nowrap',
        done && 'bg-ok-bg text-ok',
        halted && 'bg-ko-bg text-ko',
        !done && !halted && 'bg-accent text-ink-2',
      )}
    >
      {done && <CircleCheck className="size-3.5 shrink-0" aria-hidden />}
      {halted && <CircleX className="size-3.5 shrink-0" aria-hidden />}
      {!done && !halted && <Circle className="size-3.5 shrink-0" aria-hidden />}
      {stageLabel(stage)}
    </span>
  );
}

function TenderRow({ item, onOpen }: { item: MyTenderItem; onOpen: (item: MyTenderItem) => void }) {
  return (
    <TableRow className="group">
      <TableCell className="px-2 py-1.5">
        <Tooltip>
          <TooltipTrigger asChild>
            <span tabIndex={0} className="focus-ring block min-w-0 truncate font-medium text-ink">
              {item.title}
            </span>
          </TooltipTrigger>
          <TooltipContent className="max-w-80">{item.title}</TooltipContent>
        </Tooltip>
      </TableCell>
      <TableCell className="px-2 py-1.5 text-[12px] text-ink-2">
        <Tooltip>
          <TooltipTrigger asChild>
            <span tabIndex={0} className="focus-ring block min-w-0 truncate">
              {item.auftraggeber ?? t('common.none')}
            </span>
          </TooltipTrigger>
          {item.auftraggeber !== null && (
            <TooltipContent className="max-w-80">{item.auftraggeber}</TooltipContent>
          )}
        </Tooltip>
      </TableCell>
      <TableCell className="px-2 py-1.5">
        <StageChip stage={item.stage} />
      </TableCell>
      <TableCell className="px-2 py-1.5 text-right">
        <span className="data-number">{formatCount(item.position_count)}</span>
      </TableCell>
      <TableCell className="px-2 py-1.5 text-[12px] whitespace-nowrap text-ink-2">
        <span className="data-number">{formatStampDate(item.last_activity_at)}</span>
      </TableCell>
      <TableCell className="px-2 py-1.5">
        <Button
          variant="outline"
          size="sm"
          className="h-7 px-2.5 text-[12px]"
          onClick={() => onOpen(item)}
          aria-label={`${t('tenders.open')}: ${item.title}`}
          data-testid="tenders-open"
        >
          {t('tenders.open')}
        </Button>
      </TableCell>
    </TableRow>
  );
}

/**
 * Blankslate for an org without uploads: graphic, primary text, secondary
 * text, ONE action (LV hochladen → /upload).
 */
function TendersBlankslate() {
  const navigate = useNavigate();
  return (
    <Card data-testid="tenders-empty" className="border-rule bg-surface shadow-card">
      <div className="grid justify-items-center gap-3 px-6 py-12 text-center">
        <FileUp className="size-6 text-ink-3" aria-hidden />
        <div className="grid gap-1">
          <h2 className="font-display text-lg font-semibold text-ink">
            {t('tenders.empty.title')}
          </h2>
          <p className="max-w-md text-sm text-ink-2">{t('tenders.empty.hint')}</p>
        </div>
        <div className="mt-1">
          <Button onClick={() => navigate('/upload')}>{t('nav.upload')}</Button>
        </div>
      </div>
    </Card>
  );
}

/** Skeleton rows matching the ledger shape: same columns, same alignment. */
function TendersSkeleton() {
  const cols: { w: string; right?: boolean }[] = [
    { w: 'w-full max-w-72' },
    { w: 'w-40' },
    { w: 'w-36' },
    { w: 'w-12', right: true },
    { w: 'w-28' },
    { w: 'w-20' },
  ];
  return (
    <Card data-testid="tenders-skeleton" className="gap-0 overflow-hidden">
      <div role="region" aria-label={t('tenders.loadingAria')} aria-busy="true">
        <Table aria-hidden>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              {[
                t('tenders.col.title'),
                t('tenders.col.auftraggeber'),
                t('tenders.col.stage'),
                t('home.stage.positions'),
                t('tenders.col.activity'),
                t('tenders.col.actions'),
              ].map((label, i) => (
                <TableHead key={i} scope="col" className={cn('h-9', cols[i].right && 'text-right')}>
                  {label}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {Array.from({ length: 6 }, (_, r) => (
              <TableRow key={r}>
                {cols.map((col, c) => (
                  <TableCell key={c} className={cn('px-2 py-2', col.right && 'text-right')}>
                    <div className={cn('h-3 animate-pulse rounded-sm bg-muted', col.w)} />
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </Card>
  );
}
