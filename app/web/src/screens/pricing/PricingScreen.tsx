import { useEffect, useMemo, useRef, useState } from 'react';
import { FileInput, Loader2, Plus, Sparkles, TriangleAlert, X } from 'lucide-react';
import {
  ApiError,
  confirmPrice,
  correctPrice,
  createPricingRfq,
  fetchAtlasLookup,
  fetchPricingClasses,
  fetchReview,
  fetchStlbSuggest,
  parseMoney,
  suggestPrices,
  validateBottomUp,
} from '@/api';
import type {
  AtlasMatch,
  BottomUpValidation,
  PositionSuggestion,
  PricingCostRange,
  StlbSuggestion,
  SuggestionAction,
} from '@/api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { formatEur, formatQty, plural } from '@/lib/format';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { lineTotal, type PricedPosition } from '@/types/contracts';
import { useDemoMode } from '@/hooks/useDemoMode';
import { PositionCard, type FeedbackNote } from './PositionCard';
import { VaultPanel } from './VaultPanel';
import { CalibrationPanel } from './CalibrationPanel';

/**
 * Preisfindung — the pricing-engine screen.
 *
 * Positions are entered as structured rows (text, unit, GAEB code) and sent
 * to POST /pricing/suggest. Each suggestion is
 * rendered as a PositionCard with the class badge, price (or flags), the
 * market corridor (KB §5.1), citation and the [Bestätigen] / [Korrigieren]
 * actions against POST /pricing/confirm and POST /pricing/correct
 * (write-backs land in the vault below).
 *
 * Instead of typing, the positions of the loaded tender can be taken over
 * with one click: the takeover reads the pipeline the same way the Prüfung
 * does (GET /tenders/{id}/review, the Positionen data source) and merges its
 * priced positions into the row editor as "text | unit | GAEB code" lines.
 *
 * The vault panel (GET /vault) is independent of the current pipeline.
 */

const TEXT_STORAGE_KEY = 'certus.pricing.text';
const SUGGESTIONS_STORAGE_KEY = 'certus.pricing.suggestions';
const FEEDBACK_STORAGE_KEY = 'certus.pricing.feedback';

/**
 * The PipelineContext persists the loaded tender under this key for
 * refresh-safety (see state/PipelineContext.tsx). The takeover sources the
 * loaded tender's id from the same persistence so it stays a read-only slice
 * of this screen — it does not couple /pricing to the provider tree.
 */
const PIPELINE_TENDER_STORAGE_KEY = 'certus.pipeline.tender';

const FILTER_ACTIONS: SuggestionAction[] = ['prefill_confirm', 'supplier_rfq', 'manual'];

type SuggestState = 'idle' | 'loading' | 'ok' | 'failed';

/**
 * Wave-3 pricing references for ONE position (per index). Best-effort:
 * a failed lookup degrades to null (no reference), never to an error state.
 */
interface PositionRefs {
  atlas: AtlasMatch | null;
  stlb: StlbSuggestion | null;
  bottomUp: BottomUpValidation | null;
  loading: boolean;
}

interface ParsedPosition {
  position_text: string;
  unit: string;
  gaeb_code?: string;
  quantity?: string;
}

/** Quantity shape the editor round-trips: digits with at most 3 decimals. */
const QTY_PATTERN = /^\d+([.,]\d{1,3})?$/;

/** Strict parse of a quantity string ("," or "." decimal separator). */
function parseQty(input: string): number | null {
  if (!QTY_PATTERN.test(input.trim())) return null;
  return Number(input.trim().replace(',', '.'));
}

/** Input guard: digits, at most one decimal separator, at most 3 decimals. */
function sanitizeQtyInput(value: string): string {
  let s = value.replace(/[^\d.,]/g, '');
  const sep = s.search(/[.,]/);
  if (sep >= 0) {
    const decimals = s
      .slice(sep + 1)
      .replace(/\D/g, '')
      .slice(0, 3);
    s = `${s.slice(0, sep).replace(/\D/g, '')}${s[sep]}${decimals}`;
  } else {
    s = s.replace(/\D/g, '');
  }
  return s;
}

/** One line per position; optional "text | unit | code | menge" split on the pipe. */
function parsePositions(text: string): ParsedPosition[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line.length > 0)
    .map((line) => {
      const [textPart, unitPart, codePart, qtyPart] = line.split('|').map((part) => part.trim());
      const p: ParsedPosition = { position_text: textPart ?? '', unit: unitPart ?? '' };
      if (codePart) p.gaeb_code = codePart;
      if (qtyPart && QTY_PATTERN.test(qtyPart)) p.quantity = qtyPart;
      return p;
    })
    .filter((p) => p.position_text.length > 0);
}

