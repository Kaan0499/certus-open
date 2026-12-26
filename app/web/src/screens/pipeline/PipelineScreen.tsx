import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Circle,
  CircleCheck,
  CircleX,
  FileUp,
  Loader2,
  RefreshCw,
  TriangleAlert,
} from 'lucide-react';
import { usePipeline } from '@/state/PipelineContext';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { StatCell } from '@/components/shared/StatCell';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { CompetitorsPanel } from '@/components/intelligence/CompetitorsPanel';
import { PIPELINE_STEPS, lastCompletedStep, type StageValue } from '@/lib/pipeline';
import { germanError, t, type DeKey } from '@/lib/i18n';
import { ErrorBanner, type BannerMessage } from './ErrorBanner';
import { formatCount } from './format';
import { cn } from '@/lib/utils';
import { ApiError, fetchSuppliers } from '@/api';
import type { RunReplyInput } from '@/api';
import type { Supplier, Violation } from '@/types/contracts';

const EXAMPLE_SUPPLIERS = `[
  {
    "supplier_id": "sup-demo-001",
    "name": "Bau GmbH & Co KG",
    "email": "angebote@bau-demo.example.com",
    "trades": ["MAURER", "ELEKTRO"],
    "active": true
  },
  {
    "supplier_id": "sup-demo-002",
    "name": "Elektro Muster GmbH",
    "email": "preise@elektro-mueller.example.com",
    "trades": ["ELEKTRO"],
    "active": true
  }
]`;

type ParseResult =
  { ok: true; suppliers: Supplier[] } | { ok: false; message: string; detail: string | null };

function parseSuppliers(text: string): ParseResult {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch (err) {
    const g = germanError(err);
    return { ok: false, message: t('pipeline.suppliers.errJson'), detail: g.detail };
  }
  if (!Array.isArray(data)) {
    return {
      ok: false,
      message: t('pipeline.suppliers.errNotList'),
      detail: t('pipeline.suppliers.errNotListDetail'),
    };
  }
  for (let i = 0; i < data.length; i++) {
    const item = data[i];
    if (typeof item !== 'object' || item === null || Array.isArray(item)) {
      return {
        ok: false,
        message: t('pipeline.suppliers.errEntry').replace('{n}', String(i + 1)),
        detail: t('pipeline.suppliers.errEntryDetail'),
      };
    }
    const rec = item as Record<string, unknown>;
    if (typeof rec.name !== 'string' || rec.name.trim() === '') {
      return {
        ok: false,
        message: t('pipeline.suppliers.errName').replace('{n}', String(i + 1)),
        detail: JSON.stringify(rec),
      };
    }
    if (
      rec.trades !== undefined &&
      (!Array.isArray(rec.trades) || rec.trades.some((tr) => typeof tr !== 'string'))
    ) {
      return {
        ok: false,
        message: t('pipeline.suppliers.errTrades').replace('{n}', String(i + 1)),
        detail: null,
      };
    }
    if (rec.email !== undefined && typeof rec.email !== 'string') {
      return {
        ok: false,
        message: t('pipeline.suppliers.errEmail').replace('{n}', String(i + 1)),
        detail: null,
      };
    }
  }
  return { ok: true, suppliers: data as unknown as Supplier[] };
}

/**
 * "Ablauf" — the live stage-by-stage detail view. The shell renders the
 * 8-step stepper; this screen holds the real actions that advance the
 * pipeline (POST /pipelines/{id}/run): suppliers for the mapping, the
 * supplier replies, and the compliance run.
 */
