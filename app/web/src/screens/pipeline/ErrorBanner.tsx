import { TriangleAlert } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { t } from '@/lib/i18n';

export type BannerMessage = { message: string | null; detail?: string | null };

interface ErrorBannerProps {
  message: string | null;
  detail?: string | null;
  /** Optional recovery action, rendered as an outline button below the detail. */
  onRetry?: () => void;
}

/**
 * German error banner: plain-language message + backend detail verbatim
 * (mono, so the message stays precise). Rendered from the pipeline context
 * (`error`/`errorDetail`, pre-formatted by the context) or from local
 * validation results. Retry is optional for screens with a recovery path.
 */
export function ErrorBanner({ message, detail, onRetry }: ErrorBannerProps) {
  if (!message) return null;
  return (
    <Alert variant="destructive">
      <TriangleAlert className="size-4" aria-hidden />
      <AlertTitle>{t('common.error')}</AlertTitle>
      <AlertDescription className="grid gap-1.5">
        <span>{message}</span>
        {detail && <span className="font-mono text-xs break-all text-ink-2">{detail}</span>}
      </AlertDescription>
      {onRetry && (
        <AlertDescription className="mt-2">
          <Button variant="outline" size="sm" onClick={onRetry}>
            {t('common.retry')}
          </Button>
        </AlertDescription>
      )}
    </Alert>
  );
}
