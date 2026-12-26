import { Link } from 'react-router-dom';
import { AlertTriangle } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-styles';
import { Card, CardContent } from '@/components/ui/card';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
export { SkeletonRows } from '@/components/shared/SkeletonRows';

/**
 * Shared presentational parts for the Review + Preisspiegel screens
 * (owned by the review/preisspiegel area): loading skeletons, the German
 * error banner and the empty state with an action.
 */

/** German error banner with the raw detail in mono (interface voice).
 *  Retry is optional: screens with a retry affordance pass onRetry. */
export function ErrorBanner({
  message,
  detail,
  onRetry,
  retryLabel,
}: {
  message: string;
  detail: string | null;
  onRetry?: () => void;
  retryLabel?: string;
}) {
  return (
    <Alert variant="destructive">
      <AlertTriangle className="size-4" aria-hidden />
      <AlertTitle>{message}</AlertTitle>
      {detail && (
        <AlertDescription className="font-mono text-[12px] break-all">{detail}</AlertDescription>
      )}
      {onRetry && (
        <AlertDescription className="mt-2">
          <Button variant="outline" size="sm" onClick={onRetry}>
            {retryLabel ?? t('common.retry')}
          </Button>
        </AlertDescription>
      )}
    </Alert>
  );
}

/** Empty state: invitation to act, in German, with the next action as a
 *  button (button for handlers, Link rendered as the same button for routes). */
export function EmptyState({
  title,
  hint,
  actionLabel,
  onAction,
  to,
}: {
  title: string;
  hint?: string;
  actionLabel?: string;
  onAction?: () => void;
  to?: string;
}) {
  const action = actionLabel ? (
    to ? (
      <Link
        to={to}
        className={buttonVariants({ variant: 'outline', size: 'sm', className: 'mt-2' })}
      >
        {actionLabel}
      </Link>
    ) : (
      <Button variant="outline" size="sm" className="mt-2" onClick={onAction}>
        {actionLabel}
      </Button>
    )
  ) : null;

  return (
    <Card className="mx-auto w-full max-w-xl">
      <CardContent className="grid justify-items-center gap-2 py-14 text-center">
        <p className="font-display text-lg font-semibold tracking-wide">{title}</p>
        {hint && <p className="text-sm text-ink-2">{hint}</p>}
        {action}
      </CardContent>
    </Card>
  );
}

/* Column profile of the position ledger skeleton: same columns, same
 * alignment as PositionRow (cell height must not jump on load). */
const LEDGER_SKELETON_COLS: { w: string; right?: boolean }[] = [
  { w: 'w-14' }, // Status chip
  { w: 'w-28' }, // Position
  { w: 'w-full max-w-72' }, // Kurztext (grow)
  { w: 'w-16', right: true }, // Menge
  { w: 'w-10' }, // Einheit
  { w: 'w-20', right: true }, // EP
  { w: 'w-24', right: true }, // Positionspreis
  { w: 'w-24' }, // Herkunft
  { w: 'w-32' }, // Lieferant
  { w: 'w-24' }, // Beleg
];

/** Skeleton rows matching the position ledger's row shape (no spinner):
 *  the real header renders above; only the body pulses. */
export function PositionSkeletonRows({ rows = 8 }: { rows?: number }) {
  return (
    <>
      {Array.from({ length: rows }, (_, r) => (
        <tr key={r} className="border-b border-rule">
          {LEDGER_SKELETON_COLS.map((col, c) => (
            <td key={c} className={cn('px-2 py-1.5', col.right && 'text-right')}>
              <div
                className={cn(
                  'h-3 animate-pulse rounded-sm bg-muted',
                  col.w,
                  col.right && 'ml-auto',
                )}
              />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}
