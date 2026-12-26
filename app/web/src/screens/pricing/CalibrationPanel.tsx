import { useCallback, useEffect, useRef, useState } from 'react';
import { CircleAlert, CircleCheck, Copy, Database, TriangleAlert } from 'lucide-react';
import { fetchCalibration, type CalibrationResponse } from '@/api';
import { t } from '@/lib/i18n';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { cn } from '@/lib/utils';

/**
 * D11-Kalibrierung — report-only panel (D11).
 *
 * Shows the org's observed accept/edit/flag statistics, the ADVISORY
 * recommendation for CERTUS_PRICING_THRESHOLD and the D8 confirm-count N,
 * and the constants currently in effect. The API never applies a
 * recommendation — applying is an explicit operator step via
 * scripts/calibrate_engine.py (--apply prints env exports). The
 * "Als Umgebung exportieren" button only COPIES those env lines to the
 * clipboard (with a manual-copy fallback); it never applies anything.
 */

/**
 * The env lines an operator would set to put the recommendation into effect.
 * Mirrors scripts/calibrate_engine.py::_env_exports exactly: threshold always,
 * confirm-count N only when the report carries one.
 */
function envExportLines(rec: { threshold: number; confirm_count_n: number | null }): string {
  const lines = [`CERTUS_PRICING_THRESHOLD=${String(rec.threshold)}`];
  if (rec.confirm_count_n != null) {
    lines.push(`CERTUS_PRICING_CONFIRM_N=${String(rec.confirm_count_n)}`);
  }
  return lines.join('\n');
}

/** Clipboard write with honest failure signal (fallback: show the lines). */
async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // permission denied / insecure context — caller shows the manual copy
  }
  return false;
}

/** de-AT percent ("75,0 %"); "–" when absent (never looks like 0). */
function pct(v: number | null): string {
  if (v == null) return '–';
  return `${(v * 100).toLocaleString('de-AT', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %`;
}

/** de-AT fixed decimals ("0,700"); "–" when absent. */
function num(v: number | null | undefined): string {
  if (v == null) return '–';
  return v.toLocaleString('de-AT', { minimumFractionDigits: 3, maximumFractionDigits: 3 });
}

function fixed(v: number, digits: number): string {
  return v.toLocaleString('de-AT', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

/** Status chip vocabulary: tint + icon + German label (never color alone). */
function statusChip(status: string): {
  cls: string;
  Icon: typeof CircleCheck | null;
  label: string;
} {
  switch (status) {
    case 'ok':
      return {
        cls: 'bg-ok-bg text-ok',
        Icon: CircleCheck,
        label: t('pricing.calibration.status.ok'),
      };
    case 'stale':
      return {
        cls: 'bg-warn-bg text-warn',
        Icon: TriangleAlert,
        label: t('pricing.calibration.status.stale'),
      };
    case 'insufficient_data':
      return {
        cls: 'bg-info-bg text-info',
        Icon: CircleAlert,
        label: t('pricing.calibration.status.insufficient_data'),
      };
    case 'no_data':
      return {
        cls: 'bg-info-bg text-info',
        Icon: Database,
        label: t('pricing.calibration.status.no_data'),
      };
    default:
      return { cls: '', Icon: null, label: status };
  }
}

function StatusChip({ status }: { status: string }) {
  const chip = statusChip(status);
  if (!chip.Icon) {
    return (
      <span className="rounded-sm border border-rule px-1.5 py-0 font-mono text-[10px] text-ink-2">
        {chip.label}
      </span>
    );
  }
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-0 text-[10px] font-medium',
        chip.cls,
      )}
    >
      <chip.Icon className="size-3 shrink-0" aria-hidden />
      {chip.label}
    </span>
  );
}

/** Loading skeleton matching the final hairline metric rows (no spinner). */
function CalibrationSkeleton() {
  return (
    <div className="grid gap-0" aria-busy="true" data-testid="calibration-skeleton">
      {[112, 88, 72, 56].map((w, i) => (
        <div key={i} className="flex items-center justify-between gap-3 py-2">
          <div className="h-3 animate-pulse rounded-sm bg-muted" style={{ width: `${w}px` }} />
          <div className="h-3 w-12 animate-pulse rounded-sm bg-muted" />
        </div>
      ))}
    </div>
  );
}

