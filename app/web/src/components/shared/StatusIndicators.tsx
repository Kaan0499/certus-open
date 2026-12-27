import { Badge } from '@/components/ui/badge';
import { Progress } from '@/components/ui/progress';
import { cn } from '@/lib/utils';
import { formatConfidence } from '@/lib/format';
import { t, lt } from '@/lib/i18n';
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
  started: lt('Gestartet', 'Started'),
  progress: lt('Fortschritt', 'Progress'),
  decision: lt('Entscheidung', 'Decision'),
  blocked: lt('Blockiert', 'Blocked'),
  handoff: lt('Übergabe', 'Handoff'),
  review_requested: lt('Prüfung angefordert', 'Review requested'),
  review_passed: lt('Prüfung bestanden', 'Review passed'),
  review_failed: lt('Prüfung fehlgeschlagen', 'Review failed'),
  completed: lt('Abgeschlossen', 'Completed'),
  failed: lt('Fehlgeschlagen', 'Failed'),
  escalated: lt('Eskaliert', 'Escalated'),
  human_override: lt('Menschliche Entscheidung', 'Human decision'),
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
