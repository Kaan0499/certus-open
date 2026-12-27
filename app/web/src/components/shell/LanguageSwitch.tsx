import { getLocale, lt, setLocale } from '@/lib/i18n';
import { cn } from '@/lib/utils';

const OPTIONS = [
  { value: 'de', label: 'Deutsch' },
  { value: 'en', label: 'English' },
] as const;

/** German/English switch. The page reloads, because labels are read once at load. */
export function LanguageSwitch({ className }: { className?: string }) {
  const active = getLocale();
  return (
    <div
      role="group"
      aria-label={lt('Sprache', 'Language')}
      className={cn('flex items-center gap-1', className)}
    >
      {OPTIONS.map(({ value, label }) => (
        <button
          key={value}
          type="button"
          lang={value}
          aria-pressed={active === value}
          onClick={() => {
            if (active === value) return;
            setLocale(value);
            window.location.reload();
          }}
          className={cn(
            'focus-ring rounded-sm px-2 py-1 text-xs transition-colors',
            active === value ? 'bg-muted font-medium text-ink' : 'text-ink-2 hover:text-ink',
          )}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
