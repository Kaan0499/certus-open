import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  BarChart3,
  Database,
  FileClock,
  FileOutput,
  FileUp,
  Inbox,
  Lock,
  Send,
  Stamp,
  Users,
  X,
  Zap,
  type LucideIcon,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { lt } from '@/lib/i18n';
import type { StageValue } from '@/lib/pipeline';
import { usePipeline } from '@/state/PipelineContext';
import { cn } from '@/lib/utils';
import {
  KIND_LABEL,
  NODES,
  TOUR,
  type GuideNode,
  type GuideNodeId,
  type GuideNodeKind,
} from './guideData';
import { PricingFlowCard } from './PricingFlow';

const CANVAS_WIDTH = 1400;
const CANVAS_HEIGHT = 312;
/** Empty strip left of the first node, cut off so more of the diagram is visible. */
const CANVAS_TRIM_LEFT = 48;

interface NodePos {
  left: number;
  top: number;
  width: number;
  height: number;
}

const NODE_POS: Record<GuideNodeId, NodePos> = {
  onlv: { left: 60, top: 36, width: 150, height: 88 },
  step1: { left: 260, top: 36, width: 90, height: 88 },
  step2: { left: 372, top: 36, width: 90, height: 88 },
  step3: { left: 484, top: 36, width: 90, height: 88 },
  step4: { left: 596, top: 36, width: 90, height: 88 },
  step5: { left: 708, top: 36, width: 90, height: 88 },
  step6: { left: 820, top: 36, width: 90, height: 88 },
  step7: { left: 921.75, top: 34.75, width: 64, height: 64 },
  step8: { left: 1048, top: 36, width: 150, height: 88 },
  lock: { left: 912, top: 220, width: 110, height: 80 },
  export: { left: 1220, top: 36, width: 160, height: 66 },
  audit: { left: 1220, top: 112, width: 160, height: 66 },
  'suppliers-in': { left: 477, top: 220, width: 96, height: 80 },
  'outreach-in': { left: 582, top: 220, width: 96, height: 80 },
  'replies-in': { left: 687, top: 220, width: 96, height: 80 },
  'vault-in': { left: 792, top: 220, width: 96, height: 80 },
};

interface ArrowDef {
  from: readonly [number, number];
  to: readonly [number, number];
  ko?: boolean;
  dashed?: boolean;
}

const ARROWS: ArrowDef[] = [
  { from: [210, 80], to: [260, 80] },
  { from: [350, 80], to: [372, 80] },
  { from: [462, 80], to: [484, 80] },
  { from: [574, 80], to: [596, 80] },
  { from: [686, 80], to: [708, 80] },
  { from: [798, 80], to: [820, 80] },
  { from: [910, 80], to: [921.75, 80] },
  { from: [1012.25, 80], to: [1048, 80] },
  { from: [967, 125.25], to: [967, 220], ko: true },
  { from: [1198, 80], to: [1220, 69] },
  { from: [1198, 80], to: [1220, 145] },
  { from: [525, 220], to: [525, 124], dashed: true },
  { from: [630, 220], to: [630, 124], dashed: true },
  { from: [735, 220], to: [735, 124], dashed: true },
  { from: [840, 220], to: [840, 124], dashed: true },
];

const STAGE_TO_STEP: Partial<Record<StageValue, number>> = {
  ingested: 1,
  packaged: 2,
  matched: 3,
  dispatched: 4,
  replies_ingested: 5,
  reconciled: 6,
  compliance_checked: 7,
  human_confirmed: 8,
  exported: 8,
};

const KIND_STYLE: Record<GuideNodeKind, string> = {
  input: 'border-info/60 bg-info-bg/40',
  step: 'border-rule-strong bg-surface',
  decision: 'border-brand/70 bg-brand-bg/60',
  lock: 'border-ko/70 bg-ko-bg',
  output: 'border-brand/60 bg-surface',
  side: 'border-dashed border-rule-strong bg-muted',
};

const TITLE_SIZE: Record<GuideNodeKind, string> = {
  input: 'text-[13px]',
  step: 'text-[12px]',
  decision: 'text-[10px]',
  lock: 'text-[11px]',
  output: 'text-[12px]',
  side: 'text-[10.5px]',
};

