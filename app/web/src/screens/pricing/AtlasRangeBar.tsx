import { parseMoney, type AtlasRange } from '@/api';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';

interface AtlasRangeBarProps {
  /** The valorized low/mid/high reference spread (prices as wire strings). */
  range: AtlasRange;
  /** The suggested price rendered as the position dot (null -> corridor only). */
  price?: string | number | null;
  className?: string;
}

/**
 * Min–mid–max reference corridor for one atlas match — the same visual
 * grammar as the PositionCard market corridor: a thin track, the position
 * dot at the clamped normalized price, and a mono von/mittel/bis caption.
 * Neutral ink on rule (no color-on-its-own); amounts stay wire strings.
 */
export function AtlasRangeBar({ range, price, className }: AtlasRangeBarProps) {
  const low = parseMoney(range.low);
  const high = parseMoney(range.high);
  const value = parseMoney(price ?? null);
  const span = low != null && high != null ? Math.max(high - low, 1e-9) : null;
  const pos =
    value != null && low != null && span != null
      ? Math.min(1, Math.max(0, (value - low) / span))
      : null;

  return (
    <div
      className={cn('grid gap-0.5', className)}
      data-testid="atlas-range-bar"
      aria-label={t('pricing.atlas.rangeLabel')}
    >
      <div className="relative h-1 rounded-full bg-rule">
        {pos != null && (
          <span
            data-testid="atlas-range-bar-dot"
            className="absolute top-1/2 size-2 -translate-y-1/2 rounded-full bg-ink"
            style={{ left: `calc(${pos * 100}% - 4px)` }}
            aria-hidden
          />
        )}
      </div>
      <div className="flex items-center justify-between gap-2 font-mono text-[10px] text-ink-2">
        <span className="data-number">
          {t('pricing.atlas.von')} {range.low}
        </span>
        <span className="data-number">
          {t('pricing.atlas.mittel')} {range.mid}
        </span>
        <span className="data-number">
          {t('pricing.atlas.bis')} {range.high}
        </span>
      </div>
    </div>
  );
}