export function CalibrationPanel() {
  const [report, setReport] = useState<CalibrationResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [copied, setCopied] = useState(false);
  const [showManualCopy, setShowManualCopy] = useState(false);
  const copiedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (copiedTimer.current) clearTimeout(copiedTimer.current);
    },
    [],
  );

  const load = useCallback(
    () =>
      fetchCalibration()
        .then((r) => {
          setReport(r);
          setFailed(false);
        })
        .catch(() => {
          setFailed(true);
        }),
    [],
  );

  useEffect(() => {
    void load();
  }, [load, attempt]);

  const onExportEnv = async () => {
    if (!rec) return;
    if (copiedTimer.current) clearTimeout(copiedTimer.current);
    const ok = await copyToClipboard(envExportLines(rec));
    if (ok) {
      setShowManualCopy(false);
      setCopied(true);
      copiedTimer.current = setTimeout(() => setCopied(false), 2000);
    } else {
      setCopied(false);
      setShowManualCopy(true);
    }
  };

  const rec = report?.recommendation ?? null;
  const constants = report?.constants_in_effect;
  const drift =
    rec != null && constants != null
      ? rec.threshold !== constants.threshold || rec.confirm_count_n !== constants.confirm_count_n
      : false;

  const metrics: Array<{ label: string; value: string }> = report
    ? [
        {
          label: t('pricing.calibration.suggestions'),
          value: String(report.stats.total_suggestions),
        },
        { label: t('pricing.calibration.acceptRate'), value: pct(report.stats.accept_rate) },
        { label: t('pricing.calibration.editRate'), value: pct(report.stats.edit_rate) },
        { label: t('pricing.calibration.flagRate'), value: pct(report.stats.flag_rate) },
      ]
    : [];

  return (
    <Card className="border-rule bg-surface">
      <CardHeader className="gap-1 px-4 py-3">
        <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold tracking-wide text-ink">
          {t('pricing.calibration.title')}
          {report && <StatusChip status={report.status} />}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">
          {t('pricing.calibration.desc')}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2 px-4 pb-4">
        {failed && (
          <Alert variant="destructive">
            <AlertDescription>
              {t('pricing.calibration.error')}{' '}
              <Button variant="outline" size="sm" onClick={() => setAttempt((a) => a + 1)}>
                {t('pricing.calibration.retry')}
              </Button>
            </AlertDescription>
          </Alert>
        )}

        {!report && !failed && <CalibrationSkeleton />}

        {report && (
          <>
            <dl className="divide-y divide-rule">
              {metrics.map((m) => (
                <div key={m.label} className="flex items-center justify-between gap-3 py-1.5">
                  <dt className="text-[12px] text-ink-2">{m.label}</dt>
                  <dd className="data-number text-ink">{m.value}</dd>
                </div>
              ))}
            </dl>

            {rec && (
              <div className="grid gap-1 rounded-md border border-rule bg-background p-2 text-xs">
                <p className="font-medium text-ink">{t('pricing.calibration.recommendation')}</p>
                <p className="text-ink-2">
                  {t('pricing.calibration.threshold')}:{' '}
                  <span className="font-mono">{fixed(rec.threshold, 2)}</span>
                  {constants && (
                    <span
                      className={cn(
                        'ml-2 text-[11px] font-mono',
                        drift ? 'text-warn' : 'text-ink-3',
                      )}
                    >
                      ({t('pricing.calibration.inEffect')}: {fixed(constants.threshold, 2)})
                    </span>
                  )}
                </p>
                <p className="text-ink-2">
                  {t('pricing.calibration.confirmCount')}:{' '}
                  <span className="font-mono">{rec.confirm_count_n}</span>
                  {constants && (
                    <span
                      className={cn(
                        'ml-2 text-[11px] font-mono',
                        drift ? 'text-warn' : 'text-ink-3',
                      )}
                    >
                      ({t('pricing.calibration.inEffect')}: {constants.confirm_count_n})
                    </span>
                  )}
                </p>
                {rec.rationale && <p className="text-[11px] italic text-ink-2">{rec.rationale}</p>}
                <p className="text-[11px] text-ink-3">
                  {t('pricing.calibration.reportOnly')}{' '}
                  <code className="font-mono">scripts/calibrate_engine.py --apply</code>
                </p>
                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  <Button variant="outline" size="sm" onClick={() => void onExportEnv()}>
                    {copied ? (
                      <CircleCheck className="size-3.5" aria-hidden />
                    ) : (
                      <Copy className="size-3.5" aria-hidden />
                    )}
                    {copied
                      ? t('pricing.calibration.exportEnv.copied')
                      : t('pricing.calibration.exportEnv.button')}
                  </Button>
                  <span className="text-[11px] text-ink-3" aria-live="polite">
                    {t('pricing.calibration.exportEnv.hint')}
                  </span>
                </div>
                {showManualCopy && (
                  <div className="grid gap-1">
                    <p className="text-[11px] text-warn">
                      {t('pricing.calibration.exportEnv.copyFailed')}
                    </p>
                    <pre
                      data-testid="calibration-env-lines"
                      className="overflow-x-auto rounded-sm border border-rule bg-background px-2 py-1.5 font-mono text-[11px] text-ink"
                    >
                      {envExportLines(rec)}
                    </pre>
                  </div>
                )}
              </div>
            )}

            {constants && (
              <p className="text-[11px] text-ink-3">
                {t('pricing.calibration.weights')}:{' '}
                <span className="font-mono">
                  w_sim={num(constants.w_sim)} · w_recency={num(constants.w_recency)}
                </span>
              </p>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
