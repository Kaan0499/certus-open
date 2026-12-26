import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import type { Event } from '@/types/contracts';

export type EventFilterValue = Event | 'all';

/** German labels — kept in sync with EventBadge in components/shared/StatusIndicators.tsx. */
export const EVENT_OPTIONS: ReadonlyArray<{ value: EventFilterValue; label: string }> = [
  { value: 'all', label: 'Alle Ereignisse' },
  { value: 'started', label: 'Gestartet' },
  { value: 'progress', label: 'Fortschritt' },
  { value: 'decision', label: 'Entscheidung' },
  { value: 'blocked', label: 'Blockiert' },
  { value: 'handoff', label: 'Übergabe' },
  { value: 'review_requested', label: 'Prüfung angefordert' },
  { value: 'review_passed', label: 'Prüfung bestanden' },
  { value: 'review_failed', label: 'Prüfung fehlgeschlagen' },
  { value: 'completed', label: 'Abgeschlossen' },
  { value: 'failed', label: 'Fehlgeschlagen' },
  { value: 'escalated', label: 'Eskaliert' },
  { value: 'human_override', label: 'Menschliche Entscheidung' },
];

/**
 * Quick filter over the ledger events: segmented control, active = ink text
 * on surface with the rule-strong border. Never brand — the trust group
 * spends no accent.
 */
export function EventFilter({
  value,
  onChange,
}: {
  value: EventFilterValue;
  onChange: (value: EventFilterValue) => void;
}) {
  return (
    <div
      role="group"
      aria-label={t('audit.filter.eventAria')}
      className="flex flex-wrap items-center gap-1"
    >
      {EVENT_OPTIONS.map((option) => {
        const active = value === option.value;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(option.value)}
            className={cn(
              'focus-ring inline-flex h-7 items-center whitespace-nowrap rounded-md border px-2.5 text-xs font-medium transition-colors',
              active
                ? 'border-rule-strong bg-surface text-ink'
                : 'border-rule bg-surface text-ink-2 hover:text-ink',
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