export function PipelineScreen() {
  const navigate = useNavigate();
  const {
    tender,
    status,
    loading,
    working,
    error,
    errorDetail,
    stage,
    halted,
    report,
    blocked,
    run,
    refresh,
  } = usePipeline();

  const hasTender = Boolean(tender || status);
  const stageKey = (stage ?? 'created') as StageValue;
  const exportBlocked = Boolean(status?.export_blocked) || blocked;
  const requestIds = status?.request_ids ?? [];
  const kos = (report?.violations ?? []).filter((v) => v.severity === 'KO');
  const nextAction = NEXT_ACTIONS[stageKey];

  const runWithSuppliers = async (suppliers: Supplier[]) => {
    const s = await run({ suppliers });
    return s != null;
  };

  const runWithReplies = async (replies: RunReplyInput[], fillFromVault: boolean) => {
    const s = await run({ replies, gate: !fillFromVault });
    return s != null;
  };

  const runGate = async () => {
    const s = await run({});
    return s != null;
  };

  if (!hasTender) {
    if (loading) {
      return <PipelineSkeleton />;
    }
    return (
      <div className="mx-auto grid w-full max-w-md gap-4">
        <ErrorBanner message={error} detail={errorDetail} />
        <Card className="border-rule bg-surface shadow-card">
          <CardContent className="grid justify-items-center gap-3 px-6 py-12 text-center">
            <FileUp className="size-6 text-ink-3" aria-hidden />
            <div className="grid gap-1">
              <h2 className="font-display text-lg font-semibold text-ink">
                {t('home.empty.title')}
              </h2>
              <p className="max-w-md text-sm text-ink-2">{t('home.empty.body')}</p>
            </div>
            <div className="mt-1">
              <Button size="sm" onClick={() => navigate('/upload')}>
                {t('nav.upload')}
                <ArrowRight className="size-3.5" aria-hidden />
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="grid gap-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="grid gap-1">
          <h1 className="font-display text-xl font-semibold text-ink">{t('pipeline.title')}</h1>
          <p className="flex items-start gap-1.5 text-sm text-ink-2">
            {halted && <CircleX className="mt-0.5 size-3.5 shrink-0 text-ko" aria-hidden />}
            <span>{t(`pipeline.stageDesc.${stageKey}` as DeKey)}</span>
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void refresh()}
          disabled={working || loading}
        >
          <RefreshCw
            className={cn('size-3.5', (working || loading) && 'animate-spin')}
            aria-hidden
          />
          {t('pipeline.refresh')}
        </Button>
      </header>

      <ErrorBanner
        message={error}
        detail={errorDetail}
        onRetry={error ? () => void refresh() : undefined}
      />

      <Card className="overflow-hidden border-rule bg-surface shadow-card">
        <div className="grid grid-cols-2 gap-px bg-rule sm:grid-cols-3 lg:grid-cols-6">
          <StatCell
            label={t('home.stage.positions')}
            value={formatCount(status?.position_count ?? tender?.position_count)}
          />
          <StatCell
            label={t('upload.field.packages')}
            value={formatCount(status?.package_count ?? tender?.trade_package_count)}
          />
          <StatCell
            label={t('pipeline.stats.requests')}
            value={formatCount(status?.request_count)}
          />
          <StatCell label={t('pipeline.stats.replies')} value={formatCount(status?.quote_count)} />
          <StatCell
            label={t('home.engine.pricedPositions')}
            value={formatCount(status?.priced_position_count)}
          />
          <StatCell
            label={t('pipeline.stats.unpriced')}
            value={formatCount(status?.unpriced_count)}
          />
        </div>
      </Card>

      <section aria-labelledby="pipeline-ledger-heading" className="grid gap-2">
        <h2
          id="pipeline-ledger-heading"
          className="font-display text-[13px] font-semibold text-ink"
        >
          {t('pipeline.ledger.title')}
        </h2>
        <Card
          data-testid="pipeline-ledger"
          className="overflow-hidden border-rule bg-surface shadow-card"
        >
          <ol className="divide-y divide-rule">
            {PIPELINE_STEPS.map((step, i) => {
              const state = ledgerState(stageKey, exportBlocked, i);
              return (
                <li key={step.id} className="relative flex items-start gap-3 px-4 py-3.5">
                  {state === 'current' && (
                    <span
                      aria-hidden
                      className="absolute inset-y-0 left-0 w-0.5 rounded-r-full bg-brand"
                    />
                  )}
                  <span
                    aria-hidden
                    className="data-number mt-0.5 w-5 shrink-0 text-right text-ink-3"
                  >
                    {String(i + 1).padStart(2, '0')}
                  </span>
                  <div className="grid min-w-0 flex-1 gap-0.5">
                    <p className="text-[13px] font-medium text-ink">{step.label}</p>
                    <p className="text-xs text-ink-3">{step.description}</p>
                    {state === 'failed' && <HaltedReason kos={kos} exportBlocked={exportBlocked} />}
                  </div>
                  <StageChip state={state} />
                </li>
              );
            })}
          </ol>
        </Card>
        {nextAction && !halted && !working && (
          <p>
            <Link
              to={nextAction.to}
              className="focus-ring inline-flex items-center gap-1 rounded-sm text-xs font-medium text-ink-2 transition-colors hover:text-ink"
            >
              {t(nextAction.labelKey)}
              <ArrowRight className="size-3.5" aria-hidden />
            </Link>
          </p>
        )}
      </section>

      {stageKey === 'ingested' && <SuppliersPanel working={working} onRun={runWithSuppliers} />}

      {(stageKey === 'matched' || stageKey === 'dispatched' || stageKey === 'replies_ingested') && (
        <RepliesPanel requestIds={requestIds} working={working} onRun={runWithReplies} />
      )}

      {(stageKey === 'replies_ingested' || stageKey === 'reconciled') && (
        <GateRunPanel working={working} onRun={runGate} />
      )}

      {stageKey === 'compliance_checked' && <ComplianceDonePanel />}

      {/* OSINT-Wettbewerber: der Tender-Vertrag (TenderUploadResult) liefert
          heute noch keine CPV-Codes/Region/Wertband aus der Bekanntmachung, also
          startet das Panel mit einem editierbaren Bau-CPV-Standardwert und dem
          Angebotstitel als Kontext. Sobald das Backend die Bekanntmachungsfelder
          am Tender-Contract exponiert, hier cpvCodes/region/valueMin/valueMax
          durchreichen (honest gap, nicht erfinden). */}
      <CompetitorsPanel tenderTitle={tender?.title ?? null} />
    </div>
  );
}

