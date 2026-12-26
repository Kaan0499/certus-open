import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { CircleCheck } from 'lucide-react';
import { Wordmark } from '@/components/brand/Wordmark';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { t, type DeKey } from '@/lib/i18n';
import { cn } from '@/lib/utils';

const STEP_LABELS: Record<number, DeKey> = {
  1: 'onboarding.stepLabel1',
  2: 'onboarding.stepLabel2',
  3: 'onboarding.stepLabel3',
};

const STEP_CTAS: Record<number, { labelKey: DeKey; to: string }> = {
  1: { labelKey: 'onboarding.cta1', to: '/upload' },
  2: { labelKey: 'onboarding.cta2', to: '/pipeline' },
  3: { labelKey: 'onboarding.cta3', to: '/compliance' },
};

/** The forward button names the next step ("Weiter zur Freigabe", not "Weiter"). */
const STEP_NEXT: Record<1 | 2, DeKey> = {
  1: 'onboarding.next2',
  2: 'onboarding.next3',
};

const STEP_TITLES: Record<number, DeKey> = {
  1: 'onboarding.step1.title',
  2: 'onboarding.step2.title',
  3: 'onboarding.step3.title',
};

const STEP_BODIES: Record<number, DeKey> = {
  1: 'onboarding.step1.body',
  2: 'onboarding.step2.body',
  3: 'onboarding.step3.body',
};

/**
 * "Einrichtung" — first-run onboarding (standalone, outside the app shell).
 * A 3-step sequence (numbered 1–3); the numbers are honest: each step has a
 * real place in the workflow (Export → Lieferanten → Freigabe). The brand
 * accent lives only on the current-step indicator; the step CTA is the one
 * primary action per step, navigation stays quiet.
 */
export function OnboardingScreen() {
  const navigate = useNavigate();
  const [step, setStep] = useState(1);

  const cta = STEP_CTAS[step];

  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-paper px-4 py-10">
      <h1 className="sr-only">{t('onboarding.title')}</h1>
      <header className="mb-8">
        <Wordmark />
      </header>

      <Card className="w-full max-w-md border-rule bg-surface shadow-popover">
        <CardContent className="flex flex-col gap-5 px-5 py-5">
          <ol className="flex items-center gap-2" aria-label={t('onboarding.stepsAria')}>
            {([1, 2, 3] as const).map((n) => {
              const done = n < step;
              const active = n === step;
              return (
                <li key={n} className="flex min-w-0 flex-1 items-center gap-2">
                  <span
                    aria-current={active ? 'step' : undefined}
                    aria-label={
                      done
                        ? t('onboarding.stepDone').replace('{n}', String(n))
                        : t('onboarding.stepOf').replace('{n}', String(n))
                    }
                    className={cn(
                      'flex size-6 shrink-0 items-center justify-center rounded-sm border',
                      done && 'border-ok/40 bg-ok-bg text-ok',
                      active && 'border-brand bg-brand-bg text-brand',
                      !done && !active && 'border-rule bg-surface text-ink-3',
                    )}
                  >
                    {done ? (
                      <CircleCheck className="size-3.5" aria-hidden />
                    ) : (
                      <span className="tnum font-mono text-[11px]">
                        {String(n).padStart(2, '0')}
                      </span>
                    )}
                  </span>
                  <span
                    className={cn(
                      'truncate text-xs',
                      active ? 'font-medium text-ink' : done ? 'text-ink-2' : 'text-ink-3',
                    )}
                  >
                    {t(STEP_LABELS[n])}
                  </span>
                  {n < 3 && <span className="h-px min-w-2 flex-1 bg-rule" aria-hidden />}
                </li>
              );
            })}
          </ol>

          {step === 1 && (
            <p className="hairline-t pt-4 text-sm text-ink-2">{t('onboarding.intro')}</p>
          )}

          <div>
            <h2 className="font-display text-lg font-semibold text-ink">{t(STEP_TITLES[step])}</h2>
            <p className="mt-2 text-sm leading-relaxed text-ink-2">{t(STEP_BODIES[step])}</p>
          </div>

          <Button
            size="lg"
            className="w-full"
            onClick={() => navigate(cta.to)}
            data-testid={`onboarding-cta-${step}`}
          >
            {t(cta.labelKey)}
          </Button>

          <div className="flex items-center justify-between gap-3">
            {step > 1 ? (
              <Button variant="ghost" onClick={() => setStep(step - 1)}>
                {t('common.back')}
              </Button>
            ) : (
              <span aria-hidden />
            )}
            {step < 3 ? (
              <Button variant="outline" onClick={() => setStep(step + 1)}>
                {t(STEP_NEXT[step as 1 | 2])}
              </Button>
            ) : (
              <span aria-hidden />
            )}
          </div>
        </CardContent>
      </Card>

      <Link
        to="/upload"
        className="focus-ring mt-6 rounded-sm text-sm font-medium text-ink-2 underline-offset-4 hover:text-ink hover:underline"
      >
        {t('onboarding.skip')}
      </Link>
    </main>
  );
}
