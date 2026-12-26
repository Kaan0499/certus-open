/**
 * Interactive decision-flow diagram for the Preisfindung (prefill engine),
 * non-engineer wording. Content-only module — layout/wiring live here too,
 * but it is rendered inside the Anleitung (GuideScreen).
 *
 * Flow: LV-Position → Preisdatenbank → one of three paths
 * (Sofort-Abgleich | Vergleichspreise | Anfrage) → Mensch bestätigt →
 * bepreiste Position, with the learning loop back into the vault.
 */

import { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { BarChart3, Database, Inbox, Stamp, Users, Zap, type LucideIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { cn } from '@/lib/utils';

type PNodeId =
  'p-input' | 'p-vault' | 'p-fast' | 'p-stat' | 'p-rfq' | 'p-human' | 'p-done' | 'p-supplier';

interface PNode {
  id: PNodeId;
  kind: 'input' | 'step' | 'path' | 'warn' | 'decision' | 'output' | 'side';
  title: string;
  caption: string;
  detail: string[];
  io: string[];
  route?: string;
  haftung?: string;
}

const CANVAS_WIDTH = 1400;
const CANVAS_HEIGHT = 288;

const NODE_POS: Record<PNodeId, { left: number; top: number; width: number; height: number }> = {
  'p-input': { left: 40, top: 96, width: 150, height: 88 },
  'p-vault': { left: 240, top: 96, width: 140, height: 88 },
  'p-fast': { left: 480, top: 20, width: 210, height: 64 },
  'p-stat': { left: 480, top: 108, width: 210, height: 64 },
  'p-rfq': { left: 480, top: 196, width: 210, height: 64 },
  'p-human': { left: 760, top: 108, width: 64, height: 64 },
  'p-done': { left: 900, top: 96, width: 180, height: 88 },
  'p-supplier': { left: 900, top: 200, width: 180, height: 56 },
};

const ARROWS: Array<{
  from: readonly [number, number];
  to: readonly [number, number];
  dashed?: boolean;
  warn?: boolean;
}> = [
  { from: [190, 140], to: [240, 140] },
  { from: [380, 118], to: [480, 52] },
  { from: [380, 140], to: [480, 140] },
  { from: [380, 162], to: [480, 228], warn: true },
  { from: [690, 52], to: [770, 116] },
  { from: [690, 140], to: [744, 140] },
  { from: [690, 228], to: [900, 228] },
  { from: [838, 140], to: [900, 140] },
  // Lernschleife: Bestätigung/Korrektur wächst zurück in die Preisdatenbank.
  { from: [990, 184], to: [990, 268], dashed: true },
  { from: [990, 268], to: [310, 268], dashed: true },
  { from: [310, 268], to: [310, 184], dashed: true },
];

const KIND_STYLE: Record<PNode['kind'], string> = {
  input: 'border-info/60 bg-info-bg/40',
  step: 'border-rule-strong bg-surface',
  path: 'border-ok/70 bg-ok-bg',
  warn: 'border-warn/60 bg-warn-bg',
  decision: 'border-brand/70 bg-brand-bg/60',
  output: 'border-brand/60 bg-surface',
  side: 'border-dashed border-rule-strong bg-muted',
};

const NODE_ICON: Partial<Record<PNodeId, LucideIcon>> = {
  'p-input': Zap,
  'p-vault': Database,
  'p-fast': Zap,
  'p-stat': BarChart3,
  'p-rfq': Inbox,
  'p-done': Stamp,
  'p-supplier': Users,
};

const NODES: Record<PNodeId, PNode> = {
  'p-input': {
    id: 'p-input',
    kind: 'input',
    title: 'LV-Position',
    caption: 'Text · Einheit · GAEB-Code',
    detail: [
      'Eine Position aus Ihrem Leistungsverzeichnis: Text, Menge, Einheit, optional der GAEB-Code.',
      'Mit Code sucht Certus exakt; ohne Code über ähnliche Positionstexte.',
    ],
    io: ['in Position aus dem LV', 'out Suchanfrage an Ihre Preisdatenbank'],
    route: '/pricing',
  },
  'p-vault': {
    id: 'p-vault',
    kind: 'step',
    title: 'Preisdatenbank',
    caption: 'Ihre belegten Eigenpreise',
    detail: [
      'Ihre Preisbibliothek: bestätigte und korrigierte Preise aus früheren Angeboten, jeder Eintrag mit Beleg, Seite, Zeile und Datum.',
      'Certus durchsucht sie in dieser Reihenfolge: exakter Treffer (GAEB-Code), dann ähnliche Positionen, sonst nichts.',
    ],
    io: ['in eigene belegte Preise', 'out Ergebnis: exakt · ähnlich · nichts'],
    route: '/pricing',
  },
  'p-fast': {
    id: 'p-fast',
    kind: 'path',
    title: 'Sofort-Abgleich',
    caption: 'Exakter Treffer in Ihren Daten',
    detail: [
      'Der Preis steht mit gleichem GAEB-Code in Ihrer Preisdatenbank.',
      'Er kommt sofort mit Beleg: ohne KI-Aufruf, in Sekunden, ohne Kosten.',
    ],
    io: ['in exakter Treffer', 'out Preis mit Beleg, hohe Konfidenz'],
  },
  'p-stat': {
    id: 'p-stat',
    kind: 'step',
    title: 'Vergleichspreise',
    caption: 'Median + Marktkorridor',
    detail: [
      'Kein exakter Treffer, aber ähnliche Positionen: Certus nimmt den Median ihrer Preise.',
      'Der Marktkorridor zeigt, wo der Markt liegt: Die Konfidenz kommt aus der Datenlage, nicht aus Bauchgefühl.',
    ],
    io: [
      'in ähnliche Positionen (z. B. 3 Bauschutt-Preise)',
      'out Median + Marktkorridor + Konfidenz',
    ],
  },
  'p-rfq': {
    id: 'p-rfq',
    kind: 'warn',
    title: 'Anfrage statt Rateversuch',
    caption: 'Kein Treffer oder Veto',
    detail: [
      'Zwei Fälle führen hierhin: keine passenden Vergleichspreise oder ein Veto, weil eine Angabe veraltet ist (z. B. Entsorgungsklasse Z2 seit der EBV-Novelle 2023).',
      'Certus rät nicht: Es geht eine Anfrage an den Lieferanten. Ein Veto schlägt jede Konfidenz.',
    ],
    io: ['in Veto oder kein Treffer', 'out Lieferantenanfrage statt geratenem Preis'],
    haftung:
      'Veraltete Klassen bekommen keinen Preisvorschlag, der Fehler kann nicht in den Export.',
  },
  'p-human': {
    id: 'p-human',
    kind: 'decision',
    title: 'Mensch',
    caption: 'Bestätigen · Korrigieren',
    detail: [
      'Nur Sie machen einen Preis gültig: bestätigen Sie den Vorschlag oder korrigieren Sie ihn.',
      'Die ersten Nutzungen laufen immer mit Bestätigung; danach prüft Certus risikobasiert mit.',
    ],
    io: ['in Preisvorschlag mit Beleg', 'out bestätigt oder korrigiert'],
    haftung: 'Ein unbestätigter Vorschlag wird nie exportiert.',
  },
  'p-done': {
    id: 'p-done',
    kind: 'output',
    title: 'Bepreiste Position',
    caption: 'EP + Beleg, im Protokoll',
    detail: [
      'Der bestätigte Einheitspreis mit seinem Beleg, bis zur Quelle nachvollziehbar.',
      'Die Entscheidung landet im Audit-Protokoll.',
    ],
    io: ['in bestätigter Preis', 'out bepreiste Position · Audit-Protokoll'],
    route: '/pricing',
  },
  'p-supplier': {
    id: 'p-supplier',
    kind: 'side',
    title: 'Lieferantenanfrage',
    caption: 'tokenisiert, ohne Login',
    detail: [
      'Die Anfrage läuft über tokenisierte Links: Der Lieferant sieht nur die eigenen Gewerke.',
      'Seine belegte Antwort landet im Ablauf (Antworten & Belege).',
    ],
    io: ['in Anfrage (tokenisiert)', 'out belegte Lieferanten-Antwort'],
    route: '/outreach',
  },
};

const KIND_LABEL: Record<PNode['kind'], string> = {
  input: 'Eingang',
  step: 'Verarbeitung',
  path: 'Preispfad',
  warn: 'Ehrlich unklar',
  decision: 'Entscheidung',
  output: 'Ausgang',
  side: 'Seiteneingang',
};

const PATH_LABELS: Array<{ left: number; top: number; text: string; warn?: boolean }> = [
  { left: 388, top: 62, text: 'exakter Treffer' },
  { left: 392, top: 120, text: 'ähnliche Positionen' },
  { left: 384, top: 186, text: 'Veto · nichts gefunden', warn: true },
];

export function PricingFlowCard() {
  const navigate = useNavigate();
  const [selected, setSelected] = useState<PNodeId | null>(null);
  const nodeRefs = useRef<Partial<Record<PNodeId, HTMLButtonElement | null>>>({});
  const node = selected ? NODES[selected] : null;

  return (
    <Card data-testid="pricing-flow-card" className="gap-4 border-rule bg-surface py-5 shadow-card">
      <CardHeader className="gap-1.5 px-5 py-0">
        <p className="text-xs font-medium text-ink-3">Ablauf der Preisfindung</p>
        <CardTitle className="font-display text-base font-semibold text-ink">
          So kommt der Preisvorschlag zustande
        </CardTitle>
        <CardDescription className="max-w-prose text-xs leading-relaxed text-ink-2">
          Jede Position durchläuft denselben Weg, von der Eingabe bis zur bestätigten Entscheidung.
          Das Diagramm ist klickbar.
        </CardDescription>
      </CardHeader>
      <Separator />

      <CardContent className="grid gap-3 px-5 py-0">
        <div className="overflow-x-auto rounded-md border border-rule bg-surface/60 p-3">
          <div
            className="relative"
            style={{ width: CANVAS_WIDTH, height: CANVAS_HEIGHT, minWidth: CANVAS_WIDTH }}
          >
            <svg
              className="pointer-events-none absolute inset-0 h-full w-full"
              viewBox={`0 0 ${CANVAS_WIDTH} ${CANVAS_HEIGHT}`}
              aria-hidden="true"
            >
              <defs>
                <marker
                  id="pricing-arrow"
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
                  id="pricing-arrow-warn"
                  viewBox="0 0 10 10"
                  refX="9"
                  refY="5"
                  markerWidth="7"
                  markerHeight="7"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 0 L 10 5 L 0 10 z" className="fill-warn" />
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
                  markerEnd={arrow.warn ? 'url(#pricing-arrow-warn)' : 'url(#pricing-arrow)'}
                  className={cn(
                    arrow.warn
                      ? 'stroke-warn'
                      : arrow.dashed
                        ? 'stroke-rule-strong'
                        : 'stroke-ink-3',
                    arrow.dashed && 'stroke-dasharray-[4_3]',
                  )}
                />
              ))}
            </svg>

            {(Object.keys(NODE_POS) as PNodeId[]).map((id) => (
              <PNodeButton
                key={id}
                id={id}
                node={NODES[id]}
                pos={NODE_POS[id]}
                selected={selected === id}
                onSelect={setSelected}
                registerRef={(nodeId, el) => {
                  nodeRefs.current[nodeId] = el;
                }}
              />
            ))}

            {PATH_LABELS.map((label) => (
              <span
                key={label.text}
                className={cn(
                  'pointer-events-none absolute font-display text-[10px] font-semibold tracking-wide',
                  label.warn ? 'text-warn' : 'text-ink-3',
                )}
                style={{ left: label.left, top: label.top }}
              >
                {label.text}
              </span>
            ))}
            <span
              className="pointer-events-none absolute font-display text-[10px] font-semibold tracking-wide text-ink-3"
              style={{ left: 650, top: 254 }}
            >
              Bestätigung → belegtes Wissen
            </span>
            <span
              className="pointer-events-none absolute font-display text-[10px] font-semibold tracking-wide text-brand"
              style={{ left: 742, top: 176 }}
            >
              Sie entscheiden
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[10px] text-ink-3">
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-4 rounded-sm bg-ink-3" />
            Datenfluss
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-4 rounded-sm border border-dashed border-rule-strong" />
            Lernschleife
          </span>
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-sm border border-ok bg-ok-bg" />
            Preispfad
          </span>
          <span className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-sm border border-warn bg-warn-bg" />
            Anfrage statt Rateversuch
          </span>
        </div>

        {node ? (
          <div className="hairline-t grid gap-4 pt-4">
            <div className="grid gap-1.5">
              <p className="text-xs font-medium text-ink-3">{KIND_LABEL[node.kind]}</p>
              <p className="font-display text-base font-semibold text-ink">{node.title}</p>
              <p className="text-xs text-ink-2">{node.caption}</p>
            </div>
            <section className="grid gap-1.5">
              <h3 className="text-[13px] font-semibold text-ink">Was passiert hier</h3>
              {node.detail.map((paragraph) => (
                <p key={paragraph} className="text-xs leading-relaxed text-ink-2">
                  {paragraph}
                </p>
              ))}
            </section>
            <section className="grid gap-1.5">
              <h3 className="text-[13px] font-semibold text-ink">Eingaben / Ausgaben</h3>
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
              <p className="max-w-prose rounded-md bg-warn-bg px-3 py-2 text-xs leading-relaxed text-warn">
                Haftung: {node.haftung}
              </p>
            )}
            {node.route && (
              <div>
                <Button size="sm" variant="outline" onClick={() => navigate(node.route!)}>
                  Im Programm öffnen
                </Button>
              </div>
            )}
          </div>
        ) : (
          <p className="max-w-prose text-xs text-ink-3">
            Klicken Sie einen Knoten, um zu sehen, was an dieser Stelle passiert: von der Suche in
            Ihrer Preisdatenbank bis zur bestätigten Entscheidung.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function PNodeButton({
  id,
  node,
  pos,
  selected,
  onSelect,
  registerRef,
}: {
  id: PNodeId;
  node: PNode;
  pos: { left: number; top: number; width: number; height: number };
  selected: boolean;
  onSelect: (id: PNodeId) => void;
  registerRef: (id: PNodeId, el: HTMLButtonElement | null) => void;
}) {
  const isDiamond = id === 'p-human';
  const Icon = NODE_ICON[id];
  return (
    <button
      type="button"
      data-testid={`pricing-node-${id}`}
      aria-pressed={selected}
      aria-label={`${node.title}: Details anzeigen`}
      onClick={() => onSelect(id)}
      ref={(el) => registerRef(id, el)}
      className={cn(
        'absolute flex flex-col items-center justify-center gap-1 rounded-md border text-center outline-none transition duration-150 hover:ring-2 hover:ring-brand focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2',
        KIND_STYLE[node.kind],
        isDiamond && 'rotate-45',
        selected && '-translate-y-px border-brand ring-2 ring-brand',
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
            <span className="data-number text-base text-ink">✓</span>
            <span className="eyebrow text-brand">MENSCH</span>
          </>
        ) : (
          <>
            {Icon && <Icon className="size-4 shrink-0 text-ink-2" aria-hidden />}
            <span className="font-display text-[12px] leading-tight font-semibold tracking-wide text-ink">
              {node.title}
            </span>
            <span className="text-[10px] leading-snug text-ink-2">{node.caption}</span>
          </>
        )}
      </span>
    </button>
  );
}
