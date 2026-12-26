import { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2, Search, Users } from 'lucide-react';
import { ApiError, AUSTRIAN_STATES, fetchCompetitors, type Competitor } from '@/api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select } from '@/components/ui/select';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { formatDate, formatEur, plural } from '@/lib/format';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';

/**
 * CompetitorsPanel — "Wer bietet mit?" (the flagship OSINT feature).
 *
 * Calls GET /api/v1/intelligence/competitors with the tender's CPV codes,
 * region and value range, and renders the ranked competitors: relevance
 * score, win counts, award values. The query bar is editable so the user
 * can probe adjacent sectors/regions/value bands — the input starts from
 * the notice's context (props), and every change is an honest server query
 * against public TED award data.
 *
 * Honest gap: the frontend tender contract (TenderUploadResult) does not yet
 * expose CPV codes / region / value range from the notice, so PipelineScreen
 * currently renders this panel with only the tender title. The panel falls
 * back to an editable construction CPV default until the backend exposes the
 * notice fields on the tender contract — never a silent fabricated query.
 *
 * Drill-down: when ``onSelect`` is provided, each ranked competitor's name
 * becomes a button (same affordance as the Top-Auftragnehmer rows) so the
 * parent can open the ContractorDrawer for ANY ranked competitor — not just
 * the Austria-wide top 10.
 *
 * Swiss Ledger register: utility component, zero brand accent — the data
 * table is ruled by hairlines, numbers right-aligned mono, region chips
 * quiet metadata.
 */

export interface CompetitorsPanelProps {
  /** CPV codes from the notice (e.g. ["45210000"]). Defaults to construction. */
  cpvCodes?: string[];
  /** NUTS-2 code (e.g. "AT13") or null/undefined for all of Austria. */
  region?: string | null;
  /** Lower bound of the notice's value range (EUR). */
  valueMin?: number | null;
  /** Upper bound of the notice's value range (EUR). */
  valueMax?: number | null;
  /** Max competitors returned (server caps at 50). */
  limit?: number;
  /** Override the card title (screen copy stays German). */
  title?: string;
  /** Optional tender title shown as context (which notice is being viewed). */
  tenderTitle?: string | null;
  /**
   * Called with every fetched competitor list so a parent can render derived
   * views — e.g. a market-share chart — WITHOUT issuing a second request.
   * Contract: the fetched list on success (possibly [] for a genuine
   * no-match), or null on failure (so the parent keeps its derived view in
   * the neutral "not available" state instead of claiming empty results).
   * The callback lives in a ref, so changing it never re-triggers the
   * panel's own fetch.
   */
  onResult?: (competitors: Competitor[] | null) => void;
  /**
   * Called when a ranked competitor's name is clicked — the parent opens the
   * ContractorDrawer for that entity. Optional: without it the name renders
   * as plain text (read-only contexts).
   */
  onSelect?: (competitor: Competitor) => void;
}

const DEFAULT_CPV = '45210000'; // building construction — a sensible start
const DEFAULT_CPV_CODES = [DEFAULT_CPV];
const STATE_OPTIONS = Object.entries(AUSTRIAN_STATES).sort((a, b) =>
  a[1].localeCompare(b[1], 'de'),
);

const HEADERS = [
  { key: 'name', label: t('competitors.col.name'), align: 'left' as const },
  { key: 'relevance', label: t('competitors.col.relevance'), align: 'right' as const },
  { key: 'awards', label: t('market.stat.awards'), align: 'right' as const },
  { key: 'value', label: t('competitors.col.value'), align: 'right' as const },
  { key: 'avg', label: t('market.stat.avg'), align: 'right' as const },
  { key: 'regions', label: t('competitors.col.regions'), align: 'left' as const },
  { key: 'last', label: t('competitors.col.last'), align: 'right' as const },
];