/**
 * Stage → the quiet forward link at the ledger's end. Only screens that are
 * actually routed in App.tsx (/review, /compliance, /preisspiegel); the
 * label names the next action, verb-first.
 */
const NEXT_ACTIONS: Partial<Record<StageValue, { to: string; labelKey: DeKey }>> = {
  reconciled: { to: '/review', labelKey: 'pipeline.next.review' },
  compliance_checked: { to: '/compliance', labelKey: 'pipeline.next.compliance' },
  human_confirmed: { to: '/compliance', labelKey: 'pipeline.next.export' },
  exported: { to: '/preisspiegel', labelKey: 'pipeline.next.preisspiegel' },
};

type LedgerState = 'done' | 'current' | 'pending' | 'failed';

/**
 * Ledger row state, driven by the same stage model as the shell stepper
 * (lastCompletedStep). One deliberate refinement: a fully exported tender
 * shows every row as done instead of pulsing the last one forever.
 */
function ledgerState(stage: StageValue, exportBlocked: boolean, index: number): LedgerState {
  if (stage === 'halted') {
    // A halted pipeline failed at the gate (KO) or at export verification.
    const failedAt = exportBlocked ? 6 : 7;
    return index === failedAt ? 'failed' : index < failedAt ? 'done' : 'pending';
  }
  if (stage === 'exported') return 'done';
  const last = lastCompletedStep(stage, exportBlocked);
  if (index < last) return 'done';
  if (index === last) return 'current';
  return 'pending';
}

/**
 * State chip: tint fill + icon + text label (status is never color alone).
 * The running step carries the screen's single brand accent with the pulsing
 * dot, matching the shell stepper.
 */
function StageChip({ state }: { state: LedgerState }) {
  if (state === 'current') {
    return (
      <span className="inline-flex shrink-0 items-center gap-1.5 rounded-sm bg-brand-bg px-1.5 py-0.5 text-xs font-medium text-brand">
        <span
          aria-hidden
          className="size-1.5 shrink-0 animate-[pulse-dot_1.6s_ease-in-out_infinite] rounded-full bg-brand"
        />
        {t('pipeline.chip.current')}
      </span>
    );
  }
  if (state === 'done') {
    return (
      <span className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-ok-bg px-1.5 py-0.5 text-xs font-medium text-ok">
        <CircleCheck className="size-3.5 shrink-0" aria-hidden />
        {t('pipeline.chip.done')}
      </span>
    );
  }
  if (state === 'failed') {
    return (
      <span className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-ko-bg px-1.5 py-0.5 text-xs font-medium text-ko">
        <CircleX className="size-3.5 shrink-0" aria-hidden />
        {t('pipeline.chip.failed')}
      </span>
    );
  }
  return (
    <span className="inline-flex shrink-0 items-center gap-1 px-1.5 py-0.5 text-xs text-ink-3">
      <Circle className="size-3.5 shrink-0" aria-hidden />
      {t('pipeline.chip.pending')}
    </span>
  );
}