const NODE_ICON: Partial<Record<GuideNodeId, LucideIcon>> = {
  onlv: FileUp,
  lock: Lock,
  export: FileOutput,
  audit: FileClock,
  'suppliers-in': Users,
  'outreach-in': Send,
  'replies-in': Inbox,
  'vault-in': Database,
};

const ICON_COLOR: Partial<Record<GuideNodeId, string>> = {
  onlv: 'text-info',
  lock: 'text-ko',
  export: 'text-brand',
  audit: 'text-info',
  'suppliers-in': 'text-ink-2',
  'outreach-in': 'text-ink-2',
  'replies-in': 'text-ink-2',
};

interface LiveMarker {
  id: GuideNodeId;
  halted: boolean;
}

export function GuideScreen() {
  const { tender, status, stage } = usePipeline();

  const [selected, setSelected] = useState<GuideNodeId | null>(null);
  const [tourActive, setTourActive] = useState(false);
  const [tourIndex, setTourIndex] = useState(0);
  const nodeRefs = useRef<Partial<Record<GuideNodeId, HTMLButtonElement | null>>>({});

  const live = useMemo<LiveMarker | null>(() => {
    if (!tender && !status) return null;
    if (stage === 'halted') return { id: 'step7', halted: true };
    const step = stage ? STAGE_TO_STEP[stage as StageValue] : undefined;
    if (!step) return null;
    return { id: `step${step}` as GuideNodeId, halted: false };
  }, [tender, status, stage]);

  const selectedNode = selected ? NODES[selected] : null;
  const tourNode = tourActive ? NODES[TOUR[tourIndex]] : null;

  const startTour = () => {
    setTourActive(true);
    setTourIndex(0);
    setSelected(TOUR[0]);
  };

  const endTour = () => setTourActive(false);

  const goNext = () => {
    if (tourIndex >= TOUR.length - 1) return;
    setTourIndex(tourIndex + 1);
    setSelected(TOUR[tourIndex + 1]);
  };

  const goBack = () => {
    if (tourIndex <= 0) return;
    setTourIndex(tourIndex - 1);
    setSelected(TOUR[tourIndex - 1]);
  };

  useEffect(() => {
    if (!tourActive) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'ArrowRight') goNext();
      else if (event.key === 'ArrowLeft') goBack();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tourActive, tourIndex]);

  useEffect(() => {
    if (!tourActive) return;
    const target = nodeRefs.current[TOUR[tourIndex]];
    const frame = requestAnimationFrame(() => {
      if (target && typeof target.scrollIntoView === 'function') {
        const prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        target.scrollIntoView({
          behavior: prefersReduced ? 'auto' : 'smooth',
          block: 'center',
          inline: 'center',
        });
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [tourActive, tourIndex]);

  return (
    <div data-testid="guide-screen" className="grid gap-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="grid max-w-prose gap-1">
          <h1 className="font-display text-xl font-semibold text-ink">
            {lt('So arbeitet Certus', 'How Certus works')}
          </h1>
          <p className="text-sm leading-relaxed text-ink-2">
            {lt(
              'Certus liest die .ONLV nach ÖNORM A 2063 ein, ordnet die Gewerkpakete den passenden Lieferanten zu und bepreist das Leistungsverzeichnis aus belegten Angeboten. Die Preisfindung schlägt zusätzlich Preise aus Ihrer eigenen Preisdatenbank vor, mit Beleg und Bestätigung durch Sie. Vor dem Export prüft Certus die Konformität: offene KO-Verstöße sperren den Export, jede Aktion bleibt im Audit-Protokoll.',
              'Certus reads the .ONLV file (ÖNORM A 2063), matches the trade packages with the right suppliers and prices the bill of quantities from offers with evidence. Price finding also suggests prices from your own price database, with evidence, and you confirm them. Before the export, Certus checks the offer: open KO violations lock the export. Every action stays in the audit log.',
            )}
          </p>
          <p className="text-xs text-ink-3">
            {lt(
              'Das Diagramm ist klickbar: Jeder Knoten zeigt, was an dieser Stelle passiert, welche Eingaben und Ausgaben es gibt und wo der Schritt im Programm liegt.',
              'You can click the diagram. Each box shows what happens there, what goes in and out, and where to find the step in the app.',
            )}
          </p>
        </div>
        <Button data-testid="guide-tour-start" onClick={startTour} className="shrink-0">
          {lt('Geführte Tour starten', 'Start guided tour')}
        </Button>
      </header>

      {/* Side by side only when the whole diagram fits next to the detail card. */}
      <div className="@container">
        <div className="grid items-start gap-6 @min-[1780px]:grid-cols-[minmax(0,1fr)_360px]">
          <div className="min-w-0">
            <div className="overflow-x-auto rounded-md border border-rule bg-surface/60 p-3">
              <div
                className="relative"
                style={{
                  width: CANVAS_WIDTH,
                  height: CANVAS_HEIGHT,
                  minWidth: CANVAS_WIDTH,
                  marginLeft: -CANVAS_TRIM_LEFT,
                }}
              >
                <svg
                  className="pointer-events-none absolute inset-0 h-full w-full"
                  viewBox={`0 0 ${CANVAS_WIDTH} ${CANVAS_HEIGHT}`}
                  aria-hidden="true"
                >
                  <defs>
                    <marker
                      id="guide-arrow"
                      viewBox="0 0 10 10"
                      refX="9"
                      refY="5"
                      markerWidth="7"
                      markerHeight="7"
                      orient="auto-start-reverse"
                    >
                      <path d="M 0 0 L 10 5 L 0 10 z" className="fill-ink-3" />
                    </marker>
                    <marker
                      id="guide-arrow-ko"
                      viewBox="0 0 10 10"
                      refX="9"
                      refY="5"
                      markerWidth="7"
                      markerHeight="7"
                      orient="auto-start-reverse"
                    >
                      <path d="M 0 0 L 10 5 L 0 10 z" className="fill-ko" />
                    </marker>
                  </defs>
                  {ARROWS.map((arrow, i) => (
                    <line
                      key={i}
                      x1={arrow.from[0]}
                      y1={arrow.from[1]}
                      x2={arrow.to[0]}
                      y2={arrow.to[1]}
                      strokeWidth={1.5}
                      strokeDasharray={arrow.dashed ? '4 3' : undefined}
                      markerEnd={arrow.ko ? 'url(#guide-arrow-ko)' : 'url(#guide-arrow)'}
                      className={cn(
                        arrow.ko
                          ? 'stroke-ko'
                          : arrow.dashed
                            ? 'stroke-rule-strong'
                            : 'stroke-ink-3',
                      )}
                    />
                  ))}
                </svg>

                {(Object.keys(NODE_POS) as GuideNodeId[]).map((id) => (
                  <NodeButton
                    key={id}
                    id={id}
                    node={NODES[id]}
                    pos={NODE_POS[id]}
                    selected={selected === id}
                    isTour={tourActive && TOUR[tourIndex] === id}
                    isLive={live?.id === id}
                    liveHalted={live?.halted ?? false}
                    onSelect={setSelected}
                    registerRef={(nodeId, el) => {
                      nodeRefs.current[nodeId] = el;
                    }}
                  />
                ))}

                <span
                  className="pointer-events-none absolute flex items-center gap-1 font-display text-[10px] font-semibold tracking-wide text-ko"
                  style={{ left: 992, top: 152, transform: 'translateX(-50%)' }}
                >
                  <Stamp className="size-3" aria-hidden />
                  {lt('KO offen', 'KO open')}
                </span>
                <span
                  className="pointer-events-none absolute font-display text-[10px] font-semibold tracking-wide text-ok"
                  style={{ left: 1020, top: 52, transform: 'translateX(-50%)' }}
                >
                  {lt('Konform ✓', 'Passed ✓')}
                </span>
              </div>
            </div>
            <Legend />
          </div>

          <aside
            data-testid="guide-detail"
            className="grid content-start gap-4 @min-[1780px]:sticky @min-[1780px]:top-6"
          >
            {selectedNode ? <NodeDetail node={selectedNode} /> : <OverviewCard />}
          </aside>
        </div>
      </div>

      <PricingGuideCard />

      <PricingFlowCard />

      {tourActive && tourNode && (
        <div
          data-testid="guide-tour"
          className="fixed inset-x-0 bottom-4 z-30 flex justify-center px-4"
        >
          <div className="flex w-full max-w-3xl flex-wrap items-center gap-x-4 gap-y-2 rounded-md border border-rule-strong bg-surface px-4 py-3 shadow-popover">
            <span className="data-number text-[11px] text-ink-3">
              {tourIndex + 1} / {TOUR.length}
            </span>
            <div className="grid min-w-0 flex-1 gap-0.5">
              <p className="font-display text-[13px] font-semibold tracking-wide text-ink">
                {tourNode.title}
              </p>
              <p className="truncate text-[11px] text-ink-2">
                {tourNode.detail.slice(0, 2).join(' ')}
              </p>
              {tourNode.demoValue && (
                <p
                  data-testid="guide-tour-value"
                  className="truncate text-[11px] font-medium text-brand"
                >
                  {lt('Warum das wichtig ist:', 'Why this matters:')} {tourNode.demoValue}
                </p>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="outline" onClick={goBack} disabled={tourIndex === 0}>
                <ArrowLeft className="size-3.5" aria-hidden />
                {lt('Zurück', 'Back')}
              </Button>
              <Button size="sm" onClick={goNext} disabled={tourIndex === TOUR.length - 1}>
                {lt('Weiter', 'Next')}
                <ArrowRight className="size-3.5" aria-hidden />
              </Button>
              <Button size="sm" variant="ghost" onClick={endTour}>
                <X className="size-3.5" aria-hidden />
                {lt('Beenden', 'End')}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function NodeButton({
  id,
  node,
  pos,
  selected,
  isTour,
  isLive,
  liveHalted,
  onSelect,
  registerRef,
}: {
  id: GuideNodeId;
  node: GuideNode;
  pos: NodePos;
  selected: boolean;
  isTour: boolean;
  isLive: boolean;
  liveHalted: boolean;
  onSelect: (id: GuideNodeId) => void;
  registerRef: (id: GuideNodeId, el: HTMLButtonElement | null) => void;
}) {
  const isDiamond = id === 'step7';
  const isLock = id === 'lock';
  return (
    <button
      type="button"
      data-testid={`guide-node-${id}`}
      aria-pressed={selected}
      aria-label={lt(`${node.title}: Details anzeigen`, `${node.title}: show details`)}
      onClick={() => onSelect(id)}
      ref={(el) => registerRef(id, el)}
      className={cn(
        'absolute flex flex-col items-center justify-center gap-1 rounded-md border text-center outline-none transition duration-150 hover:ring-2 hover:ring-brand focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2',
        KIND_STYLE[node.kind],
        isDiamond && 'rotate-45',
        isLock && '-rotate-2',
        selected && '-translate-y-px border-brand ring-2 ring-brand',
        isTour && 'bg-paper ring-2 ring-brand',
      )}
      style={{ left: pos.left, top: pos.top, width: pos.width, height: pos.height }}
    >
      <span
        className={cn(
          'flex h-full w-full flex-col items-center justify-center gap-1',
          isDiamond && '-rotate-45',
        )}
      >
        {isDiamond ? (
          <>
            <span className="data-number text-base text-ink">7</span>
            <span className="eyebrow text-brand">{lt('PRÜFUNG', 'CHECK')}</span>
          </>
        ) : (
          <NodeContent id={id} node={node} />
        )}
      </span>
      {isLive && (
        <span
          className={cn(
            'absolute -top-3 left-1/2 -translate-x-1/2 rounded-sm border px-2 py-px font-mono text-[10px] whitespace-nowrap',
            liveHalted ? 'border-ko bg-ko text-white' : 'border-brand bg-brand text-white',
          )}
        >
          {liveHalted
            ? lt('Ihr Angebot: angehalten', 'Your offer: stopped')
            : lt('Ihr Angebot: aktuell hier', 'Your offer: now here')}
        </span>
      )}
      {isTour && (
        <span className="absolute -top-3 right-2 rounded-sm bg-brand px-1.5 py-px font-display text-[10px] font-semibold tracking-widest text-white">
          Tour
        </span>
      )}
    </button>
  );
}

function NodeContent({ id, node }: { id: GuideNodeId; node: GuideNode }) {
  if (id === 'lock') {
    return (
      <>
        <Lock className="size-4 shrink-0 text-ko" aria-hidden />
        <span className="font-display text-[11px] leading-tight font-semibold tracking-wide text-ko">
          {node.title}
        </span>
        <span className="text-[10px] leading-tight text-ko">{node.caption}</span>
      </>
    );
  }
  if (id === 'step8') {
    return (
      <>
        <span className="data-number text-[10px] text-ink-3">08</span>
        <span className="flex items-center gap-1">
          <Stamp className="size-3.5 shrink-0 text-brand" aria-hidden />
          <span className="font-display text-[12px] font-semibold tracking-wide text-ink">
            {node.title}
          </span>
        </span>
        <span className="text-[10px] leading-snug text-ink-2">{node.caption}</span>
        <span className="-rotate-2 rounded-sm border border-brand px-1.5 py-px font-display text-[10px] font-semibold tracking-[0.08em] text-brand">
          {lt('FREIGEGEBEN', 'RELEASED')}
        </span>
      </>
    );
  }
  const Icon = NODE_ICON[id];
  const isStep = node.kind === 'step';
  return (
    <>
      {isStep && (
        <span className="data-number text-[10px] text-ink-3">
          {String(Number(id.slice(4))).padStart(2, '0')}
        </span>
      )}
      {Icon && (
        <Icon className={cn('size-4 shrink-0', ICON_COLOR[id] ?? 'text-ink-2')} aria-hidden />
      )}
      <span
        className={cn(
          'font-display leading-tight font-semibold tracking-wide text-ink',
          TITLE_SIZE[node.kind],
        )}
      >
        {node.title}
      </span>
      <span className="text-[10px] leading-snug text-ink-2">{node.caption}</span>
    </>
  );
}

function NodeDetail({ node }: { node: GuideNode }) {
  const navigate = useNavigate();
  return (
    <Card className="gap-4 border-rule bg-surface py-5 shadow-card">
      <CardHeader className="gap-1.5 px-5 py-0">
        <p className="text-xs font-medium text-ink-3">{KIND_LABEL[node.kind]}</p>
        <CardTitle className="font-display text-base font-semibold text-ink">
          {node.title}
        </CardTitle>
        {node.caption && (
          <CardDescription className="text-xs text-ink-2">{node.caption}</CardDescription>
        )}
      </CardHeader>
      <Separator />
      <CardContent className="grid gap-4 px-5 py-0">
        <section className="grid gap-1.5">
          <h3 className="text-[13px] font-semibold text-ink">
            {lt('Was passiert hier', 'What happens here')}
          </h3>
          {node.detail.map((paragraph) => (
            <p key={paragraph} className="text-xs leading-relaxed text-ink-2">
              {paragraph}
            </p>
          ))}
        </section>
        {node.demoValue && (
          <section className="grid gap-1.5">
            <h3 className="text-[13px] font-semibold text-brand">
              {lt('Warum das wichtig ist', 'Why this matters')}
            </h3>
            <p data-testid="guide-detail-value" className="text-xs leading-relaxed text-brand">
              {node.demoValue}
            </p>
          </section>
        )}
        <section className="grid gap-1.5">
          <h3 className="text-[13px] font-semibold text-ink">
            {lt('Eingaben / Ausgaben', 'Inputs / outputs')}
          </h3>
          <ul className="grid gap-1">
            {node.io.map((line) => (
              <li key={line} className="flex items-baseline gap-1.5">
                <span aria-hidden className="text-ink-3">
                  ▸
                </span>
                <span className="data-number text-ink-2">{line}</span>
              </li>
            ))}
          </ul>
        </section>
        {node.haftung && (
          <p className="rounded-md bg-warn-bg px-3 py-2 text-xs leading-relaxed text-warn">
            {lt('Haftung:', 'Liability:')} {node.haftung}
          </p>
        )}
        {node.route && (
          <div>
            <Button size="sm" variant="outline" onClick={() => navigate(node.route!)}>
              {lt('Im Programm öffnen', 'Open in the app')}
              <ArrowRight className="size-3.5" aria-hidden />
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function OverviewCard() {
  return (
    <Card className="gap-4 border-rule bg-surface py-5 shadow-card">
      <CardHeader className="gap-1.5 px-5 py-0">
        <CardTitle className="font-display text-base font-semibold text-ink">
          {lt('Wählen Sie einen Schritt im Diagramm', 'Choose a step in the diagram')}
        </CardTitle>
        <CardDescription className="text-xs leading-relaxed text-ink-2">
          {lt(
            'Jeder Knoten ist klickbar: Sie sehen, was an dieser Stelle passiert, welche Eingaben und Ausgaben es gibt und wo der Schritt im Programm liegt.',
            'You can click each box. You see what happens there, what goes in and out, and where to find the step in the app.',
          )}
        </CardDescription>
      </CardHeader>
      <Separator />
      <CardContent className="grid gap-2 px-5 py-0">
        <h3 className="text-[13px] font-semibold text-ink">
          {lt('Der Ablauf im Überblick', 'The workflow at a glance')}
        </h3>
        <ol className="grid gap-1">
          {[
            lt('ONLV-Datei → Parsen → Paketieren → Zuordnen', 'ONLV file → Read → Bundle → Match'),
            lt('Anfragen → Antworten → Preisspiegel', 'Request → Replies → Price grid'),
            lt(
              'Preisfindung aus Ihrer Preisdatenbank (mit Beleg)',
              'Price finding from your price database (with evidence)',
            ),
            lt('Prüfung (Entscheidung) → Freigabe & Export', 'Check (decision) → Release & export'),
            lt(
              'Ausgang: Bepreister ONLV-Export · Audit-Protokoll',
              'Output: Priced ONLV export · Audit log',
            ),
          ].map((line) => (
            <li key={line} className="data-number text-ink-2">
              {line}
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}

const PRICING_PATHS: Array<{ icon: LucideIcon; title: string; text: string }> = [
  {
    icon: Zap,
    title: lt('Sofort-Abgleich', 'Instant match'),
    text: lt(
      'Steht der Preis schon in Ihrer Preisdatenbank (exakter Treffer), kommt er sofort mit Beleg: ohne KI-Aufruf, in Sekunden.',
      'Is the price already in your price database (exact match)? Then it comes at once, with evidence: no AI call, in seconds.',
    ),
  },
  {
    icon: BarChart3,
    title: lt('Vergleichspreise mit Marktkorridor', 'Similar prices with market corridor'),
    text: lt(
      'Kein exakter Treffer? Certus nimmt den Median vergleichbarer Positionen und zeigt den Marktkorridor. Die Konfidenz kommt aus der Datenlage, nicht aus Bauchgefühl.',
      'No exact match? Certus takes the median of similar positions and shows the market corridor. The confidence comes from the data, not from a gut feeling.',
    ),
  },
  {
    icon: Inbox,
    title: lt('Anfrage statt Rateversuch', 'Request, not a guess'),
    text: lt(
      'Keine passenden Vergleichspreise? Dann geht eine Anfrage an den Lieferanten. Certus erfindet keinen Preis.',
      'No similar prices? Then a request goes to the supplier. Certus never makes up a price.',
    ),
  },
];

/**
 * Plain-language explainer for the Preisfindung (prefill engine) — the guide
 * is written for non-engineers: what it does, the three pricing paths, the
 * hard veto and the human confirmation gate.
 */
function PricingGuideCard() {
  const navigate = useNavigate();
  return (
    <Card
      data-testid="guide-pricing-card"
      className="gap-4 border-rule bg-surface py-5 shadow-card"
    >
      <CardHeader className="gap-1.5 px-5 py-0">
        <p className="text-xs font-medium text-ink-3">{lt('Preisfindung', 'Price finding')}</p>
        <CardTitle className="font-display text-base font-semibold text-ink">
          {lt(
            'Preise mit Beleg: sofort, begründet, ehrlich',
            'Prices with evidence: fast, clear, honest',
          )}
        </CardTitle>
        <CardDescription className="max-w-prose text-xs leading-relaxed text-ink-2">
          {lt(
            'Neben den Lieferantenanfragen bepreist Certus Positionen aus Ihrer eigenen Preisdatenbank: Jeder Vorschlag trägt seinen Beleg bei sich (Beleg, Seite, Zeile) und wird erst durch Ihre Bestätigung gültig. Je mehr belegte Preise drinliegen, desto mehr Sofort-Treffer.',
            'Certus does not only ask suppliers. It also prices positions from your own price database. Each suggestion comes with its evidence (document, page, line) and only counts once you confirm it. The more proven prices you have, the more instant matches you get.',
          )}
        </CardDescription>
      </CardHeader>
      <Separator />
      <CardContent className="grid gap-3 px-5 py-0">
        <div className="grid gap-3 md:grid-cols-3">
          {PRICING_PATHS.map((path) => (
            <div key={path.title} className="grid content-start gap-1.5">
              <p className="flex items-center gap-1.5 font-display text-[13px] font-semibold text-ink">
                <path.icon className="size-4 shrink-0 text-brand" aria-hidden />
                {path.title}
              </p>
              <p className="text-xs leading-relaxed text-ink-2">{path.text}</p>
            </div>
          ))}
        </div>
        <p className="max-w-prose rounded-md bg-warn-bg px-3 py-2 text-xs leading-relaxed text-warn">
          {lt(
            'Hartes Veto: Veraltete Entsorgungsklassen (z. B. Z2, seit der EBV-Novelle 2023) bekommen keinen Preisvorschlag. Certus verweigert und leitet zur Lieferantenanfrage. Das Veto schlägt jede Konfidenz; nur Sie können einen Preis gültig machen.',
            'Hard veto: outdated waste classes (e.g. Z2, since the 2023 EBV change) get no price suggestion. Certus refuses and sends you to a supplier request. The veto beats any confidence score. Only you can make a price valid.',
          )}
        </p>
        <p className="max-w-prose text-xs text-ink-2">
          <span className="font-semibold text-ink">{lt('Zum Vergleich:', 'To compare:')}</span>{' '}
          {lt(
            'Manuell bepreist ein Kalkulator rund 30–60 Positionen pro Stunde. Certus schlägt alle Positionen in Sekunden vor: Sie bestätigen oder korrigieren nur noch, und jede Entscheidung wird belegtes Wissen in der Preisdatenbank.',
            'By hand, an estimator prices about 30–60 positions per hour. Certus suggests prices for all positions in seconds. You only confirm or correct, and each decision is saved as a proven price in your price database.',
          )}
        </p>
        <div>
          <Button size="sm" variant="outline" onClick={() => navigate('/pricing')}>
            {lt('Preisfindung öffnen', 'Open price finding')}
            <ArrowRight className="size-3.5" aria-hidden />
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function Legend() {
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[10px] text-ink-3">
      <span className="flex items-center gap-1.5">
        <span className="h-2 w-4 rounded-sm bg-ink-3" />
        {lt('Datenfluss', 'Data flow')}
      </span>
      <span className="flex items-center gap-1.5">
        <span className="h-2 w-4 rounded-sm border border-dashed border-rule-strong" />
        {lt('Seiteneingang', 'Side input')}
      </span>
      <span className="flex items-center gap-1.5">
        <span className="h-2 w-4 rounded-sm bg-ko" />
        {lt('KO-Blockade', 'KO block')}
      </span>
      <span className="flex items-center gap-1.5">
        <span className="size-2.5 rotate-45 rounded-[2px] border border-brand bg-brand-bg" />
        {lt('Entscheidung', 'Decision')}
      </span>
      <span className="flex items-center gap-1.5">
        <span className="size-2.5 rounded-sm border border-ko bg-ko-bg" />
        {lt('Sperre', 'Lock')}
      </span>
      <span className="flex items-center gap-1.5">
        <span className="size-2.5 rounded-sm border border-brand/60 bg-surface" />
        {lt('Ausgang', 'Output')}
      </span>
    </div>
  );
}
