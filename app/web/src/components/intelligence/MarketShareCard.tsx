import { PieChart } from 'lucide-react';
import type { Competitor } from '@/api';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { formatEur } from '@/lib/format';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';

/**
 * MarketShareCard — "Marktanteile".
 *
 * Computes each company's share of the regional award volume from the SAME
 * /intelligence/competitors response the sibling CompetitorsPanel fetched
 * (via its ``onResult`` callback — no second request):
 *
 *   share = total_award_value / Σ total_award_value
 *
 * Renders a stacked 100% bar (the whole market) plus one row per company:
 * name, share bar, share %, award volume. ``competitors`` semantics:
 * - null   → loading OR the panel failed (its error banner is the primary
 *            signal — the card stays neutral, never claims "no data")
 * - []     → honest empty state (the query genuinely returned nothing)
 * - data   → ranked share rows
 *
 * Drill-down: when ``onSelect`` is provided, each company name becomes a
 * button (same affordance as the competitor table rows) so the parent can
 * open the ContractorDrawer for ANY ranked competitor.
 *
 * Swiss Ledger register: the stacked bar and per-row bars use a QUIET ink
 * ramp (one gray family, darkest = leader) — no brand accent, no rainbow
 * segments; identity comes from the ranked rows, not the palette.
 */

/** Ink-scale segment ramp for the stacked bar (cycles when there are more rows). */
const SEGMENT_COLORS = ['bg-primary', 'bg-ink-2', 'bg-ink-3', 'bg-rule-strong'];

interface ShareRow {
  /** Unique entity id — the React key (display names are NOT unique). */
  entityId: string;
  name: string;
  value: number;
  share: number; // 0..100
  /** The full competitor record, so a click can open the profile drawer. */
  competitor: Competitor;
}

function buildShares(competitors: Competitor[]): ShareRow[] {
  const rows: ShareRow[] = [];
  let total = 0;
  for (const c of competitors) {
    if (c.total_award_value == null || c.total_award_value <= 0) continue;
    total += c.total_award_value;
    rows.push({
      entityId: c.entity_id,
      name: c.name,
      value: c.total_award_value,
      share: 0,
      competitor: c,
    });
  }
  if (total <= 0) return [];
  return rows
    .map((r) => ({ ...r, share: (r.value / total) * 100 }))
    .sort((a, b) => b.value - a.value);
}

function formatShare(share: number): string {
  return `${share.toLocaleString('de-AT', { maximumFractionDigits: 1 })} %`;
}

export function MarketShareCard({
  competitors,
  title = t('marketShare.title'),
  onSelect,
}: {
  /** Competitor list from the sibling panel (null = loading/unavailable, [] = empty). */
  competitors: Competitor[] | null;
  /** Override the card title (screen copy stays German). */
  title?: string;
  /**
   * Called when a ranked company name is clicked — the parent opens the
   * ContractorDrawer for that entity. Optional: without it the name renders
   * as plain text (read-only contexts).
   */
  onSelect?: (competitor: Competitor) => void;
}) {
  const rows = competitors ? buildShares(competitors) : null;
  const loading = competitors === null;

  return (
    <Card className="border-rule bg-surface">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold text-ink">
          <PieChart className="size-4 text-ink-2" aria-hidden />
          {title}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">{t('marketShare.desc')}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3 px-4 pb-4">
        {loading && (
          <div className="grid gap-2" aria-label={t('marketShare.loadingAria')} aria-busy="true">
            <div className="h-3 animate-pulse rounded-sm bg-muted" />
            {Array.from({ length: 4 }, (_, i) => (
              <div key={i} className="grid grid-cols-[1fr_auto] items-center gap-3">
                <div className="h-2 animate-pulse rounded-sm bg-muted" />
                <div className="h-2 w-12 animate-pulse rounded-sm bg-muted" />
              </div>
            ))}
          </div>
        )}

        {!loading && rows && rows.length === 0 && (
          <div className="grid gap-1 rounded-md border border-dashed border-rule px-4 py-8 text-center">
            <p className="text-[13px] font-medium text-ink">{t('marketShare.emptyTitle')}</p>
            <p className="text-xs text-ink-2">{t('marketShare.emptyBody')}</p>
          </div>
        )}

        {rows && rows.length > 0 && (
          <>
            {/* Stacked 100% bar: the whole regional market */}
            <div
              className="flex h-3 w-full overflow-hidden rounded-sm bg-secondary"
              role="img"
              aria-label={t('marketShare.barAria')}
            >
              {rows.map((r, i) => (
                <div
                  key={r.entityId}
                  className={cn('h-full', SEGMENT_COLORS[i % SEGMENT_COLORS.length])}
                  style={{ width: `${r.share}%` }}
                  title={`${r.name} — ${formatShare(r.share)}`}
                />
              ))}
            </div>

            {/* One row per company: name, share bar, share %, volume */}
            <ul className="grid gap-0 divide-y divide-rule">
              {rows.map((r, i) => (
                <li
                  key={r.entityId}
                  className="grid grid-cols-[24px_minmax(0,1fr)_auto] items-center gap-2 py-1.5 transition-colors hover:bg-accent"
                >
                  <span className="data-number text-[11px] text-ink-3">{i + 1}.</span>
                  <div className="min-w-0">
                    {onSelect ? (
                      <button
                        type="button"
                        onClick={() => onSelect(r.competitor)}
                        className="block w-full truncate rounded-sm text-left text-[13px] font-medium text-ink underline-offset-2 transition-colors hover:underline focus-ring"
                        aria-label={t('market.profileAria').replace('{name}', r.name)}
                        title={r.name}
                      >
                        {r.name}
                      </button>
                    ) : (
                      <p className="truncate text-[13px] font-medium text-ink" title={r.name}>
                        {r.name}
                      </p>
                    )}
                    <div className="mt-1 h-1.5 overflow-hidden rounded-sm bg-secondary">
                      <div
                        className={cn(
                          'h-full rounded-sm',
                          SEGMENT_COLORS[i % SEGMENT_COLORS.length],
                        )}
                        style={{ width: `${Math.max(2, r.share)}%` }}
                      />
                    </div>
                  </div>
                  <div className="text-right">
                    <p className="data-number text-[12px] font-medium text-ink">
                      {formatShare(r.share)}
                    </p>
                    <p className="data-number text-[10px] text-ink-3">{formatEur(r.value)}</p>
                  </div>
                </li>
              ))}
            </ul>

            <p className="text-[11px] text-ink-3">{t('marketShare.note')}</p>
          </>
        )}
      </CardContent>
    </Card>
  );
}