export function CompetitorsPanel({
  cpvCodes = DEFAULT_CPV_CODES,
  region = null,
  valueMin = null,
  valueMax = null,
  limit = 10,
  title = t('competitors.defaultTitle'),
  tenderTitle = null,
  onResult,
  onSelect,
}: CompetitorsPanelProps) {
  // onResult in a ref: the panel's runQuery stays referentially stable, so
  // a parent that passes an inline callback never causes re-fetch loops.
  const onResultRef = useRef(onResult);
  useEffect(() => {
    onResultRef.current = onResult;
  }, [onResult]);

  // ---- editable query inputs (pre-filled from the notice context) ----
  const [cpvText, setCpvText] = useState(cpvCodes.join(', '));
  const [regionText, setRegionText] = useState(region ?? '');
  const [valueMinText, setValueMinText] = useState(valueMin != null ? String(valueMin) : '');
  const [valueMaxText, setValueMaxText] = useState(valueMax != null ? String(valueMax) : '');

  // ---- committed query (the last one actually sent to the server) ----
  const [query, setQuery] = useState(() => buildQuery(cpvCodes, region, valueMin, valueMax, limit));
  const [result, setResult] = useState<Competitor[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  // Request sequence guard: when props/query change mid-flight (e.g. the
  // user switches region while a request is still out), a stale response
  // must never overwrite the newer one — for the panel's own table or for
  // the parent's derived views (onResult).
  const requestSeqRef = useRef(0);

  const runQuery = useCallback(async (q: typeof query) => {
    const seq = ++requestSeqRef.current;
    setLoading(true);
    setFailed(false);
    setErrorMessage(null);
    setErrorDetail(null);
    try {
      const competitors = await fetchCompetitors(q);
      if (seq !== requestSeqRef.current) return; // a newer query superseded this one
      setResult(competitors);
      onResultRef.current?.(competitors);
    } catch (err) {
      if (seq !== requestSeqRef.current) return;
      setResult(null);
      setFailed(true);
      onResultRef.current?.(null);
      if (err instanceof ApiError) {
        if (err.status === 0) {
          setErrorMessage(t('error.network'));
          setErrorDetail(null);
        } else if (err.status === 401) {
          setErrorMessage(t('competitors.errAuth'));
          setErrorDetail(err.message === 'network' ? null : err.message);
        } else if (err.status === 503) {
          setErrorMessage(t('market.error.unavailable'));
          setErrorDetail(err.message === 'network' ? null : err.message);
        } else {
          setErrorMessage(t('market.error.http').replace('{status}', String(err.status)));
          setErrorDetail(err.message === 'network' ? null : err.message);
        }
      } else {
        setErrorMessage(t('market.error.unexpected'));
        setErrorDetail(err instanceof Error ? err.message : null);
      }
    } finally {
      if (seq === requestSeqRef.current) setLoading(false);
    }
  }, []);

  // Fetch whenever the committed query changes (search) or retry is clicked.
  useEffect(() => {
    void runQuery(query);
  }, [query, runQuery, attempt]);

  // Re-sync the editable inputs + committed query when the notice context
  // props change after mount (e.g. a new tender is loaded). Initialized with
  // the mount-time key so the first render does not double-fetch.
  const propsKey = [cpvCodes.join(','), region ?? '', valueMin ?? '', valueMax ?? '', limit].join(
    '|',
  );
  const lastPropsKeyRef = useRef<string>(propsKey);
  useEffect(() => {
    if (lastPropsKeyRef.current === propsKey) return;
    lastPropsKeyRef.current = propsKey;
    setCpvText(cpvCodes.join(', '));
    setRegionText(region ?? '');
    setValueMinText(valueMin != null ? String(valueMin) : '');
    setValueMaxText(valueMax != null ? String(valueMax) : '');
    setQuery(buildQuery(cpvCodes, region, valueMin, valueMax, limit));
  }, [propsKey, cpvCodes, region, valueMin, valueMax, limit]);

  const search = () => {
    const codes = cpvText
      .split(',')
      .map((c) => c.trim())
      .filter(Boolean);
    if (codes.length === 0) {
      setFailed(true);
      setErrorMessage(t('competitors.errCpv'));
      setErrorDetail(null);
      return;
    }
    setQuery({
      cpv_codes: codes,
      region: regionText || null,
      value_min: toNumberOrNull(valueMinText),
      value_max: toNumberOrNull(valueMaxText),
      limit,
    });
  };

  return (
    <Card className="border-rule bg-surface">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold text-ink">
          <Users className="size-4 text-ink-2" aria-hidden />
          {title}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">
          {t('competitors.desc')}
          {tenderTitle && (
            <span className="mt-1 block truncate font-mono text-[11px] text-ink-3">
              {t('competitors.forContext').replace('{title}', tenderTitle)}
            </span>
          )}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3 px-4 pb-4">
        {/* Query bar */}
        <form
          className="grid gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            search();
          }}
        >
          <div className="grid gap-x-3 gap-y-2 sm:grid-cols-2 lg:grid-cols-[2fr_1fr_1fr_1fr]">
            <div className="grid gap-1.5">
              <Label htmlFor="competitors-cpv" className="text-xs text-ink-2">
                {t('competitors.cpvLabel')}
              </Label>
              <Input
                id="competitors-cpv"
                value={cpvText}
                onChange={(e) => setCpvText(e.target.value)}
                placeholder="z. B. 45210000, 45310000"
                spellCheck={false}
                className="font-mono text-xs"
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="competitors-region" className="text-xs text-ink-2">
                {t('competitors.regionLabel')}
              </Label>
              <Select
                id="competitors-region"
                value={regionText}
                onChange={(e) => setRegionText(e.target.value)}
              >
                <option value="">{t('market.allAustria')}</option>
                {STATE_OPTIONS.map(([code, name]) => (
                  <option key={code} value={code}>
                    {name} ({code})
                  </option>
                ))}
              </Select>
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="competitors-value-min" className="text-xs text-ink-2">
                {t('competitors.valueMin')}
              </Label>
              <Input
                id="competitors-value-min"
                type="number"
                min={0}
                step="any"
                value={valueMinText}
                onChange={(e) => setValueMinText(e.target.value)}
                placeholder={t('common.optional')}
                className="data-number text-xs"
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="competitors-value-max" className="text-xs text-ink-2">
                {t('competitors.valueMax')}
              </Label>
              <Input
                id="competitors-value-max"
                type="number"
                min={0}
                step="any"
                value={valueMaxText}
                onChange={(e) => setValueMaxText(e.target.value)}
                placeholder={t('common.optional')}
                className="data-number text-xs"
              />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" type="submit" disabled={loading}>
              {loading ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden />
              ) : (
                <Search className="size-3.5" aria-hidden />
              )}
              {loading ? t('common.loading') : t('competitors.search')}
            </Button>
            {failed && (
              <Button
                variant="outline"
                size="sm"
                type="button"
                onClick={() => setAttempt((a) => a + 1)}
              >
                {t('common.retry')}
              </Button>
            )}
          </div>
        </form>

        {/* States */}
        {failed && (
          <Alert variant="destructive">
            <AlertTitle>{errorMessage ?? t('common.error')}</AlertTitle>
            {errorDetail && (
              <AlertDescription className="font-mono text-[12px] break-all">
                {errorDetail}
              </AlertDescription>
            )}
          </Alert>
        )}

        {loading && !result && (
          <Table aria-label={t('competitors.loadingAria')} aria-busy="true">
            <TableHeader>
              <TableRow>
                {HEADERS.map((h) => (
                  <TableHead
                    key={h.key}
                    scope="col"
                    className={h.align === 'right' ? 'text-right' : undefined}
                  >
                    {h.label}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {Array.from({ length: 5 }, (_, r) => (
                <TableRow key={r}>
                  {HEADERS.map((h, c) => (
                    <TableCell
                      key={h.key}
                      className={h.align === 'right' ? 'text-right' : undefined}
                    >
                      <div
                        className="h-3 animate-pulse rounded-sm bg-muted"
                        style={{
                          width: `${c === 0 ? 55 : c % 2 === 1 ? 28 : 40}%`,
                          marginLeft: h.align === 'right' ? 'auto' : undefined,
                        }}
                      />
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        {!loading && !failed && result && result.length === 0 && (
          <div className="grid gap-1 rounded-md border border-dashed border-rule px-4 py-8 text-center">
            <p className="text-[13px] font-medium text-ink">{t('competitors.emptyTitle')}</p>
            <p className="text-xs text-ink-2">{t('competitors.emptyBody')}</p>
          </div>
        )}

        {!loading && !failed && result && result.length > 0 && (
          <div className="overflow-x-auto rounded-md border border-rule">
            <Table aria-label={t('competitors.tableAria')}>
              <TableHeader>
                <TableRow>
                  {HEADERS.map((h) => (
                    <TableHead
                      key={h.key}
                      scope="col"
                      className={cn('h-9 bg-surface', h.align === 'right' && 'text-right')}
                    >
                      {h.label}
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {result.map((c) => (
                  <TableRow key={c.entity_id}>
                    <TableCell className="max-w-72">
                      <div className="flex min-w-0 items-center gap-2">
                        {onSelect ? (
                          <button
                            type="button"
                            onClick={() => onSelect(c)}
                            className="min-w-0 flex-1 truncate rounded-sm text-left text-[13px] font-medium text-ink underline-offset-2 transition-colors hover:underline focus-ring"
                            aria-label={t('market.profileAria').replace('{name}', c.name)}
                            title={c.name}
                          >
                            {c.name}
                          </button>
                        ) : (
                          <span className="text-[13px] font-medium text-ink">{c.name}</span>
                        )}
                        {!c.is_active && (
                          <Badge variant="outline" className="shrink-0 px-1.5 py-0 text-[10px]">
                            {t('competitors.inactive')}
                          </Badge>
                        )}
                      </div>
                    </TableCell>
                    <TableCell className="text-right">
                      <RelevanceBadge score={c.relevance_score} />
                    </TableCell>
                    <TableCell className="data-number text-right">
                      {c.total_awards}{' '}
                      <span className="text-[11px] text-ink-3">
                        {plural(c.total_awards, t('market.awardOne'), t('market.stat.awards'))}
                      </span>
                    </TableCell>
                    <TableCell className="data-number text-right">
                      {formatEur(c.total_award_value)}
                    </TableCell>
                    <TableCell className="data-number text-right">
                      {formatEur(c.avg_contract_value)}
                    </TableCell>
                    <TableCell>
                      <RegionTags regions={c.active_regions} />
                    </TableCell>
                    <TableCell className="data-number text-right text-[12px] text-ink-2">
                      {c.last_award_date ? formatDate(c.last_award_date) : '—'}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}

        {!loading && !failed && result && result.length > 0 && (
          <p className="text-[11px] text-ink-3">{t('competitors.rankingNote')}</p>
        )}
      </CardContent>
    </Card>
  );
}

/** Relevance badge, color-coded by strength (>=6 strong, >=4 medium). */
function RelevanceBadge({ score }: { score: number }) {
  const variant = score >= 6 ? 'success' : score >= 4 ? 'default' : 'outline';
  return (
    <Badge
      variant={variant}
      className="px-1.5 py-0 text-[11px]"
      aria-label={t('competitors.relevanceAria').replace('{score}', String(score))}
    >
      <span className="data-number">{score}</span>
    </Badge>
  );
}

/** NUTS-2 codes → state names, clipped to the first few. */
function RegionTags({ regions }: { regions: string[] }) {
  const tags = regions.slice(0, 3);
  const rest = regions.length - tags.length;
  return (
    <div className="flex flex-wrap items-center gap-1">
      {tags.length === 0 && <span className="text-[11px] text-ink-3">—</span>}
      {tags.map((code) => (
        <Badge key={code} variant="outline" className="px-1.5 py-0 text-[10px] text-ink-2">
          {AUSTRIAN_STATES[code] ?? code}
        </Badge>
      ))}
      {rest > 0 && <span className="text-[11px] text-ink-3">+{rest}</span>}
    </div>
  );
}

function buildQuery(
  cpvCodes: string[],
  region: string | null,
  valueMin: number | null,
  valueMax: number | null,
  limit: number,
) {
  return {
    cpv_codes: cpvCodes.length > 0 ? cpvCodes : DEFAULT_CPV_CODES,
    region,
    value_min: valueMin,
    value_max: valueMax,
    limit,
  };
}

function toNumberOrNull(text: string): number | null {
  if (text.trim() === '') return null;
  const n = Number(text.replace(',', '.'));
  return Number.isFinite(n) ? n : null;
}
