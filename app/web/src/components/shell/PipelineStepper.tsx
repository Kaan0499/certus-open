import { Fragment, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { CircleCheck, CircleX, Sparkles } from 'lucide-react';
import { PIPELINE_STEPS, stepState, type StageValue } from '@/lib/pipeline';
import { t, lt } from '@/lib/i18n';
import { cn } from '@/lib/utils';

interface PipelineStepperProps {
  stage: StageValue | string | null;
  halted: boolean;
  exportBlocked: boolean;
}

/**
 * The eight stages of the tender pipeline as a guided flow strip on surface.
 * Order is information: this is a real sequence the user watches, so numbered
 * steps are truthful. Done steps recede behind an ok-green check, the running
 * step carries the brand accent with a pulsing dot (reduced-motion is capped
 * globally), a halted step reads as a ko chip with the failure reason.
 */
export function PipelineStepper({ stage, halted, exportBlocked }: PipelineStepperProps) {
  const steps = useMemo(() => {
    if (!stage || stage === 'created') return null;
    return PIPELINE_STEPS.map((s, i) => ({
      ...s,
      i,
      state: stepState(stage as StageValue, exportBlocked, i),
    }));
  }, [stage, halted, exportBlocked]);

  if (!steps) return null;

  const currentIndex = steps.find((s) => s.state === 'current' || s.state === 'failed')?.i ?? -1;

  return (
    <nav
      aria-label={lt('Ablauf der Angebotsverarbeitung', 'Tender workflow')}
      className="hairline-b bg-surface"
    >
      <div
        data-testid="pipeline-stepper"
        role="list"
        className="flex items-stretch gap-0 overflow-x-auto px-4 lg:px-6"
      >
        {steps.map((step) => {
          const isCurrent = step.state === 'current';
          const isFailed = step.state === 'failed';
          const isDone = step.state === 'done';
          const isLast = step.i === steps.length - 1;
          return (
            <Fragment key={step.id}>
              <div
                role="listitem"
                aria-current={isCurrent || isFailed ? 'step' : undefined}
                className="relative flex min-w-24 flex-1 flex-col py-2 pr-3 lg:min-w-0"
                title={step.description}
              >
                {!isLast && <span aria-hidden className="absolute inset-x-0 top-5 h-px bg-rule" />}
                {isFailed ? (
                  <span className="relative inline-flex w-fit items-center gap-1.5 rounded-sm bg-ko-bg px-1.5 py-1 text-xs font-medium text-ko">
                    <CircleX className="size-3.5 shrink-0" aria-hidden />
                    <span className="whitespace-nowrap">{step.label}</span>
                    {halted && (
                      <span className="hidden whitespace-nowrap md:inline">
                        · {exportBlocked ? t('gate.locked') : t('export.errorNote')}
                      </span>
                    )}
                  </span>
                ) : (
                  <>
                    <span
                      className={cn(
                        'relative flex size-6 shrink-0 items-center justify-center rounded-sm border font-mono text-[11px]',
                        isDone && 'border-ok/40 bg-ok-bg text-ok',
                        isCurrent && 'border-brand bg-brand-bg text-brand',
                        step.state === 'pending' && 'border-rule bg-surface text-ink-3',
                      )}
                    >
                      {isDone ? (
                        <CircleCheck className="size-3.5" aria-hidden />
                      ) : (
                        String(step.i + 1).padStart(2, '0')
                      )}
                    </span>
                    <span
                      className={cn(
                        'mt-1 flex min-w-0 items-center gap-1.5 text-xs whitespace-nowrap',
                        isCurrent ? 'font-medium text-brand' : 'text-ink-3',
                      )}
                    >
                      {step.label}
                      {isCurrent && (
                        <span
                          data-testid={`step-running-${step.id}`}
                          aria-hidden
                          className="size-1.5 shrink-0 animate-[pulse-dot_1.6s_ease-in-out_infinite] rounded-full bg-brand"
                        />
                      )}
                    </span>
                  </>
                )}
              </div>
              {step.id === 'match' && <StepperPricingNode />}
            </Fragment>
          );
        })}
        <span className="sr-only">
          {currentIndex >= 0
            ? `${lt('Aktueller Schritt', 'Current step')}: ${steps[currentIndex].label}`
            : lt('Kein Schritt aktiv', 'No active step')}
        </span>
      </div>
    </nav>
  );
}

/**
 * The Preisfindung engine as a visible affordance in the stepper: a
 * dashed-border node (echoing the guide's side nodes, e.g. the Preisdatenbank)
 * between "Zuordnen" and "Anfragen". It is NOT a numbered pipeline step: the
 * backend has no stage between 'matched' and 'dispatched', so it stays outside
 * PIPELINE_STEPS/stepState and cannot shift the stage driver.
 */
function StepperPricingNode() {
  const navigate = useNavigate();
  return (
    <div role="listitem" className="flex shrink-0 items-center py-2 pr-4 pl-1">
      <button
        type="button"
        onClick={() => navigate('/pricing')}
        title={lt('Preisfindung-Engine öffnen', 'Open price finding')}
        aria-label={lt('Preisfindung-Engine öffnen', 'Open price finding')}
        data-testid="stepper-pricing-node"
        className="focus-ring flex items-center gap-1.5 rounded-sm border border-dashed border-rule-strong bg-muted px-2 py-1.5 font-display text-xs font-medium tracking-wide whitespace-nowrap text-ink-2 transition-colors hover:bg-accent hover:text-ink"
      >
        <Sparkles className="size-3.5 shrink-0" aria-hidden />
        <span>{t('nav.pricing')}</span>
      </button>
    </div>
  );
}