/** One editable row of the structured position editor. */
interface PositionRow {
  id: number;
  text: string;
  unit: string;
  gaeb: string;
  /** Raw quantity string; tender rows come parsed from the LV, manual ones typed. */
  quantity: string;
  /** True when the quantity came from the loaded tender (read-only display). */
  qtyFromTender: boolean;
}

let rowIdSeq = 0;

function toRow(p: ParsedPosition): PositionRow {
  rowIdSeq += 1;
  return {
    id: rowIdSeq,
    text: p.position_text,
    unit: p.unit,
    gaeb: p.gaeb_code ?? '',
    quantity: p.quantity ?? '',
    qtyFromTender: p.quantity != null,
  };
}

function textToRows(text: string): PositionRow[] {
  return parsePositions(text).map(toRow);
}

/**
 * The engine line format: "text | unit | gaeb | menge" with trailing empty
 * fields dropped; an empty unit before a set GAEB code keeps its slot so
 * the line round-trips through parsePositions. Only quantities imported from
 * the tender serialize (manual ones are session-only row context).
 */
function rowToLine(row: PositionRow): string {
  if (row.text.trim() === '') return '';
  const parts = [row.text, row.unit, row.gaeb, row.qtyFromTender ? row.quantity : ''];
  while (parts.length > 1 && parts[parts.length - 1].trim() === '') parts.pop();
  return parts.join(' | ');
}

function rowsToText(rows: PositionRow[]): string {
  return rows
    .map(rowToLine)
    .filter((line) => line.trim().length > 0)
    .join('\n');
}

function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

/** The loaded tender's id from the pipeline persistence, null without one. */
function readPipelineTenderId(): string | null {
  try {
    const raw = window.localStorage.getItem(PIPELINE_TENDER_STORAGE_KEY);
    if (!raw) return null;
    const tender = JSON.parse(raw) as { tender_id?: unknown };
    return typeof tender.tender_id === 'string' && tender.tender_id.length > 0
      ? tender.tender_id
      : null;
  } catch {
    // Corrupt persistence — treat as "no tender loaded".
    return null;
  }
}

/** One engine line per priced position: "text | unit | GAEB code | menge". */
function positionToLine(p: PricedPosition): string | null {
  const kurztext = p.kurztext.trim();
  if (!kurztext) return null;
  return [kurztext, p.unit.trim(), p.position_number.trim(), String(p.quantity)].join(' | ');
}

function takeoverHintText(n: number): string {
  return n === 1
    ? t('pricing.takeover.hintOne')
    : t('pricing.takeover.hint').replace('{n}', String(n));
}

function suggestErrorBanner(
  status: number | null,
  detail: string | null,
): { message: string; detail: string | null } | null {
  const mono = detail && detail !== 'network' ? detail : null;
  if (status === 0) return { message: t('error.network'), detail: null };
  if (status === 404) return { message: t('pricing.suggest.unavailable'), detail: mono };
  return { message: t('pricing.suggest.failed'), detail: mono };
}

/** Loading skeleton matching the suggestion-card shape (no spinners for lists). */
function SuggestionsSkeleton() {
  return (
    <div
      className="grid gap-2.5 px-4 pb-4"
      aria-busy="true"
      aria-label={t('pricing.skeleton.aria')}
      data-testid="pricing-suggestions-skeleton"
    >
      {[0, 1, 2].map((i) => (
        <div key={i} className="grid gap-2.5 rounded-md border border-rule px-4 py-3">
          <div className="h-3 w-44 animate-pulse rounded-sm bg-muted" />
          <div className="h-4 w-3/4 animate-pulse rounded-sm bg-muted" />
          <div className="h-6 w-28 animate-pulse rounded-sm bg-muted" />
          <div className="h-1.5 w-full animate-pulse rounded-sm bg-muted" />
          <div className="h-3 w-2/3 animate-pulse rounded-sm bg-muted" />
        </div>
      ))}
    </div>
  );
}

