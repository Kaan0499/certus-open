import { Info } from 'lucide-react';
import { useDemoMode } from '@/hooks/useDemoMode';
import { cn } from '@/lib/utils';

/**
 * Persistent demo-mode banner. Shown only when the backend reports
 * ``demo_mode`` (CERTUS_DEMO_MODE=1). German-first, quiet, dismissible-less:
 * it is meant to stay visible so no one mistakes a demo tenant for production.
 *
 * The string is hardcoded German, matching the guide content pattern
 * (screens/guide/guideData.ts) rather than the i18n freeze table, because this
 * is demo-only chrome and must never ship to production UI by accident.
 */
export function DemoBanner() {
  const { demo } = useDemoMode();

  if (!demo) return null;

  return (
    <div
      role="status"
      data-testid="demo-banner"
      className={cn(
        'flex items-center justify-center gap-2 border-b border-brand/30 bg-brand/5',
        'px-4 py-1.5 text-xs font-medium text-brand',
      )}
    >
      <Info className="h-3.5 w-3.5 shrink-0" aria-hidden />
      <span>Demo-Modus — keine echten Angebote oder Ausschreibungen</span>
    </div>
  );
}
