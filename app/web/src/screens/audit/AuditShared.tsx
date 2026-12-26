import { TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { t, type DeKey } from '@/lib/i18n';
import { cn } from '@/lib/utils';

export { SkeletonRows as AuditSkeletonRows } from '@/components/shared/SkeletonRows';

const COLUMNS: ReadonlyArray<{ key: DeKey; align?: 'left' | 'right' }> = [
  { key: 'audit.col.ts' },
  { key: 'audit.col.task' },
  { key: 'audit.col.agent' },
  { key: 'audit.col.event' },
  { key: 'audit.col.summary' },
  { key: 'audit.col.decisions', align: 'right' },
  { key: 'audit.col.artifacts', align: 'right' },
  { key: 'audit.col.confidence', align: 'right' },
  { key: 'audit.col.citations', align: 'right' },
];

/** Shared header row of the dense audit table (also used by the skeleton). */
export function AuditTableHeader() {
  return (
    <TableHeader>
      <TableRow>
        {COLUMNS.map((col) => (
          <TableHead
            key={col.key}
            scope="col"
            className={cn(
              'sticky top-0 z-10 h-9 bg-surface',
              col.align === 'right' && 'text-right',
            )}
          >
            {t(col.key)}
          </TableHead>
        ))}
      </TableRow>
    </TableHeader>
  );
}

/** Count cell with the full list in a tooltip (Entscheidungen, Artefakte, Zitate). */
export function TooltipListCell({
  label,
  items,
  className,
}: {
  label: string;
  items: string[];
  className?: string;
}) {
  if (items.length === 0) {
    return <span className={cn('text-ink-3', className)}>—</span>;
  }
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={`${label}: ${items.join('; ')}`}
          className={cn(
            'data-number cursor-help text-[12px] text-ink underline decoration-dotted underline-offset-2 hover:text-ink-2',
            className,
          )}
        >
          {items.length}
        </button>
      </TooltipTrigger>
      <TooltipContent>
        <ul className="grid max-w-80 gap-1">
          {items.map((item, i) => (
            <li key={i} className="font-mono text-[11px] break-all">
              {item}
            </li>
          ))}
        </ul>
      </TooltipContent>
    </Tooltip>
  );
}

/** Truncated summary with the full text in a tooltip. */
export function SummaryCell({ summary }: { summary: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          title={summary}
          className="line-clamp-2 max-w-sm cursor-help text-[12px] leading-snug text-ink-2"
        >
          {summary}
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-md">
        <p className="max-w-md text-[11px] leading-relaxed">{summary}</p>
      </TooltipContent>
    </Tooltip>
  );
}

/**
 * Best-effort reviewer name from a review_passed summary. The backend writes
 * "human confirmation: 'M. Grubon' released the PricedLV for export" — the
 * name is extracted; otherwise the acting agent id is shown.
 */
export function reviewerName(summary: string, agentId: string): string {
  const m = summary.match(/human confirmation:\s*["']([^"']+)["']/i);
  return m?.[1]?.trim() || agentId;
}
