import { Badge } from '@/components/ui/badge';
import { Progress } from '@/components/ui/progress';
import { cn } from '@/lib/utils';
import { formatConfidence } from '@/lib/format';
import { t } from '@/lib/i18n';
import { REVIEW_CONFIDENCE_THRESHOLD, type Event, type Severity } from '@/types/contracts';

const severityVariant: Record<Severity, 'destructive' | 'warning' | 'outline'> = {
  KO: 'destructive',
  WARNING: 'warning',
  INFO: 'outline',
};

export function SeverityBadge({ severity, className }: { severity: Severity; className?: string }) {
  return (
    <Badge variant={severityVariant[severity]} className={className}>
      {t(`severity.${severity}`)}
    </Badge>
  );
}

const eventVariant: Record<
  Event,
  'default' | 'secondary' | 'destructive' | 'outline' | 'warning' | 'success'
> = {
  started: 'outline',
  progress: 'secondary',
  decision: 'secondary',
  blocked: 'destructive',
  handoff: 'outline',
  review_requested: 'outline',
  review_passed: 'success',
  review_failed: 'destructive',
  completed: 'success',
  failed: 'destructive',
  escalated: 'destructive',
  human_override: 'warning',
};

const eventLabel: Record<Event, string> = {
  started: 'Gestartet',
  progress: 'Fortschritt',
  decision: 'Entscheidung',
  blocked: 'Blockiert',
  handoff: 'Übergabe',
  review_requested: 'Prüfung angefordert',
  review_passed: 'Prüfung bestanden',
  review_failed: 'Prüfung fehlgeschlagen',
  completed: 'Abgeschlossen',
  failed: 'Fehlgeschlagen',
  escalated: 'Eskaliert',
  human_override: 'Menschliche Entscheidung',
};

export function EventBadge({ event }: { event: Event }) {
  return <Badge variant={eventVariant[event]}>{eventLabel[event]}</Badge>;
}

export function ConfidenceCell({
  value,
  className,
  showBar = true,
}: {
  value: number;
  className?: string;
  showBar?: boolean;
}) {
  const low = value < REVIEW_CONFIDENCE_THRESHOLD;
  return (
    <div className={cn('flex w-24 flex-col gap-1', className)}>
      <span className={cn('data-number', low ? 'font-medium text-warn' : 'text-ink-2')}>
        {formatConfidence(value)}
      </span>
      {showBar && (
        <Progress
          value={value * 100}
          tone={low ? 'warning' : 'default'}
          aria-label={`${t('confidence.label')} ${formatConfidence(value)}`}
        />
      )}
    </div>
  );
}
