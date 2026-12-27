import { useEffect, useState } from 'react';
import { BookOpen, FileSearch, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ApiError, fetchLedger } from '@/api';
import { useBeleg } from '@/state/BelegContext';
import { EventBadge } from '@/components/shared/StatusIndicators';
import { formatEur, formatTs } from '@/lib/format';
import { cn } from '@/lib/utils';
import type { LedgerEntry } from '@/types/contracts';
import { lt } from '@/lib/i18n';

interface ContextPanelProps {
  className?: string;
}

/**
 * Right-hand context panel: shows the selected Beleg (proof/citation) or, as
 * a fallback, the latest audit entries — the visible audit trail.
 */
export function ContextPanel({ className }: ContextPanelProps) {
  const { selection, selectBeleg } = useBeleg();
  const [ledger, setLedger] = useState<LedgerEntry[]>([]);
  const [failed, setFailed] = useState(false);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    fetchLedger()
      .then((entries) => {
        if (alive) setLedger(entries.slice(-8).reverse());
      })
      .catch((err: unknown) => {
        if (!alive) return;
        // 404 = the ledger file does not exist yet: no entries — honest empty state.
        if (err instanceof ApiError && err.status === 404) {
          setLedger([]);
          return;
        }
        setFailed(true);
        setErrorDetail(err instanceof Error && err.message ? err.message : null);
      });
    return () => {
      alive = false;
    };
  }, [attempt]);

  // Nothing to show yet: leave the space to the screen instead of an empty column.
  if (!selection && !failed && ledger.length === 0) return null;

  return (
    <aside
      aria-label={lt('Beleg und Prüfprotokoll', 'Evidence and audit log')}
      className={cn('flex min-h-0 flex-col border-l border-rule bg-surface', className)}
    >
      {selection ? (
        <div className="grid gap-3 p-3" data-testid="beleg-panel">
          <div className="flex items-center gap-2">
            <FileSearch className="size-3.5 text-ink-3" aria-hidden />
            <span className="eyebrow">{lt('Beleg', 'Evidence')}</span>
            <Button
              variant="ghost"
              size="icon"
              className="ml-auto size-6"
              onClick={() => selectBeleg(null)}
              aria-label={lt('Beleg schließen', 'Close evidence')}
            >
              <X className="size-3.5" aria-hidden />
            </Button>
          </div>

          <dl className="grid gap-2 text-[12px]">
            <div className="grid gap-0.5">
              <dt className="text-[10px] tracking-wide text-ink-3 uppercase">
                {lt('Quelle', 'Source')}
              </dt>
              <dd className="break-all font-mono text-ink">
                {selection.citation.source_document_id}
              </dd>
            </div>
            {(selection.citation.page != null || selection.citation.clause) && (
              <div className="grid gap-0.5">
                <dt className="text-[10px] tracking-wide text-ink-3 uppercase">
                  {lt('Fundstelle', 'Location')}
                </dt>
                <dd className="font-mono text-ink">
                  {selection.citation.page != null &&
                    `${lt('S.', 'p.')} ${selection.citation.page}`}
                  {selection.citation.page != null && selection.citation.clause && ' · '}
                  {selection.citation.clause}
                </dd>
              </div>
            )}
            {selection.citation.snippet && (
              <div className="grid gap-0.5">
                <dt className="text-[10px] tracking-wide text-ink-3 uppercase">
                  {lt('Auszug', 'Excerpt')}
                </dt>
                <dd className="max-h-40 overflow-y-auto rounded-sm border border-rule bg-paper p-2 text-ink">
                  {selection.citation.snippet}
                </dd>
              </div>
            )}
            {selection.meta.position && (
              <div className="grid gap-0.5">
                <dt className="text-[10px] tracking-wide text-ink-3 uppercase">Position</dt>
                <dd className="font-mono text-ink">{selection.meta.position}</dd>
              </div>
            )}
            {selection.meta.supplier && (
              <div className="grid gap-0.5">
                <dt className="text-[10px] tracking-wide text-ink-3 uppercase">
                  {lt('Lieferant', 'Supplier')}
                </dt>
                <dd className="text-ink">{selection.meta.supplier}</dd>
              </div>
            )}
            {selection.meta.price != null && (
              <div className="grid gap-0.5">
                <dt className="text-[10px] tracking-wide text-ink-3 uppercase">
                  {lt('Einheitspreis', 'Unit price')}
                </dt>
                <dd className="data-number text-ink">{formatEur(selection.meta.price)}</dd>
              </div>
            )}
            {selection.meta.confidence != null && (
              <div className="grid gap-0.5">
                <dt className="text-[10px] tracking-wide text-ink-3 uppercase">
                  {lt('Konfidenz', 'Confidence')}
                </dt>
                <dd className="data-number text-ink">
                  {Math.round(selection.meta.confidence * 100)}%
                </dd>
              </div>
            )}
          </dl>
        </div>
      ) : (
        <div className="grid gap-2 p-3" data-testid="audit-mini">
          <div className="flex items-center gap-2">
            <BookOpen className="size-3.5 text-ink-3" aria-hidden />
            <span className="eyebrow">{lt('Prüfprotokoll', 'Audit log')}</span>
          </div>
          {failed ? (
            <div className="grid gap-1.5" role="alert">
              <p className="text-[11px] text-ko">
                {lt('Belege konnten nicht geladen werden.', 'The evidence could not be loaded.')}
              </p>
              {errorDetail && (
                <p className="break-all font-mono text-[10px] text-ink-3">{errorDetail}</p>
              )}
              <button
                type="button"
                onClick={() => {
                  // Retry is the only re-trigger: reset the error here (not in
                  // the effect — keeps the effect body setState-free).
                  setFailed(false);
                  setErrorDetail(null);
                  setAttempt((a) => a + 1);
                }}
                className="w-fit rounded-sm text-[11px] font-medium text-brand hover:underline focus-ring"
              >
                {lt('Erneut versuchen', 'Try again')}
              </button>
            </div>
          ) : null}
          <ol className="grid gap-2">
            {ledger.map((e) => (
              <li key={e.id} className="grid gap-0.5 rounded-sm border border-rule bg-paper p-2">
                <div className="flex items-center gap-1.5">
                  <EventBadge event={e.event} />
                  <span className="ml-auto text-[10px] whitespace-nowrap text-ink-3 tabular-nums">
                    {formatTs(e.ts)}
                  </span>
                </div>
                <p className="line-clamp-2 text-[11px] text-ink">{e.summary}</p>
                <p className="font-mono text-[10px] text-ink-3">{e.agent_id}</p>
              </li>
            ))}
          </ol>
        </div>
      )}
    </aside>
  );
}
