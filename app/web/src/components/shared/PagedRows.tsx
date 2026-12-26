/**
 * PagedRows — windowed pagination for dense tables (Preisspiegel / Positionen
 * at 800+ positions). Keeps the DOM small, the sticky headers stable and the
 * demo scroll-free: 100 rows per page, deterministic, keyboard-operable.
 */

import { useCallback, useMemo, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

export interface Paging {
  page: number;
  from: number;
  to: number;
  total: number;
  lastPage: number;
  pageSize: number;
  next: () => void;
  prev: () => void;
  jump: (page: number) => void;
  reset: () => void;
}

export function usePaging(total: number, pageSize = 100): Paging {
  const [page, setPage] = useState(0);
  const lastPage = Math.max(0, Math.ceil(total / pageSize) - 1);
  const safe = Math.min(page, lastPage);
  return useMemo<Paging>(
    () => ({
      page: safe,
      from: safe * pageSize,
      to: Math.min(safe * pageSize + pageSize, total),
      total,
      lastPage,
      pageSize,
      next: () => setPage((p) => Math.min(p + 1, lastPage)),
      prev: () => setPage((p) => Math.max(p - 1, 0)),
      jump: (p: number) => setPage(Math.max(0, Math.min(p, lastPage))),
      reset: () => setPage(0),
    }),
    [page, total, pageSize, lastPage, safe],
  );
}

/**
 * Table-pager bar: "Positionen 101–200 von 830" + first/prev/next/last.
 * Rendered above the table; the label names the row type (German).
 */
export function PagerBar({
  paging,
  label,
  className,
}: {
  paging: Paging;
  label: string;
  className?: string;
}) {
  const { page, from, to, total, lastPage, next, prev, jump } = paging;
  if (total <= paging.pageSize) return null;

  const range = (
    <span className="whitespace-nowrap text-[12px] text-ink-2" data-testid="pager-range">
      <span className="data-number font-medium text-ink">
        {from + 1}–{to}
      </span>{' '}
      von <span className="data-number">{total}</span> {label}
    </span>
  );

  return (
    <div
      className={cn(
        'flex flex-wrap items-center justify-between gap-2 border-b border-rule bg-surface px-3 py-2',
        className,
      )}
      aria-label={`Seitennavigation — ${label}`}
    >
      {range}
      <div className="flex items-center gap-1">
        <Button
          variant="ghost"
          size="sm"
          className="h-7 gap-1 px-2 text-[12px]"
          onClick={() => jump(0)}
          disabled={page === 0}
          aria-label="Erste Seite"
          data-testid="pager-first"
        >
          <ChevronsLeft className="size-3.5" aria-hidden />
          <span className="hidden sm:inline">Erste</span>
        </Button>
        <Button
          variant="ghost"
          size="sm"
          className="h-7 gap-1 px-2 text-[12px]"
          onClick={prev}
          disabled={page === 0}
          aria-label="Vorherige Seite"
          data-testid="pager-prev"
        >
          <ChevronLeft className="size-3.5" aria-hidden />
          <span className="hidden sm:inline">Zurück</span>
        </Button>
        <span
          className="data-number whitespace-nowrap px-1.5 text-[12px] text-ink-2"
          data-testid="pager-position"
        >
          Seite {page + 1} / {lastPage + 1}
        </span>
        <Button
          variant="ghost"
          size="sm"
          className="h-7 gap-1 px-2 text-[12px]"
          onClick={next}
          disabled={page >= lastPage}
          aria-label="Nächste Seite"
          data-testid="pager-next"
        >
          <span className="hidden sm:inline">Weiter</span>
          <ChevronRight className="size-3.5" aria-hidden />
        </Button>
        <Button
          variant="ghost"
          size="sm"
          className="h-7 gap-1 px-2 text-[12px]"
          onClick={() => jump(lastPage)}
          disabled={page >= lastPage}
          aria-label="Letzte Seite"
          data-testid="pager-last"
        >
          <span className="hidden sm:inline">Letzte</span>
          <ChevronsRight className="size-3.5" aria-hidden />
        </Button>
      </div>
    </div>
  );
}

/** Scroll the table container back to its top after a page change. */
export function useScrollToTableTop(): [React.RefObject<HTMLDivElement | null>, () => void] {
  const ref = useRef<HTMLDivElement | null>(null);
  const scrollTop = useCallback(() => {
    ref.current?.scrollIntoView({ block: 'start', behavior: 'auto' });
  }, []);
  return [ref, scrollTop];
}
