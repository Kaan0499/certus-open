import { t, lt } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import type { Event } from '@/types/contracts';

export type EventFilterValue = Event | 'all';

/** German labels — kept in sync with EventBadge in components/shared/StatusIndicators.tsx. */
export const EVENT_OPTIONS: ReadonlyArray<{ value: EventFilterValue; label: string }> = [
  { value: 'all', label: lt('Alle Ereignisse', 'All events') },
  { value: 'started', label: lt('Gestartet', 'Started') },
  { value: 'progress', label: lt('Fortschritt', 'Progress') },
  { value: 'decision', label: lt('Entscheidung', 'Decision') },
  { value: 'blocked', label: lt('Blockiert', 'Blocked') },
  { value: 'handoff', label: lt('Übergabe', 'Handoff') },
  { value: 'review_requested', label: lt('Prüfung angefordert', 'Review requested') },
  { value: 'review_passed', label: lt('Prüfung bestanden', 'Review passed') },
  { value: 'review_failed', label: lt('Prüfung fehlgeschlagen', 'Review failed') },
  { value: 'completed', label: lt('Abgeschlossen', 'Completed') },
  { value: 'failed', label: lt('Fehlgeschlagen', 'Failed') },
  { value: 'escalated', label: lt('Eskaliert', 'Escalated') },
  { value: 'human_override', label: lt('Menschliche Entscheidung', 'Human decision') },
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
