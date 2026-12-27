import { useMemo } from 'react';
import { FolderTree } from 'lucide-react';
import { buildHierarchy, type LvNode, type NodeStatus } from '@/lib/hierarchy';
import { usePipeline } from '@/state/PipelineContext';
import { cn } from '@/lib/utils';
import type { Violation } from '@/types/contracts';
import { lt } from '@/lib/i18n';

const STATUS_STYLE: Record<NodeStatus, { dot: string; label: string }> = {
  ko: { dot: 'bg-ko', label: lt('KO-Verletzung', 'Blocking issue') },
  warn: { dot: 'bg-warn', label: lt('Prüfen', 'To check') },
  ok: { dot: 'bg-ok', label: lt('In Ordnung', 'OK') },
  none: { dot: 'bg-ink-3/40', label: '—' },
};

/** Short German status label conveyed to assistive tech per dot. */
const STATUS_A11Y: Record<NodeStatus, string> = {
  ko: 'KO',
  warn: lt('Warnung', 'Warning'),
  ok: 'OK',
  none: lt('Hinweis', 'Note'),
};

interface LvRailProps {
  violations: Violation[];
  className?: string;
}

/**
 * The LV rail: the parsed tender hierarchy as navigation. The dots encode
 * the health of everything below each group (KO red, warn amber, ok green).
 * This is structure as status — not decoration.
 */
export function LvRail({ violations, className }: LvRailProps) {
  const { pricedLv } = usePipeline();

  const tree = useMemo(() => {
    if (!pricedLv) return null;
    return buildHierarchy(pricedLv.positions, violations);
  }, [pricedLv, violations]);

  return (
    <aside
      data-testid="lv-rail"
      aria-label={lt('Leistungsverzeichnis', 'Bill of quantities')}
      className={cn('flex min-h-0 flex-col border-r border-rule bg-surface', className)}
    >
      <div className="flex items-center gap-2 px-3 pt-4 pb-2">
        <FolderTree className="size-3.5 text-ink-3" aria-hidden />
        <span className="eyebrow">{lt('Leistungsverzeichnis', 'Bill of quantities')}</span>
      </div>
      {!tree && (
        <p className="px-3 py-2 text-[11px] leading-snug text-ink-3">
          {lt(
            'Die Struktur erscheint, sobald das Angebot verarbeitet ist.',
            'The structure appears once the tender is processed.',
          )}
        </p>
      )}
      <nav className="min-h-0 flex-1 overflow-y-auto px-1.5 pb-4">
        {tree?.map((node) => (
          <NodeRow key={node.code} node={node} depth={0} />
        ))}
      </nav>
    </aside>
  );
}

function NodeRow({ node, depth }: { node: LvNode; depth: number }) {
  return (
    <div>
      <div
        className="group flex cursor-default items-center gap-1.5 rounded-sm px-2 py-1 hover:bg-accent"
        style={{ paddingLeft: 8 + depth * 14 }}
        title={
          node.status !== 'none'
            ? `${node.code} — ${STATUS_STYLE[node.status].label}, ${node.count} ${lt('Positionen', 'positions')}`
            : `${node.code} — ${node.count} ${lt('Positionen', 'positions')}`
        }
      >
        <span
          role="img"
          aria-label={STATUS_A11Y[node.status]}
          className={cn('size-1.5 shrink-0 rounded-sm', STATUS_STYLE[node.status].dot)}
        />
        <span className="sr-only">
          {node.status !== 'none'
            ? STATUS_STYLE[node.status].label
            : lt('Keine Verletzungen', 'No issues')}
        </span>
        <span className="truncate font-mono text-[11px] text-ink-3">{node.code}</span>
        <span className="ml-auto shrink-0 font-mono text-[10px] text-ink-3">{node.count}</span>
      </div>
      {node.children.length > 0 && depth < 2 && (
        <div>
          {node.children.map((c) => (
            <NodeRow key={c.code} node={c} depth={depth + 1} />
          ))}
        </div>
      )}
    </div>
  );
}