/**
 * Halt reasons inline in the failed ledger row: what blocked the export
 * (KO violations with position and remediation) plus the recovery paths.
 */
function HaltedReason({ kos, exportBlocked }: { kos: Violation[]; exportBlocked: boolean }) {
  const navigate = useNavigate();
  return (
    <div data-testid="halted-alert" className="mt-2 grid gap-2 rounded-md bg-ko-bg p-3">
      <p className="flex items-center gap-1.5 text-[13px] font-medium text-ko">
        <TriangleAlert className="size-3.5 shrink-0" aria-hidden />
        {exportBlocked ? t('gate.locked') : t('export.errorNote')}
      </p>
      {kos.length > 0 && (
        <ul className="grid gap-1.5">
          {kos.map((v) => (
            <li key={v.violation_id} className="grid gap-0.5 rounded-sm bg-surface px-2.5 py-2">
              <span className="flex flex-wrap items-baseline gap-x-2 text-[13px] text-ink">
                <span className="data-number shrink-0 font-medium text-ko">{v.code}</span>
                <span className="min-w-0">{v.message}</span>
              </span>
              {v.position_number && (
                <span className="data-number text-ink-2">{v.position_number}</span>
              )}
              {v.remediation && (
                <span className="text-xs text-ink-2">
                  {t('pipeline.halted.remediation')}: {v.remediation}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={() => navigate('/review')}>
          {t('home.next.reviewCta')}
        </Button>
        <Button variant="outline" size="sm" onClick={() => navigate('/upload')}>
          {t('pipeline.halted.otherFile')}
        </Button>
      </div>
    </div>
  );
}

/** Skeleton rows matching the ledger row shape (no spinner for the list). */
function PipelineSkeleton() {
  return (
    <div className="grid gap-4">
      <span className="sr-only">{t('common.loading')}</span>
      <div aria-hidden className="grid gap-4" data-testid="pipeline-skeleton">
        <div className="grid gap-1.5">
          <div className="h-5 w-56 animate-pulse rounded-sm bg-muted" />
          <div className="h-3 w-80 max-w-full animate-pulse rounded-sm bg-muted" />
        </div>
        <Card className="overflow-hidden border-rule bg-surface shadow-card">
          <div className="divide-y divide-rule">
            {PIPELINE_STEPS.map((step) => (
              <div key={step.id} className="flex items-center gap-3 px-4 py-3.5">
                <div className="h-4 w-5 shrink-0 animate-pulse rounded-sm bg-muted" />
                <div className="grid min-w-0 flex-1 gap-1.5">
                  <div className="h-3.5 w-32 animate-pulse rounded-sm bg-muted" />
                  <div className="h-2.5 w-64 max-w-full animate-pulse rounded-sm bg-muted" />
                </div>
                <div className="h-5 w-20 shrink-0 animate-pulse rounded-sm bg-muted" />
              </div>
            ))}
          </div>
        </Card>
      </div>
    </div>
  );
}

interface SuppliersPanelProps {
  working: boolean;
  onRun: (suppliers: Supplier[]) => Promise<boolean>;
}

function SuppliersPanel({ working, onRun }: SuppliersPanelProps) {
  const [text, setText] = useState(EXAMPLE_SUPPLIERS);
  const [adopted, setAdopted] = useState<Supplier[] | null>(null);
  const [error, setError] = useState<BannerMessage | null>(null);
  const [directory, setDirectory] = useState<Supplier[] | null>(null);
  const [dirLoading, setDirLoading] = useState(false);
  const [dirError, setDirError] = useState<string | null>(null);
  const [selectedDir, setSelectedDir] = useState<Set<string>>(new Set());

  const loadDirectory = async () => {
    setDirLoading(true);
    setDirError(null);
    try {
      const res = await fetchSuppliers();
      setDirectory(res.suppliers);
      setSelectedDir(new Set(res.suppliers.map((s) => s.supplier_id)));
    } catch (err) {
      setDirError(
        err instanceof ApiError && err.status === 404
          ? t('pipeline.suppliers.dirUnavailable')
          : t('pipeline.suppliers.dirError'),
      );
    } finally {
      setDirLoading(false);
    }
  };

  useEffect(() => {
    void loadDirectory();
  }, []);

  const toggleDir = (id: string, checked: boolean) => {
    setSelectedDir((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const adoptFromDirectory = () => {
    const chosen = (directory ?? []).filter((s) => selectedDir.has(s.supplier_id));
    if (chosen.length === 0) return;
    setAdopted(chosen);
    setError(null);
  };

  const adopt = () => {
    const result = parseSuppliers(text);
    if (!result.ok) {
      setError({ message: result.message, detail: result.detail });
      setAdopted(null);
      return;
    }
    setError(null);
    setAdopted(result.suppliers);
  };

  const runNow = () => {
    if (!adopted || working) return;
    void onRun(adopted);
  };

  const dirSuppliers = directory ?? [];

  return (
    <Card className="border-rule bg-surface shadow-card">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="font-display text-[13px] font-semibold tracking-wide text-ink">
          {t('pipeline.suppliers.title')}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">
          {t('pipeline.suppliers.desc')}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 px-4 pb-4">
        <div className="grid gap-2" data-testid="suppliers-directory">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Label className="text-xs text-ink-2">{t('pipeline.suppliers.directory')}</Label>
            <Button
              variant="ghost"
              size="sm"
              className="h-7 gap-1 px-2 text-[12px]"
              onClick={() => void loadDirectory()}
              disabled={dirLoading || working}
            >
              <RefreshCw className={cn('size-3.5', dirLoading && 'animate-spin')} aria-hidden />
              {t('pipeline.refresh')}
            </Button>
          </div>
          {dirError && <p className="text-xs text-ko">{dirError}</p>}
          {dirSuppliers.length === 0 ? (
            <div className="rounded-md border border-rule bg-paper px-3 py-2.5 text-xs text-ink-2">
              {dirLoading ? t('pipeline.suppliers.dirLoading') : t('pipeline.suppliers.dirEmpty')}
            </div>
          ) : (
            <ul className="grid gap-1 rounded-md border border-rule bg-paper p-2">
              {dirSuppliers.map((s) => (
                <li
                  key={s.supplier_id}
                  className="flex items-center gap-2.5 rounded-sm px-1.5 py-1"
                >
                  <Checkbox
                    id={`dir-${s.supplier_id}`}
                    checked={selectedDir.has(s.supplier_id)}
                    onCheckedChange={(c) => toggleDir(s.supplier_id, c === true)}
                    aria-label={t('pipeline.suppliers.selectAria').replace('{name}', s.name)}
                  />
                  <Label
                    htmlFor={`dir-${s.supplier_id}`}
                    className="flex flex-1 flex-wrap items-baseline gap-x-2 text-[13px] font-normal"
                  >
                    <span className="font-medium text-ink">{s.name}</span>
                    <span className="font-mono text-[11px] text-ink-3">{s.email}</span>
                    <span className="text-[11px] text-ink-2">{(s.trades ?? []).join(', ')}</span>
                  </Label>
                </li>
              ))}
            </ul>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={adoptFromDirectory}
              disabled={working || selectedDir.size === 0}
              data-testid="adopt-directory"
            >
              {t('pipeline.suppliers.adopt')} ({formatCount(selectedDir.size)})
            </Button>
            {adopted && adopted.length > 0 && (
              <div className="grid gap-0.5 text-xs text-ink-2">
                <span>
                  {adopted.length === 1
                    ? t('pipeline.suppliers.adoptedOne')
                    : t('pipeline.suppliers.adoptedMany').replace('{n}', String(adopted.length))}
                </span>
                <span>{adopted.map((s) => s.name).join(' · ')}</span>
              </div>
            )}
          </div>
        </div>

        <details className="grid gap-2 rounded-md border border-rule bg-paper px-3 py-2">
          <summary className="cursor-pointer text-xs font-medium text-ink-2">
            {t('pipeline.suppliers.advanced')}
          </summary>
          <div className="grid gap-1.5 pt-2">
            <Label htmlFor="suppliers-json" className="text-xs text-ink-2">
              {t('pipeline.suppliers.jsonLabel')}
            </Label>
            <Textarea
              id="suppliers-json"
              rows={8}
              value={text}
              onChange={(e) => setText(e.target.value)}
              disabled={working}
              spellCheck={false}
              className="font-mono text-xs"
            />
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" onClick={adopt} disabled={working}>
                {t('pipeline.suppliers.jsonAdopt')}
              </Button>
            </div>
          </div>
        </details>

        <ErrorBanner message={error?.message ?? null} detail={error?.detail} />
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button size="sm" onClick={runNow} disabled={working || !adopted}>
            {working && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            {working ? t('pipeline.working') : t('pipeline.suppliers.cta')}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

interface RepliesPanelProps {
  requestIds: string[];
  working: boolean;
  onRun: (replies: RunReplyInput[], fillFromVault: boolean) => Promise<boolean>;
}

function RepliesPanel({ requestIds, working, onRun }: RepliesPanelProps) {
  const { refresh } = usePipeline();
  const [replies, setReplies] = useState<Record<string, string>>({});
  const [error, setError] = useState<BannerMessage | null>(null);
  const [bundle, setBundle] = useState('');
  const [bundleNote, setBundleNote] = useState<string | null>(null);
  const [fillFromVault, setFillFromVault] = useState(false);

  const setReply = (requestId: string, value: string) =>
    setReplies((prev) => ({ ...prev, [requestId]: value }));

  // Split one combined document (---- ANFRAGE <id> ---- sections, as written
  // by scripts/demo_seed.py into antworten-buendel.txt) into the per-request
  // textareas — one paste instead of N. When the section ids do not match
  // (a fresh upload generates new request ids), the sections are mapped BY
  // ORDER — the bundle is written in request order, so position i fills
  // request i; the note says so honestly.
  const splitBundle = () => {
    const sections = bundle.split(/^----\s*ANFRAGE\s+(\S+)\s*----$/m);
    if (sections.length < 3) {
      setBundleNote(t('pipeline.replies.bundleNone'));
      return;
    }
    const next: Record<string, string> = {};
    let filled = 0;
    let unknown = 0;
    let byOrder = false;
    const bodies: string[] = [];
    for (let i = 1; i + 1 < sections.length; i += 2) {
      const id = sections[i].trim();
      const body = sections[i + 1].trim();
      if (!body) continue;
      if (requestIds.includes(id)) {
        next[id] = body;
        filled += 1;
      } else {
        bodies.push(body);
        unknown += 1;
      }
    }
    if (filled === 0 && bodies.length > 0 && requestIds.length > 0) {
      requestIds.slice(0, bodies.length).forEach((rid, i) => {
        next[rid] = bodies[i];
      });
      filled = bodies.length;
      byOrder = true;
    }
    if (filled === 0) {
      setBundleNote(t('pipeline.replies.bundleNoMatch'));
      return;
    }
    setReplies((prev) => ({ ...prev, ...next }));
    const adopted =
      filled === 1
        ? t('pipeline.replies.bundleOne')
        : t('pipeline.replies.bundleMany').replace('{n}', String(filled));
    const suffix = byOrder
      ? ` (${t('pipeline.replies.bundleOrder')})`
      : unknown
        ? `, ${t('pipeline.replies.bundleUnknown').replace('{n}', String(unknown))}`
        : '';
    setBundleNote(adopted + suffix);
  };

  const runNow = async () => {
    const list = Object.entries(replies).flatMap(([requestId, textExport]) =>
      textExport.trim() ? [{ request_id: requestId, text_export: textExport }] : [],
    );
    if (list.length === 0 || working) return;
    setError(null);
    const ok = await onRun(list, fillFromVault);
    if (ok) setReplies({});
  };

  return (
    <Card className="border-rule bg-surface shadow-card">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="font-display text-[13px] font-semibold tracking-wide text-ink">
          {t('pipeline.replies.title')}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">
          {t('pipeline.replies.desc')}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3 px-4 pb-4">
        {requestIds.length === 0 ? (
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-xs text-ink-2">{t('pipeline.replies.noRequests')}</p>
            <Button variant="outline" size="sm" onClick={() => void refresh()} disabled={working}>
              {t('pipeline.replies.refresh')}
            </Button>
          </div>
        ) : (
          <>
            <div className="grid gap-2 rounded-md border border-rule bg-paper px-3 py-2.5">
              <Label htmlFor="reply-bundle" className="text-xs font-medium text-ink-2">
                {t('pipeline.replies.bundleTitle')}
              </Label>
              <p className="text-[11px] leading-snug text-ink-2">
                {t('pipeline.replies.bundleHint')}
              </p>
              <Textarea
                id="reply-bundle"
                rows={6}
                value={bundle}
                onChange={(e) => setBundle(e.target.value)}
                disabled={working}
                spellCheck={false}
                className="font-mono text-xs"
                placeholder="---- ANFRAGE req_… ----&#10;…"
              />
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={splitBundle}
                  disabled={working || bundle.trim() === ''}
                  data-testid="split-bundle"
                >
                  {t('pipeline.replies.split')}
                </Button>
                {bundleNote && <span className="text-xs text-ink-2">{bundleNote}</span>}
              </div>
            </div>
            <div className="hairline-t" aria-hidden />
            {requestIds.map((requestId) => (
              <div key={requestId} className="grid gap-1.5">
                <Label htmlFor={`reply-${requestId}`} className="text-xs text-ink-2">
                  {t('pipeline.replies.replyLabel')}{' '}
                  <span className="data-number">{requestId}</span>
                </Label>
                <Textarea
                  id={`reply-${requestId}`}
                  rows={6}
                  value={replies[requestId] ?? ''}
                  onChange={(e) => setReply(requestId, e.target.value)}
                  disabled={working}
                  spellCheck={false}
                  className="font-mono text-xs"
                />
              </div>
            ))}
          </>
        )}
        {requestIds.length > 0 && (
          <>
            <div className="hairline-t" aria-hidden />
            <div className="grid gap-1" data-testid="vault-fill-optin">
              <div className="flex items-center gap-2">
                <Checkbox
                  id="reply-fill-vault"
                  checked={fillFromVault}
                  onCheckedChange={(c) => setFillFromVault(c === true)}
                  aria-label={t('pipeline.replies.vaultFill')}
                />
                <Label htmlFor="reply-fill-vault" className="text-xs font-normal text-ink-2">
                  {t('pipeline.replies.vaultFill')}
                </Label>
              </div>
              {fillFromVault && (
                <p className="text-[11px] text-ink-3">{t('pipeline.replies.vaultFillHint')}</p>
              )}
            </div>
            <div className="flex flex-wrap items-center justify-end gap-3">
              {Object.values(replies).every((v) => v.trim() === '') && (
                <span className="mr-auto text-xs text-ink-3">
                  {t('pipeline.replies.needReply')}
                </span>
              )}
              <Button
                size="sm"
                onClick={() => void runNow()}
                disabled={working || Object.values(replies).every((v) => v.trim() === '')}
              >
                {working && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
                {working
                  ? t('pipeline.working')
                  : fillFromVault
                    ? t('pipeline.replies.ctaPaused')
                    : t('pipeline.replies.cta')}
              </Button>
            </div>
          </>
        )}
        <ErrorBanner message={error?.message ?? null} detail={error?.detail} />
      </CardContent>
    </Card>
  );
}

interface GateRunPanelProps {
  working: boolean;
  onRun: () => Promise<boolean>;
}

function GateRunPanel({ working, onRun }: GateRunPanelProps) {
  return (
    <Card className="border-rule bg-surface shadow-card">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="font-display text-[13px] font-semibold tracking-wide text-ink">
          {t('pipeline.gate.title')}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">{t('pipeline.gate.desc')}</CardDescription>
      </CardHeader>
      <CardContent className="px-4 pb-4">
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button size="sm" onClick={() => void onRun()} disabled={working}>
            {working && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            {working ? t('pipeline.gate.working') : t('pipeline.gate.cta')}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function ComplianceDonePanel() {
  const navigate = useNavigate();
  return (
    <Alert variant="success">
      <CircleCheck className="size-4" aria-hidden />
      <AlertTitle>{t('pipeline.gatePassed.title')}</AlertTitle>
      <AlertDescription className="grid gap-2.5">
        <span>{t('pipeline.gatePassed.body')}</span>
        <span className="flex flex-wrap gap-2">
          <Button size="sm" onClick={() => navigate('/review')}>
            {t('home.next.reviewCta')}
            <ArrowRight className="size-3.5" aria-hidden />
          </Button>
          <Button size="sm" variant="outline" onClick={() => navigate('/compliance')}>
            {t('home.next.gateCta')}
          </Button>
        </span>
      </AlertDescription>
    </Alert>
  );
}
