import { useState } from 'react';
import {
  Check,
  ChevronDown,
  CircleCheck,
  CircleX,
  FilePlus2,
  FileSearch,
  Loader2,
  Pencil,
  StickyNote,
  TriangleAlert,
  X,
} from 'lucide-react';
import {
  parseMoney,
  type AtlasMatch,
  type BottomUpValidation,
  type PositionSuggestion,
  type PricingCostRange,
  type Provenance,
  type StlbSuggestion,
  type SuggestionAction,
} from '@/api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { formatConfidence, formatEur, formatQty, parseAustrianPrice } from '@/lib/format';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { lineTotal } from '@/types/contracts';
import { PRICING_GREEN_CONFIDENCE, pricingLight } from './pricingLight';
import { AtlasRangeBar } from './AtlasRangeBar';

/** German mode labels — the engine's pricing paths, client-facing. */
const MODE_LABEL: Record<string, string> = {
  fast_path: t('pricing.mode.fast_path'),
  cot: t('pricing.mode.cot'),
  offline_stub: t('pricing.mode.offline_stub'),
  flagged: t('pricing.mode.flagged'),
};

/** German explanations for the known veto/flag codes (dismissible tooltips). */
const FLAG_EXPLAIN: Record<string, string> = {
  'k<3': t('pricing.flag.kUnder3'),
  'unit-mismatch': t('pricing.flag.unitMismatch'),
  'class-mismatch': t('pricing.flag.classMismatch'),
  veraltet: t('pricing.flag.veraltet'),
  'classify-low-confidence': t('pricing.flag.classifyLowConfidence'),
  'llm-out-of-bounds': t('pricing.flag.llmOutOfBounds'),
};

function flagTitle(flag: string): string | undefined {
  const key = Object.keys(FLAG_EXPLAIN).find((k) => flag.startsWith(k));
  return key ? FLAG_EXPLAIN[key] : undefined;
}

/** Units the €/t cost corridors apply to (KB §5.1 is per-tonne). */
const TONNE_UNITS = new Set(['t', 'to', 'tonne', 'tonnen']);

export interface FeedbackNote {
  tone: 'ok' | 'error';
  message: string;
  detail: string | null;
}

interface PositionCardProps {
  suggestion: PositionSuggestion;
  index: number;
  /** Curated gate-fee corridors (KB §5.1) for the market-range visual. */
  costRanges?: PricingCostRange[];
  /** True while a confirm/correct/rfq request for this card is in flight. */
  busy: boolean;
  feedback: FeedbackNote | null;
  /** Accept the suggested price (the optional note travels with the call). */
  onConfirm: (note?: string) => void;
  /** Submit a corrected price (the optional note travels with the call). */
  onCorrect: (correctedPrice: string, note?: string) => void;
  /** Prepare a DRAFT Preisanfrage for a supplier_rfq suggestion (no send). */
  onRfq: () => void;
  /** Best atlas reference match for this position (null = none / not fetched). */
  atlas?: AtlasMatch | null;
  /** Strict canonical text suggestion (null = none below threshold). */
  stlb?: StlbSuggestion | null;
  /** Soft bottom-up reconstruction check for the suggested price. */
  bottomUp?: BottomUpValidation | null;
  /** True while the Wave-3 reference lookups for this card are in flight. */
  refLoading?: boolean;
  /** LV quantity of the position; null = unknown (no Menge/Gesamt line). */
  quantity?: number | null;
  /** LV unit of the position ('' = not shown next to Menge). */
  unit?: string | null;
  /** Write-back note; parent-owned so a success can reset it. */
  note?: string;
  onNoteChange?: (value: string) => void;
}

/** P2 locator line, e.g. "lv-2025.xlsx, S. 3, Zeile 12". */
function provenanceLocator(p: Provenance | null | undefined): string {
  if (!p) return '—';
  const parts = [p.doc];
  if (p.page != null) parts.push(`S. ${p.page}`);
  if (p.line != null) parts.push(`Zeile ${p.line}`);
  return parts.join(', ');
}