export function PricingScreen() {
  const [text, setText] = useState(() => window.localStorage.getItem(TEXT_STORAGE_KEY) ?? '');
  const [rows, setRows] = useState<PositionRow[]>(() =>
    textToRows(window.localStorage.getItem(TEXT_STORAGE_KEY) ?? ''),
  );
  const [inputRestored, setInputRestored] = useState(
    () => (window.localStorage.getItem(TEXT_STORAGE_KEY) ?? '').length > 0,
  );
  const [tenderDate, setTenderDate] = useState(todayIso());
  const [state, setState] = useState<SuggestState>('idle');
  const [suggestions, setSuggestions] = useState<PositionSuggestion[]>([]);
  const [suggestStatus, setSuggestStatus] = useState<number | null>(null);
  const [suggestDetail, setSuggestDetail] = useState<string | null>(null);
  const [costRanges, setCostRanges] = useState<PricingCostRange[]>([]);
  const [busyIndex, setBusyIndex] = useState<number | null>(null);
  const [feedback, setFeedback] = useState<Record<number, FeedbackNote>>({});
  /** Per-position note for the confirm/correct write-back; reset on success. */
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [refs, setRefs] = useState<Record<number, PositionRefs>>({});
  /** Incremented per suggest run; stale reference responses are dropped. */
  const suggestRunRef = useRef(0);
  const [vaultReload, setVaultReload] = useState(0);
  const [filterText, setFilterText] = useState('');
  const [filterAction, setFilterAction] = useState<'all' | SuggestionAction>('all');
  const [pipelineTenderId] = useState(() => readPipelineTenderId());
  const [takeoverBusy, setTakeoverBusy] = useState(false);
  const [takeoverNote, setTakeoverNote] = useState<{
    tone: 'ok' | 'error';
    message: string;
  } | null>(null);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteText, setPasteText] = useState('');
  /** Set while a row edit is the source of the text change (skip re-derivation). */
  const rowEditRef = useRef(false);

  const positions = useMemo(() => parsePositions(text), [text]);
  const busy = state === 'loading';

  /**
   * Row-to-engine-position mapping: rows with text serialize 1:1 into the
   * parsed positions (empty-text rows produce no line), so the n-th row
   * with text is the n-th suggestion's position.
   */
  const rowPositionIndex = useMemo(() => {
    const map = new Map<number, number>();
    let n = 0;
    for (const row of rows) {
      if (row.text.trim() === '') continue;
      map.set(row.id, n);
      n += 1;
    }
    return map;
  }, [rows]);

  /** Quantity + unit per engine position (from its row), for the cards. */
  const positionQty = useMemo(() => {
    const metas: Array<{ quantity: number | null; unit: string }> = [];
    for (const row of rows) {
      if (row.text.trim() === '') continue;
      metas.push({ quantity: parseQty(row.quantity), unit: row.unit.trim() });
    }
    return metas;
  }, [rows]);

  // Market corridors (KB §5.1) for the Preis-vs-Markt visual on each card.
  useEffect(() => {
    let cancelled = false;
    fetchPricingClasses()
      .then((res) => {
        if (!cancelled) setCostRanges(res.cost_ranges);
      })
      .catch(() => {
        if (!cancelled) setCostRanges([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Draft persistence: the position entries survive a page refresh.
  useEffect(() => {
    window.localStorage.setItem(TEXT_STORAGE_KEY, text);
  }, [text]);

  // Keep the row editor in lockstep with text changes that did not come from
  // a row edit (restore, takeover, paste): re-derive rows from the text.
  useEffect(() => {
    if (rowEditRef.current) {
      rowEditRef.current = false;
      return;
    }
    setRows(textToRows(text));
  }, [text]);

  // Restore the last session's suggestions + feedback on mount. At mount no
  // request is in flight (state is 'idle'); never restore over a live one.
  useEffect(() => {
    if (state === 'loading') return;
    try {
      const savedSuggestions = window.localStorage.getItem(SUGGESTIONS_STORAGE_KEY);
      const savedFeedback = window.localStorage.getItem(FEEDBACK_STORAGE_KEY);
      if (savedSuggestions) setSuggestions(JSON.parse(savedSuggestions) as PositionSuggestion[]);
      if (savedFeedback) setFeedback(JSON.parse(savedFeedback) as Record<number, FeedbackNote>);
    } catch {
      // Corrupted persistence — start clean.
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /**
   * Demo-Modus autofill ("one click, one result"): for a fresh session with a
   * loaded tender, the takeover + suggestion run once without any click — the
   * human still confirms each price. Skipped when a session was restored
   * (text or suggestions), so a refresh never re-runs the flow.
   */
  const { demo } = useDemoMode();
  const autofillDoneRef = useRef(false);
  const [autofillStage, setAutofillStage] = useState<'idle' | 'takeover' | 'suggest' | 'done'>(
    'idle',
  );
  const autofillRunning = autofillStage === 'takeover' || autofillStage === 'suggest';

  useEffect(() => {
    if (!demo || autofillDoneRef.current) return;
    autofillDoneRef.current = true;
    let restoredSuggestions: string | null = null;
    try {
      restoredSuggestions = window.localStorage.getItem(SUGGESTIONS_STORAGE_KEY);
    } catch {
      // localStorage unavailable — treat as absent.
    }
    if (!pipelineTenderId || inputRestored || restoredSuggestions) return;
    setAutofillStage('takeover');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [demo]);

  // Autofill executor: one stage per commit, so the suggest step always runs
  // with the text the takeover just committed (no stale-closure races).
  useEffect(() => {
    if (autofillStage === 'takeover') {
      let cancelled = false;
      void (async () => {
        try {
          await runTakeover();
        } finally {
          if (!cancelled) setAutofillStage('suggest');
        }
      })();
      return () => {
        cancelled = true;
      };
    }
    if (autofillStage === 'suggest') {
      let cancelled = false;
      void (async () => {
        try {
          await runSuggest();
        } catch {
          // runSuggest maps its own errors to the banner — nothing to add.
        } finally {
          if (!cancelled) setAutofillStage('done');
        }
      })();
      return () => {
        cancelled = true;
      };
    }
    return undefined;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autofillStage]);

  /** Persist suggestions + feedback after each successful suggest/confirm/correct. */
  const persistSession = (
    nextSuggestions: PositionSuggestion[],
    nextFeedback: Record<number, FeedbackNote>,
  ) => {
    try {
      window.localStorage.setItem(SUGGESTIONS_STORAGE_KEY, JSON.stringify(nextSuggestions));
      window.localStorage.setItem(FEEDBACK_STORAGE_KEY, JSON.stringify(nextFeedback));
    } catch {
      // localStorage unavailable — keep the session in memory only.
    }
  };

  /**
   * Wave-3 pricing references: after a successful suggest, resolve each
   * position's atlas match / text suggestion / bottom-up check in parallel,
   * best-effort. 404 (no atlas reference) and network errors degrade to
   * "no reference" — the client throws, the caller handles.
   */
  const loadRefs = (list: PositionSuggestion[], run: number) => {
    list.forEach((s, index) => {
      setRefs((prev) => ({
        ...prev,
        [index]: { atlas: null, stlb: null, bottomUp: null, loading: true },
      }));
      const unit = positions[index]?.unit;
      void (async () => {
        const [atlas, stlb, bottomUp] = await Promise.all([
          fetchAtlasLookup(s.position_text).catch(() => null),
          fetchStlbSuggest(s.position_text, 0.85).catch(() => [] as StlbSuggestion[]),
          s.price != null
            ? validateBottomUp({
                position_text: s.position_text,
                suggested_price: s.price,
                unit: unit || undefined,
              }).catch(() => null)
            : Promise.resolve(null),
        ]);
        if (suggestRunRef.current !== run) return;
        setRefs((prev) => ({
          ...prev,
          [index]: { atlas, stlb: stlb[0] ?? null, bottomUp, loading: false },
        }));
      })();
    });
  };

  /**
   * Row-editor writes: rows are the UI truth, text (the engine's source of
   * truth) is re-serialized from them. The sync effect above must not
   * re-derive rows from this text change, hence the guard.
   */
  const applyRows = (next: PositionRow[]) => {
    setRows(next);
    const nextText = rowsToText(next);
    if (nextText !== text) {
      rowEditRef.current = true;
      setText(nextText);
      if (inputRestored) setInputRestored(false);
    }
  };

  const updateRow = (id: number, patch: Partial<Omit<PositionRow, 'id'>>) => {
    applyRows(rows.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  };

  const addRow = () => {
    rowIdSeq += 1;
    applyRows([
      ...rows,
      { id: rowIdSeq, text: '', unit: '', gaeb: '', quantity: '', qtyFromTender: false },
    ]);
  };

  const removeRow = (id: number) => {
    applyRows(rows.filter((r) => r.id !== id));
  };

  /** Bulk paste: one change event carries the full content — append, collapse. */
  const onPasteChange = (value: string) => {
    const parsed = parsePositions(value);
    if (parsed.length === 0) {
      setPasteText(value);
      return;
    }
    applyRows([...rows, ...parsed.map(toRow)]);
    setPasteText('');
    setPasteOpen(false);
  };

  const runSuggest = async () => {
    if (busy || positions.length === 0) return;
    setState('loading');
    setSuggestStatus(null);
    setSuggestDetail(null);
    setFeedback({});
    setRefs({});
    try {
      const res = await suggestPrices({
        positions: positions.map((p) => {
          const base = p.unit
            ? { position_text: p.position_text, unit: p.unit }
            : { position_text: p.position_text };
          return p.gaeb_code ? { ...base, gaeb_code: p.gaeb_code } : base;
        }),
        tender_date: tenderDate || undefined,
      });
      setSuggestions(res.suggestions);
      persistSession(res.suggestions, {});
      setState('ok');
      loadRefs(res.suggestions, ++suggestRunRef.current);
    } catch (err) {
      setSuggestions([]);
      setState('failed');
      setSuggestStatus(err instanceof ApiError ? err.status : null);
      setSuggestDetail(err instanceof Error && err.message ? err.message : null);
    }
  };

  /**
   * One-click takeover: the priced positions of the loaded tender (the same
   * GET /tenders/{id}/review payload the Prüfung renders) become engine
   * lines. Existing lines are kept; positions that already have a line (by
   * GAEB code, else by text) are skipped to avoid dupes.
   */
  const runTakeover = async () => {
    if (!pipelineTenderId || takeoverBusy) return;
    setTakeoverBusy(true);
    setTakeoverNote(null);
    try {
      const bundle = await fetchReview(pipelineTenderId);
      const fetched = bundle.priced_lv.positions;
      if (fetched.length === 0) {
        setTakeoverNote({ tone: 'error', message: t('pricing.takeover.none') });
        return;
      }
      const existingLines = text
        .split('\n')
        .map((line) => line.trim())
        .filter((line) => line.length > 0);
      const known = new Set(
        parsePositions(text).map((p) => (p.gaeb_code ?? p.position_text).toLowerCase()),
      );
      const added: string[] = [];
      for (const p of fetched) {
        const line = positionToLine(p);
        if (!line) continue;
        const key = (p.position_number || p.kurztext.trim()).toLowerCase();
        if (known.has(key)) continue;
        known.add(key);
        added.push(line);
      }
      if (added.length === 0) {
        setTakeoverNote({ tone: 'ok', message: t('pricing.takeover.allPresent') });
        return;
      }
      setText([...existingLines, ...added].join('\n'));
      setTakeoverNote({ tone: 'ok', message: takeoverHintText(added.length) });
    } catch {
      setTakeoverNote({ tone: 'error', message: t('pricing.takeover.error') });
    } finally {
      setTakeoverBusy(false);
    }
  };

  const feedbackMessage = (err: unknown, okMessage: string): FeedbackNote => {
    if (err instanceof Error) {
      const status = err instanceof ApiError ? err.status : null;
      const detail = err.message && err.message !== 'network' ? err.message : null;
      let message = okMessage;
      if (status === 0) message = t('error.network');
      else if (status === 400) message = t('pricing.confirm.noRecord');
      else if (status === 404) message = t('pricing.action.unavailable');
      return { tone: 'error', message, detail };
    }
    return { tone: 'error', message: okMessage, detail: null };
  };

  /** Normalized write-back note: trimmed, or null when there is nothing to send. */
  const normalizeNote = (note?: string): string | null => {
    const trimmed = (note ?? '').trim();
    return trimmed.length > 0 ? trimmed : null;
  };

  const onConfirm = async (index: number, note?: string) => {
    const s = suggestions[index];
    if (!s?.citation || s.price == null) return;
    if (busyIndex != null) return;
    setBusyIndex(index);
    setFeedback((prev) => ({
      ...prev,
      [index]: { tone: 'ok', message: t('pricing.confirm.saving'), detail: null },
    }));
    try {
      await confirmPrice({
        record_id: s.citation.record_id,
        price: s.price,
        note: normalizeNote(note),
      });
      const feedbackNote: FeedbackNote = {
        tone: 'ok',
        message: t('pricing.confirm.saved'),
        detail: null,
      };
      setFeedback((prev) => ({ ...prev, [index]: feedbackNote }));
      setNotes((prev) => ({ ...prev, [index]: '' }));
      persistSession(suggestions, { ...feedback, [index]: feedbackNote });
      setVaultReload((r) => r + 1);
    } catch (err) {
      setFeedback((prev) => ({
        ...prev,
        [index]: feedbackMessage(err, t('pricing.confirm.failed')),
      }));
    } finally {
      setBusyIndex(null);
    }
  };

  const onCorrect = async (index: number, correctedPrice: string, note?: string) => {
    const s = suggestions[index];
    if (!s?.citation) return;
    if (busyIndex != null) return;
    setBusyIndex(index);
    setFeedback((prev) => ({
      ...prev,
      [index]: { tone: 'ok', message: t('pricing.correct.saving'), detail: null },
    }));
    try {
      await correctPrice({
        record_id: s.citation.record_id,
        corrected_price: correctedPrice,
        note: normalizeNote(note),
      });
      const feedbackNote: FeedbackNote = {
        tone: 'ok',
        message: t('pricing.correct.saved'),
        detail: null,
      };
      setFeedback((prev) => ({ ...prev, [index]: feedbackNote }));
      setNotes((prev) => ({ ...prev, [index]: '' }));
      persistSession(suggestions, { ...feedback, [index]: feedbackNote });
      setVaultReload((r) => r + 1);
    } catch (err) {
      setFeedback((prev) => ({
        ...prev,
        [index]: feedbackMessage(err, t('pricing.correct.failed')),
      }));
    } finally {
      setBusyIndex(null);
    }
  };

  const onRfq = async (index: number) => {
    const s = suggestions[index];
    if (!s || s.action !== 'supplier_rfq') return;
    if (busyIndex != null) return;
    setBusyIndex(index);
    setFeedback((prev) => ({
      ...prev,
      [index]: { tone: 'ok', message: t('pricing.rfq.saving'), detail: null },
    }));
    try {
      await createPricingRfq({
        position_text: s.position_text,
        unit: s.citation?.unit ?? null,
        gaeb_code: s.citation?.gaeb_code ?? null,
        vetoes: s.vetoes,
      });
      setFeedback((prev) => ({
        ...prev,
        [index]: {
          tone: 'ok',
          message: t('pricing.rfq.draft'),
          detail: null,
        },
      }));
    } catch (err) {
      setFeedback((prev) => ({
        ...prev,
        [index]: feedbackMessage(err, t('pricing.rfq.failed')),
      }));
    } finally {
      setBusyIndex(null);
    }
  };

  const banner = state === 'failed' ? suggestErrorBanner(suggestStatus, suggestDetail) : null;

  const filterActive = filterText.trim() !== '' || filterAction !== 'all';
  const filteredSuggestions = useMemo(
    () =>
      suggestions
        .map((s, index) => ({ suggestion: s, index }))
        .filter(({ suggestion }) => {
          const needle = filterText.trim().toLowerCase();
          const textOk = needle === '' || suggestion.position_text.toLowerCase().includes(needle);
          const actionOk = filterAction === 'all' || suggestion.action === filterAction;
          return textOk && actionOk;
        }),
    [suggestions, filterText, filterAction],
  );
  const allNeedRfq =
    suggestions.length > 0 &&
    suggestions.every((s) => s.action === 'supplier_rfq' || s.action === 'manual');

  const actionLabel = (a: SuggestionAction): string =>
    a === 'prefill_confirm'
      ? t('pricing.filter.prefill_confirm')
      : a === 'supplier_rfq'
        ? t('pricing.filter.supplier_rfq')
        : t('pricing.filter.manual');
  const filterItems: Array<{ key: 'all' | SuggestionAction; label: string; count: number }> = [
    { key: 'all', label: t('common.all'), count: suggestions.length },
    ...FILTER_ACTIONS.map((a) => ({
      key: a,
      label: actionLabel(a),
      count: suggestions.filter((s) => s.action === a).length,
    })),
  ];

  return (
    <div className="grid gap-4">
      <header className="grid gap-1">
        <h1 className="font-display text-xl font-semibold text-ink">{t('pricing.title')}</h1>
        <p className="text-[13px] text-ink-2">{t('pricing.subtitle')}</p>
      </header>

      <Card className="border-rule bg-surface">
        <CardHeader className="gap-1 px-4 py-3">
          <CardTitle className="font-display text-[13px] font-semibold tracking-wide text-ink">
            {t('pricing.input.title')}
          </CardTitle>
          <CardDescription className="text-xs text-ink-2">
            {t('pricing.input.prompt')}
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-2 px-4 pb-4">
          {rows.length === 0 ? (
            <p className="text-[12px] text-ink-2">{t('pricing.positions.none')}</p>
          ) : (
            <div className="grid gap-1.5">
              {rows.map((row, index) => {
                const posIndex = rowPositionIndex.get(row.id);
                const suggested = posIndex != null ? suggestions[posIndex] : undefined;
                const suggestedPrice =
                  suggested?.price != null ? parseMoney(suggested.price) : null;
                const qty = parseQty(row.quantity);
                const rowTotal =
                  qty != null && suggestedPrice != null ? lineTotal(qty, suggestedPrice) : null;
                return (
                  <div
                    key={row.id}
                    data-testid={`pricing-row-${index}`}
                    className="grid grid-cols-[1fr_5rem_6rem_4.5rem_6rem_auto] items-center gap-2"
                  >
                    <Input
                      value={row.text}
                      onChange={(e) => updateRow(row.id, { text: e.target.value })}
                      placeholder={t('pricing.rows.position')}
                      aria-label={t('pricing.rows.position')}
                      className="h-8 text-[12px]"
                    />
                    <Input
                      value={row.unit}
                      onChange={(e) => updateRow(row.id, { unit: e.target.value })}
                      placeholder={t('pricing.rows.unit')}
                      aria-label={t('pricing.rows.unit')}
                      className="h-8 text-[12px]"
                    />
                    <Input
                      value={row.gaeb}
                      onChange={(e) => updateRow(row.id, { gaeb: e.target.value })}
                      placeholder={t('pricing.rows.gaeb')}
                      aria-label={t('pricing.rows.gaeb')}
                      className="h-8 text-[12px]"
                    />
                    {row.qtyFromTender ? (
                      <span
                        data-testid={`pricing-row-qty-${index}`}
                        className="data-number truncate text-right text-[12px] text-ink-2"
                        title={t('review.col.qty')}
                      >
                        {formatQty(qty)}
                      </span>
                    ) : (
                      <Input
                        value={row.quantity}
                        onChange={(e) =>
                          updateRow(row.id, { quantity: sanitizeQtyInput(e.target.value) })
                        }
                        placeholder={t('review.col.qty')}
                        aria-label={t('review.col.qty')}
                        inputMode="decimal"
                        className="h-8 text-right font-mono text-[12px]"
                      />
                    )}
                    <span
                      data-testid={`pricing-row-total-${index}`}
                      className="data-number truncate text-right text-[12px] font-medium text-ink"
                      title={t('pricing.total')}
                    >
                      {rowTotal != null ? formatEur(rowTotal) : ''}
                    </span>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      aria-label={t('pricing.rows.remove')}
                      onClick={() => removeRow(row.id)}
                    >
                      <X className="size-3.5" aria-hidden />
                    </Button>
                  </div>
                );
              })}
            </div>
          )}
          {inputRestored && <p className="text-[11px] text-ink-3">{t('pricing.input.restored')}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              data-testid="pricing-add-row"
              onClick={addRow}
            >
              <Plus className="size-3.5" aria-hidden />
              {t('pricing.rows.add')}
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              data-testid="pricing-paste-toggle"
              aria-expanded={pasteOpen}
              onClick={() => setPasteOpen((open) => !open)}
            >
              {pasteOpen ? t('pricing.rows.pasteClose') : t('pricing.rows.paste')}
            </Button>
          </div>
          {pasteOpen && (
            <Textarea
              id="pricing-input"
              value={pasteText}
              onChange={(e) => onPasteChange(e.target.value)}
              rows={5}
              placeholder={t('pricing.input.placeholder')}
              aria-label={t('pricing.input.aria')}
              className="min-h-24 font-mono text-[12px]"
            />
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              data-testid="pricing-takeover"
              onClick={() => void runTakeover()}
              disabled={!pipelineTenderId || takeoverBusy}
              title={!pipelineTenderId ? t('pricing.takeover.empty') : undefined}
            >
              {takeoverBusy ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden />
              ) : (
                <FileInput className="size-3.5" aria-hidden />
              )}
              {t('pricing.takeover.button')}
            </Button>
            {!pipelineTenderId && (
              <span data-testid="pricing-takeover-empty" className="text-[11px] text-ink-3">
                {t('pricing.takeover.empty')}
              </span>
            )}
          </div>
          {autofillRunning && (
            <p data-testid="pricing-autofill-note" role="status" className="text-[11px] text-ink-2">
              {t('pricing.autofill.note')}
            </p>
          )}
          {takeoverNote && (
            <p
              data-testid="pricing-takeover-hint"
              role="status"
              className={cn('text-[11px]', takeoverNote.tone === 'ok' ? 'text-ok' : 'text-ko')}
            >
              {takeoverNote.message}
            </p>
          )}
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="grid gap-1">
              <Label htmlFor="pricing-tender-date" className="text-[11px] text-ink-2">
                {t('pricing.date.label')}
              </Label>
              <Input
                id="pricing-tender-date"
                type="date"
                value={tenderDate}
                onChange={(e) => setTenderDate(e.target.value)}
                className="h-8 w-44 text-[12px]"
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[11px] text-ink-2">
                {positions.length > 0
                  ? `${positions.length} ${plural(positions.length, t('pricing.positions.singular'), t('pricing.positions.plural'))}`
                  : t('pricing.positions.none')}
              </span>
              <Button
                data-testid="pricing-suggest"
                onClick={() => void runSuggest()}
                disabled={busy || positions.length === 0}
              >
                {busy ? (
                  <Loader2 className="size-4 animate-spin" aria-hidden />
                ) : (
                  <Sparkles className="size-4" aria-hidden />
                )}
                {t('pricing.suggest.button')}
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card className="overflow-hidden border-rule bg-surface">
        <CardHeader className="gap-1 px-4 py-3">
          <CardTitle className="font-display text-[13px] font-semibold tracking-wide text-ink">
            {t('pricing.results.title')}
          </CardTitle>
          <CardDescription className="text-xs text-ink-2">
            {t('pricing.results.desc')}
          </CardDescription>
        </CardHeader>

        {banner && (
          <div className="px-3 pb-3">
            <Alert variant="destructive">
              <TriangleAlert className="size-4" aria-hidden />
              <AlertTitle>{banner.message}</AlertTitle>
              <AlertDescription className="mt-1.5">
                {banner.detail && (
                  <span className="mb-2 block break-all font-mono text-[12px]">
                    {banner.detail}
                  </span>
                )}
                <Button
                  variant="outline"
                  size="sm"
                  data-testid="pricing-suggest-retry"
                  onClick={() => void runSuggest()}
                  disabled={busy || positions.length === 0}
                >
                  {t('common.retry')}
                </Button>
              </AlertDescription>
            </Alert>
          </div>
        )}

        {busy ? (
          <SuggestionsSkeleton />
        ) : suggestions.length === 0 ? (
          <div className="grid justify-items-center gap-2 px-4 py-12 text-center">
            <p className="font-display text-base font-semibold text-ink">
              {t('pricing.results.emptyTitle')}
            </p>
            <p className="max-w-md text-sm text-ink-2">{t('pricing.results.emptyBody')}</p>
          </div>
        ) : (
          <CardContent className="grid gap-2.5 px-4 pb-4">
            {allNeedRfq && (
              <Alert variant="warning" data-testid="pricing-all-rfq-summary">
                <TriangleAlert className="size-4" aria-hidden />
                <AlertDescription>{t('pricing.results.allRfq')}</AlertDescription>
              </Alert>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <Input
                data-testid="pricing-filter-input"
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                placeholder={t('pricing.filter.searchPlaceholder')}
                aria-label={t('pricing.filter.searchAria')}
                className="h-8 w-56 text-[12px]"
              />
              <div
                role="group"
                aria-label={t('pricing.filter.actionAria')}
                data-testid="pricing-filter-action"
                className="inline-flex items-center rounded-md border border-rule bg-surface p-0.5"
              >
                {filterItems.map((item) => {
                  const active = filterAction === item.key;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setFilterAction(item.key)}
                      className={cn(
                        'focus-ring inline-flex h-7 items-center gap-1.5 rounded-sm border px-2.5 text-xs font-medium transition-colors',
                        active
                          ? 'border-rule-strong bg-surface text-ink'
                          : 'border-transparent text-ink-2 hover:text-ink',
                      )}
                    >
                      {item.label}
                      <span
                        className={cn(
                          'data-number text-[11px]',
                          active ? 'text-ink-2' : 'text-ink-3',
                        )}
                      >
                        {item.count}
                      </span>
                    </button>
                  );
                })}
              </div>
              {filterActive && (
                <span data-testid="pricing-filter-count" className="text-[11px] text-ink-2">
                  {t('pricing.filter.count')
                    .replace('{shown}', String(filteredSuggestions.length))
                    .replace('{total}', String(suggestions.length))}
                </span>
              )}
            </div>
            {filteredSuggestions.length === 0 ? (
              <p className="py-6 text-center text-[13px] text-ink-2">
                {t('pricing.filter.noMatch')}
              </p>
            ) : (
              filteredSuggestions.map(({ suggestion: s, index }) => (
                <PositionCard
                  key={index}
                  suggestion={s}
                  index={index}
                  costRanges={costRanges}
                  busy={busyIndex === index}
                  feedback={feedback[index] ?? null}
                  onConfirm={(note) => void onConfirm(index, note)}
                  onCorrect={(price, note) => void onCorrect(index, price, note)}
                  onRfq={() => void onRfq(index)}
                  atlas={refs[index]?.atlas ?? null}
                  stlb={refs[index]?.stlb ?? null}
                  bottomUp={refs[index]?.bottomUp ?? null}
                  refLoading={refs[index]?.loading ?? false}
                  quantity={positionQty[index]?.quantity ?? null}
                  unit={positionQty[index]?.unit ?? ''}
                  note={notes[index] ?? ''}
                  onNoteChange={(value) => setNotes((prev) => ({ ...prev, [index]: value }))}
                />
              ))
            )}
          </CardContent>
        )}
      </Card>

      <VaultPanel reloadToken={vaultReload} />
      <CalibrationPanel />
    </div>
  );
}
