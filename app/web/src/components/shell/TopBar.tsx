import { CircleX } from 'lucide-react';
import { t } from '@/lib/i18n';
import { stageLabel, type StageValue } from '@/lib/pipeline';
import { MarketChip } from '@/components/shell/MarketChip';
import { MobileNav } from '@/components/shell/MobileNav';
import { cn } from '@/lib/utils';

interface TopBarProps {
  title: string | null;
  auftraggeber: string | null;
  sourceDocument: string | null;
  positionCount: number | null;
  stage: StageValue | string | null;
  halted: boolean;
}

/**
 * TopBar — the slim light identity bar: surface ground, hairline rule, the
 * tender as a document title with its metadata in ink-3. On <lg it also
 * carries the MobileNav hamburger plus the Certus wordmark while the sidebar
 * is hidden. A halted pipeline surfaces as a ko tint chip.
 */
export function TopBar({
  title,
  auftraggeber,
  sourceDocument,
  positionCount,
  stage,
  halted,
}: TopBarProps) {
  return (
    <header className="sticky top-0 z-20 flex h-12 shrink-0 items-center gap-3 border-b border-rule bg-surface px-4 lg:px-6">
      <MobileNav />
      <div className="flex shrink-0 items-center gap-1.5 lg:hidden">
        <span aria-hidden className="size-2 rounded-[2px] bg-brand" />
        <span className="font-display text-[13px] font-semibold tracking-[0.14em] text-ink uppercase">
          {t('app.name')}
        </span>
      </div>
      {title ? (
        <div className="flex min-w-0 flex-1 items-baseline gap-2">
          <p className="min-w-0 truncate text-[13px] font-medium text-ink" title={title}>
            {title}
          </p>
          {auftraggeber && (
            <span className="hidden min-w-0 truncate text-xs text-ink-3 sm:inline">
              {auftraggeber}
            </span>
          )}
          {sourceDocument && (
            <span
              className="hidden truncate font-mono text-[11px] text-ink-3 md:inline"
              title={sourceDocument}
            >
              {sourceDocument}
            </span>
          )}
          {positionCount != null && (
            <span className="tnum shrink-0 font-mono text-xs whitespace-nowrap text-ink-3">
              {positionCount} Pos.
            </span>
          )}
        </div>
      ) : (
        <p className="min-w-0 flex-1 truncate text-xs text-ink-3">{t('app.noTender')}</p>
      )}
      {stage && (
        <span
          className={cn(
            'flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-xs',
            halted ? 'bg-ko-bg text-ko' : 'bg-muted text-ink-2',
          )}
          title={stageLabel(stage as StageValue)}
        >
          {halted && <CircleX className="size-3 shrink-0" aria-hidden />}
          {stageLabel(stage as StageValue)}
        </span>
      )}
      <MarketChip />
    </header>
  );
}