/** The €/t corridor for the suggestion's class, when the unit is t-based. */
function marketRange(
  suggestion: PositionSuggestion,
  costRanges?: PricingCostRange[],
): PricingCostRange | null {
  if (!costRanges?.length || !suggestion.class) return null;
  const unit = (suggestion.citation?.unit ?? '').trim().toLowerCase();
  if (!TONNE_UNITS.has(unit)) return null;
  return costRanges.find((r) => r.classes.includes(suggestion.class!)) ?? null;
}

function actionLabel(a: SuggestionAction): string {
  if (a === 'prefill_confirm') return t('pricing.filter.prefill_confirm');
  if (a === 'supplier_rfq') return t('pricing.filter.supplier_rfq');
  return t('pricing.filter.manual');
}

/**
 * One suggestion card: class chip (or "unklar"), suggested price (or "—"
 * when flagged), vetoes/flags, the market corridor, citation source and the
 * [Bestätigen] / [Korrigieren] actions against the cited vault record.
 */
export function PositionCard({
  suggestion: s,
  index,
  costRanges,
  busy,
  feedback,
  onConfirm,
  onCorrect,
  onRfq,
  atlas = null,
  stlb = null,
  bottomUp = null,
  refLoading = false,
  quantity = null,
  unit = '',
  note = '',
  onNoteChange,
}: PositionCardProps) {
  const [editing, setEditing] = useState(false);
  const [corrected, setCorrected] = useState('');
  const [correctError, setCorrectError] = useState(false);
  const [componentsOpen, setComponentsOpen] = useState(false);
  const [noteOpen, setNoteOpen] = useState(false);

  const price = s.price != null ? parseMoney(s.price) : null;
  const canConfirm = s.citation != null && price != null;
  const canCorrect = s.citation != null;
  const range = marketRange(s, costRanges);
  const modeLabel = MODE_LABEL[s.mode] ?? s.mode;
  const light = pricingLight(s);
  const qtyTotal = quantity != null && price != null ? lineTotal(quantity, price) : null;
  const lightTitle = t(
    light === 'green'
      ? 'pricing.light.greenTitle'
      : light === 'yellow'
        ? 'pricing.light.yellowTitle'
        : 'pricing.light.redTitle',
  ).replace('{pct}', formatConfidence(s.confidence));

  const submitCorrect = () => {
    const parsed = parseAustrianPrice(corrected);
    if (parsed == null) {
      setCorrectError(true);
      return;
    }
    onCorrect(String(parsed), note);
    setEditing(false);
    setCorrected('');
    setCorrectError(false);
  };

  const rangePos =
    range && price != null
      ? Math.min(
          1,
          Math.max(
            0,
            (Number(price) - range.eur_per_tonne_min) /
              Math.max(range.eur_per_tonne_max - range.eur_per_tonne_min, 1e-9),
          ),
        )
      : null;

  // Suggested price outside the valorized atlas corridor [low, high]?
  const atlasLow = atlas ? parseMoney(atlas.price_range.low) : null;
  const atlasHigh = atlas ? parseMoney(atlas.price_range.high) : null;
  const atlasOutside =
    atlas && price != null && atlasLow != null && atlasHigh != null
      ? price < atlasLow || price > atlasHigh
      : false;

  return (
    <Card className="border-rule bg-surface">
      <CardContent className="grid gap-2.5 px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="data-number text-[11px] text-ink-3">#{index + 1}</span>
          {s.class ? (
            <Badge variant="outline" className="px-1.5 py-0 font-mono text-[10px]">
              {s.class}
            </Badge>
          ) : (
            <Badge variant="warning" className="gap-1 text-[10px]">
              <TriangleAlert className="size-3" aria-hidden />
              {t('pricing.class.unknown')}
            </Badge>
          )}
          {s.class_conf != null && (
            <span className="text-[11px] text-ink-2">
              {t('pricing.class.confidence').replace('{pct}', formatConfidence(s.class_conf))}
            </span>
          )}
          {stlb && (
            <Badge
              variant="outline"
              className="px-1.5 py-0 font-mono text-[10px]"
              title={t('pricing.atlas.stlb')}
              aria-label={t('pricing.atlas.stlb')}
              data-testid={`stlb-badge-${index}`}
            >
              {stlb.stlb_code}
            </Badge>
          )}
          <span className="ml-auto flex items-center gap-1.5">
            {s.action === 'prefill_confirm' ? (
              <Badge variant="warning" className="gap-1 text-[10px]">
                <TriangleAlert className="size-3" aria-hidden />
                {actionLabel(s.action)}
              </Badge>
            ) : s.action === 'supplier_rfq' ? (
              <Badge
                variant="outline"
                className="border-transparent bg-info-bg text-info text-[10px]"
              >
                {actionLabel(s.action)}
              </Badge>
            ) : (
              <Badge variant="outline" className="text-[10px]">
                {actionLabel(s.action)}
              </Badge>
            )}
            {s.action === 'supplier_rfq' && (
              <Button
                size="sm"
                variant="outline"
                data-testid={`position-rfq-${index}`}
                onClick={onRfq}
                disabled={busy}
                title={t('pricing.rfq.buttonHint')}
              >
                {busy ? (
                  <Loader2 className="size-3.5 animate-spin" aria-hidden />
                ) : (
                  <FilePlus2 className="size-3.5" aria-hidden />
                )}
                {t('pricing.rfq.button')}
              </Button>
            )}
          </span>
        </div>

        <p className="min-w-0 text-[13px] font-medium leading-snug text-ink">{s.position_text}</p>

        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          {price != null ? (
            <span className="data-number text-lg font-medium text-ink">{formatEur(price)}</span>
          ) : (
            <span className="data-number text-lg font-medium text-ink-3">—</span>
          )}
          {s.citation?.unit && <span className="text-[12px] text-ink-2">{s.citation.unit}</span>}
          <span className="inline-flex items-center gap-2">
            <span
              className={cn(
                'inline-flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-0.5 text-xs font-medium',
                light === 'green' && 'bg-ok-bg text-ok',
                light === 'yellow' && 'bg-warn-bg text-warn',
                light === 'red' && 'bg-ko-bg text-ko',
              )}
              title={lightTitle}
              aria-label={lightTitle}
              data-testid={`pricing-light-${index}`}
            >
              {light === 'green' ? (
                <CircleCheck className="size-3.5 shrink-0" aria-hidden />
              ) : light === 'yellow' ? (
                <TriangleAlert className="size-3.5 shrink-0" aria-hidden />
              ) : (
                <CircleX className="size-3.5 shrink-0" aria-hidden />
              )}
              {light === 'green'
                ? t('pricing.light.green')
                : light === 'yellow'
                  ? t('pricing.light.yellow')
                  : t('pricing.light.red')}
            </span>
            <span
              className={cn(
                'data-number shrink-0',
                light === 'green'
                  ? 'text-ink-2'
                  : light === 'red'
                    ? 'font-medium text-ko'
                    : 'font-medium text-warn',
              )}
              title={t('pricing.confidenceNote')
                .replace('{pct}', formatConfidence(s.confidence))
                .replace('{threshold}', formatConfidence(PRICING_GREEN_CONFIDENCE))}
            >
              {formatConfidence(s.confidence)}
            </span>
          </span>
          <Badge
            variant="outline"
            className="px-1.5 py-0 font-mono text-[10px]"
            title={s.mode}
            data-testid="pricing-mode-badge"
          >
            {modeLabel}
          </Badge>
        </div>

        {quantity != null && (
          <p
            className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[11px] text-ink-2"
            data-testid={`position-qty-${index}`}
          >
            <span className="font-medium">{t('review.col.qty')}</span>
            <span className="data-number">{formatQty(quantity)}</span>
            {unit ? <span>{unit}</span> : null}
            {qtyTotal != null && (
              <span className="ml-auto flex items-baseline gap-1.5">
                <span className="font-medium">{t('pricing.total')}</span>
                <span className="data-number font-medium text-ink">{formatEur(qtyTotal)}</span>
              </span>
            )}
          </p>
        )}

        {s.citation?.provenance && (
          <div
            className="inline-flex w-fit max-w-full flex-wrap items-center gap-x-1.5 gap-y-0.5 rounded-md border border-rule bg-muted/30 px-2 py-1.5"
            data-testid={`pricing-source-line-${index}`}
          >
            <FileSearch className="size-3.5 shrink-0" aria-hidden />
            <span className="text-[11px] text-ink-2">
              {t('pricing.source.label')}{' '}
              <span className="font-medium text-ink">
                {provenanceLocator(s.citation.provenance)}
              </span>
              <span className="text-ink-3"> · {s.citation.provenance.source}</span>
            </span>
          </div>
        )}

        <div className="grid gap-1">
          <div className="h-1.5 overflow-hidden rounded-full bg-rule">
            <div
              className={cn(
                'h-full rounded-full',
                light === 'green' ? 'bg-ok' : light === 'red' ? 'bg-ko' : 'bg-warn',
              )}
              style={{ width: `${Math.round(Math.min(1, Math.max(0, s.confidence)) * 100)}%` }}
              aria-hidden
            />
          </div>
          {range && (
            <div
              className="grid gap-0.5"
              title={t('pricing.market.title')
                .replace('{min}', String(range.eur_per_tonne_min))
                .replace('{max}', String(range.eur_per_tonne_max))
                .replace('{confidence}', range.confidence)}
            >
              <span className="text-[11px] text-ink-2">
                {t('pricing.market.label')}{' '}
                <span className="font-mono">
                  {range.eur_per_tonne_min}–{range.eur_per_tonne_max} €/t
                </span>{' '}
                <span className="text-ink-3">({range.confidence})</span>
              </span>
              <div className="relative h-1 rounded-full bg-rule">
                {rangePos != null && (
                  <span
                    className="absolute top-1/2 size-2 -translate-y-1/2 rounded-full bg-ink"
                    style={{ left: `calc(${rangePos * 100}% - 4px)` }}
                    aria-hidden
                  />
                )}
              </div>
            </div>
          )}
        </div>

        {(s.vetoes.length > 0 || s.flags.length > 0) && (
          <div className="flex flex-wrap gap-1.5">
            {s.vetoes.map((v) => (
              <Tooltip key={v}>
                <TooltipTrigger asChild>
                  <span
                    tabIndex={0}
                    aria-label={`${v}: ${flagTitle(v) ?? v}`}
                    className="focus-ring inline-flex cursor-help rounded-sm"
                  >
                    <Badge variant="destructive" className="font-mono text-[10px]">
                      {v}
                    </Badge>
                  </span>
                </TooltipTrigger>
                <TooltipContent className="max-w-80">{flagTitle(v) ?? v}</TooltipContent>
              </Tooltip>
            ))}
            {s.flags.map((f) => (
              <Tooltip key={f}>
                <TooltipTrigger asChild>
                  <span
                    tabIndex={0}
                    aria-label={`${f}: ${flagTitle(f) ?? f}`}
                    className="focus-ring inline-flex cursor-help rounded-sm"
                  >
                    <Badge variant="warning" className="font-mono text-[10px]">
                      {f}
                    </Badge>
                  </span>
                </TooltipTrigger>
                <TooltipContent className="max-w-80">{flagTitle(f) ?? f}</TooltipContent>
              </Tooltip>
            ))}
          </div>
        )}

        {(refLoading || atlas || bottomUp) && (
          <div className="grid gap-1.5" data-testid={`atlas-ref-block-${index}`}>
            {refLoading ? (
              <div className="grid gap-1" aria-busy="true" data-testid={`ref-skeleton-${index}`}>
                <div className="h-3 w-52 animate-pulse rounded-sm bg-muted" />
                <div className="h-1 w-full animate-pulse rounded-sm bg-muted" />
              </div>
            ) : (
              <>
                {atlas && (
                  <div className="grid gap-1" data-testid={`atlas-block-${index}`}>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[11px] font-medium text-ink-2">
                        {t('pricing.atlas.title')}
                      </span>
                      {atlasOutside && (
                        <span
                          data-testid={`atlas-outside-chip-${index}`}
                          className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-warn-bg px-1.5 py-0 text-[10px] font-medium text-warn"
                        >
                          <TriangleAlert className="size-3 shrink-0" aria-hidden />
                          {t('pricing.atlas.outside')}
                        </span>
                      )}
                    </div>
                    <AtlasRangeBar range={atlas.price_range} price={s.price} />
                    <span
                      className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-ink-2"
                      data-testid={`atlas-source-caption-${index}`}
                    >
                      <span className="font-mono">{atlas.source}</span>
                      <span className="text-ink-3">· {atlas.confidence}</span>
                      <span className="font-mono text-ink-3">{atlas.atlas_code}</span>
                    </span>
                    {atlas.components && (
                      <div className="grid gap-0.5">
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-6 w-fit px-1.5 text-[11px]"
                          onClick={() => setComponentsOpen((v) => !v)}
                          aria-expanded={componentsOpen}
                          data-testid={`atlas-components-toggle-${index}`}
                        >
                          <ChevronDown
                            className={cn(
                              'size-3.5 transition-transform',
                              !componentsOpen && '-rotate-90',
                            )}
                            aria-hidden
                          />
                          {t('pricing.atlas.components')}
                        </Button>
                        {componentsOpen && (
                          <div className="grid gap-0.5" data-testid={`atlas-components-${index}`}>
                            {(
                              [
                                [t('pricing.atlas.labor'), atlas.components.labor],
                                [t('pricing.atlas.material'), atlas.components.material],
                                [t('pricing.atlas.equipment'), atlas.components.equipment],
                              ] as const
                            ).map(([label, value]) => (
                              <span
                                key={label}
                                className="flex items-baseline justify-between gap-2 text-[11px] text-ink-2"
                              >
                                <span>{label}</span>
                                <span className="data-number font-mono text-ink">
                                  {value != null ? formatEur(parseMoney(value)) : '—'}
                                </span>
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}
                {bottomUp && (
                  <div
                    className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]"
                    data-testid={`bottomup-line-${index}`}
                  >
                    <span
                      data-testid={`bottomup-chip-${index}`}
                      className={cn(
                        'inline-flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-0 text-[10px] font-medium',
                        bottomUp.status === 'OK' ? 'bg-ok-bg text-ok' : 'bg-warn-bg text-warn',
                      )}
                    >
                      {bottomUp.status === 'OK' ? (
                        <CircleCheck className="size-3 shrink-0" aria-hidden />
                      ) : (
                        <TriangleAlert className="size-3 shrink-0" aria-hidden />
                      )}
                      {bottomUp.status === 'OK'
                        ? t('pricing.bottomup.ok')
                        : t('pricing.bottomup.review')}
                    </span>
                    {bottomUp.status === 'REVIEW' && bottomUp.deviation != null && (
                      <span className="text-ink-2">
                        {t('pricing.bottomup.deviation').replace(
                          '{pct}',
                          formatConfidence(bottomUp.deviation),
                        )}
                      </span>
                    )}
                    {bottomUp.reconstructed_price != null && (
                      <span className="data-number text-ink-2">
                        {t('pricing.bottomup.reconstructed').replace(
                          '{price}',
                          formatEur(parseMoney(bottomUp.reconstructed_price)),
                        )}
                      </span>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        )}

        <div className="hairline-t grid gap-1.5 pt-2">
          {s.citation ? (
            <div className="grid gap-0.5">
              <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-ink-2">
                <span className="font-medium">{t('pricing.citation.beleg')}</span>
                <span className="font-mono">{provenanceLocator(s.citation.provenance)}</span>
                <span className="text-ink-3">({s.citation.provenance.source})</span>
              </span>
              <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-ink-2">
                <span className="font-medium">{t('pricing.citation.gaeb')}</span>
                <span className="font-mono">{s.citation.gaeb_code ?? '—'}</span>
                <span className="font-mono text-ink-3">{s.citation.record_id}</span>
              </span>
            </div>
          ) : (
            <span className="text-[11px] text-ink-2">{t('pricing.citation.none')}</span>
          )}

          <div className="grid gap-1.5">
            <div className="flex flex-wrap items-center gap-1.5">
              {editing ? (
                <>
                  <Input
                    autoFocus
                    type="text"
                    inputMode="decimal"
                    value={corrected}
                    onChange={(e) => {
                      setCorrected(e.target.value);
                      setCorrectError(false);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') submitCorrect();
                      if (e.key === 'Escape') {
                        setEditing(false);
                        setCorrectError(false);
                      }
                    }}
                    placeholder={t('pricing.correct.placeholder')}
                    className="h-8 w-44 font-mono text-[12px]"
                    aria-label={t('pricing.correct.aria')}
                    aria-invalid={correctError}
                  />
                  <Button size="sm" variant="success" onClick={submitCorrect} disabled={busy}>
                    {busy ? (
                      <Loader2 className="size-3.5 animate-spin" aria-hidden />
                    ) : (
                      <Check aria-hidden />
                    )}
                    {t('pricing.correct.apply')}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setEditing(false);
                      setCorrectError(false);
                    }}
                    disabled={busy}
                  >
                    <X aria-hidden />
                    {t('common.cancel')}
                  </Button>
                </>
              ) : (
                <>
                  <Button
                    size="sm"
                    variant="success"
                    onClick={() => onConfirm(note)}
                    disabled={!canConfirm || busy}
                    title={canConfirm ? undefined : t('pricing.confirm.noCitation')}
                  >
                    {busy ? (
                      <Loader2 className="size-3.5 animate-spin" aria-hidden />
                    ) : (
                      <Check aria-hidden />
                    )}
                    {t('pricing.confirm.button')}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setEditing(true)}
                    disabled={!canCorrect || busy}
                    title={canCorrect ? undefined : t('pricing.correct.noCitation')}
                  >
                    <Pencil aria-hidden />
                    {t('pricing.correct.button')}
                  </Button>
                </>
              )}
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-6 px-1.5 text-[11px]"
                onClick={() => setNoteOpen((v) => !v)}
                aria-expanded={noteOpen}
                disabled={busy}
                data-testid={`note-toggle-${index}`}
              >
                <StickyNote className="size-3.5" aria-hidden />
                {noteOpen ? t('pricing.note.close') : t('pricing.note.add')}
              </Button>
            </div>
            {noteOpen && (
              <Input
                value={note}
                onChange={(e) => onNoteChange?.(e.target.value)}
                placeholder={t('pricing.note.placeholder')}
                aria-label={t('pricing.note.aria')}
                disabled={busy}
                className="h-8 text-[12px]"
                data-testid={`position-note-${index}`}
              />
            )}
            {correctError && (
              <p role="alert" className="text-[11px] text-ko">
                {t('pricing.correct.invalid')}
              </p>
            )}
          </div>
        </div>

        {feedback && (
          <span className="grid gap-0.5">
            <span
              className={cn('text-[11px]', feedback.tone === 'ok' ? 'text-ok' : 'text-ko')}
              role="status"
            >
              {feedback.message}
            </span>
            {feedback.detail && (
              <span className="break-all font-mono text-[11px] text-ink-2">{feedback.detail}</span>
            )}
          </span>
        )}
      </CardContent>
    </Card>
  );
}
