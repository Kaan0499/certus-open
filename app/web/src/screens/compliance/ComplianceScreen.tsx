import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import {
  BadgeCheck,
  Check,
  CircleAlert,
  CircleX,
  Download,
  Info,
  ShieldAlert,
  ShieldCheck,
  TriangleAlert,
} from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-styles';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { StampGate } from '@/components/gate/StampGate';
import { CitationDisplay } from '@/components/shared/CitationDisplay';
import { EmptyState, ErrorBanner } from '@/screens/review/ReviewShared';
import { usePipeline } from '@/state/PipelineContext';
import { useBeleg, type BelegSelection } from '@/state/BelegContext';
import {
  acknowledgeViolation,
  ApiError,
  exportTenderGaeb,
  fetchFeatures,
  type QuotaErrorBody,
} from '@/api';
import {
  koViolations,
  reportSummary,
  violationsBySeverity,
  type Severity,
  type Violation,
} from '@/types/contracts';
import { pricedLvTotals } from '@/lib/pricing';
import { formatCount } from '@/screens/pipeline/format';
import { formatStampDate, formatTs, plural } from '@/lib/format';
import { t, germanError, type DeKey } from '@/lib/i18n';

const UNDO_WINDOW_MS = 5000;
const LOCAL_ACKS_STORAGE_KEY = 'certus.compliance.localAcks';

export function ComplianceScreen() {
  const {
    tender,
    report,
    pricedLv,
    review,
    halted,
    blocked,
    approvedBy,
    approvedAt,
    approve,
    exportOnlv,
    working,
    loading,
    error,
    errorDetail,
    refresh,
  } = usePipeline();
  const { selectBeleg } = useBeleg();

  const [localAcknowledged, setLocalAcknowledged] = useState<Set<string>>(new Set());
  const [ackError, setAckError] = useState<{ id: string; message: string } | null>(null);
  const [ackWorking, setAckWorking] = useState<string | null>(null);
  const [undoableAck, setUndoableAck] = useState<string | null>(null);
  const undoTimerRef = useRef<number | null>(null);
  const [localApproval, setLocalApproval] = useState<{ by: string; at: string } | null>(null);
  const [localRevoked, setLocalRevoked] = useState(false);
  const [exportState, setExportState] = useState<'idle' | 'running' | 'done' | 'failed'>('idle');
  const [exportQuota, setExportQuota] = useState<QuotaErrorBody | null>(null);

  // GAEB (DA86) export: a secondary, quiet affordance beside the .ONLV path.
  // gaebFlagOn tracks GET /features: null = unknown (affordance stays, the
  // 404 fallback covers it), false = the org's gaeb_export flag is off and
  // the affordance hides quietly.
  const [gaebState, setGaebState] = useState<'idle' | 'running' | 'done' | 'failed' | 'disabled'>(
    'idle',
  );
  const [gaebError, setGaebError] = useState<{ message: string; detail: string | null } | null>(
    null,
  );
  const [gaebFlagOn, setGaebFlagOn] = useState<boolean | null>(null);

  // Locally acked warning ids survive a refresh (the backend has no revoke —
  // once the report lists the ack, it is final anyway).
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(LOCAL_ACKS_STORAGE_KEY);
      if (!raw) return;
      const ids: unknown = JSON.parse(raw);
      if (Array.isArray(ids)) {
        setLocalAcknowledged(new Set(ids.filter((id): id is string => typeof id === 'string')));
      }
    } catch {
      // Corrupted persistence — start clean.
    }
  }, []);

  // A pending undo must not fire after the screen is gone.
  useEffect(
    () => () => {
      if (undoTimerRef.current != null) window.clearTimeout(undoTimerRef.current);
    },
    [],
  );

  const persistLocalAcks = (next: Set<string>) => {
    try {
      window.localStorage.setItem(LOCAL_ACKS_STORAGE_KEY, JSON.stringify([...next]));
    } catch {
      // localStorage unavailable — keep the session in memory only.
    }
  };

  const gateRan = report != null;
  const totals = useMemo(() => (pricedLv ? pricedLvTotals(pricedLv) : null), [pricedLv]);
  const kos = useMemo(() => (report ? koViolations(report) : []), [report]);
  const warnings = useMemo(() => (report ? violationsBySeverity(report, 'WARNING') : []), [report]);
  const infos = useMemo(() => (report ? violationsBySeverity(report, 'INFO') : []), [report]);
  const summary = useMemo(() => (report ? reportSummary(report) : null), [report]);

  // Persisted acks come straight from the report (acknowledged_by is stored in
  // the Prüfprotokoll); local state only tracks what THIS session just sent.
  const persistedAcknowledged = useMemo(
    () =>
      new Set(
        (report?.violations ?? [])
          .filter((v) => v.acknowledged_by != null)
          .map((v) => v.violation_id),
      ),
    [report],
  );

  const effApprovedBy = localRevoked ? null : (approvedBy ?? localApproval?.by ?? null);
  const effApprovedAt = localRevoked ? null : (approvedAt ?? localApproval?.at ?? null);
  const showExport = Boolean(effApprovedBy) && !blocked;

  // Feature-flag discovery (GET /features, routes_features.py): while the
  // export panel is visible, learn whether gaeb_export is enabled for this
  // org. A failed fetch is tolerated (fire-and-forget): the affordance then
  // stays visible and a 404 on click renders the expected feature-off note.
  useEffect(() => {
    if (!showExport) return;
    let cancelled = false;
    fetchFeatures()
      .then((res) => {
        if (cancelled) return;
        const flag = res.flags.gaeb_export?.enabled;
        setGaebFlagOn(typeof flag === 'boolean' ? flag : null);
      })
      .catch(() => {
        /* flag state unknown — affordance stays, 404 on click handles it */
      });
    return () => {
      cancelled = true;
    };
  }, [showExport]);
  const effectiveAcknowledged = useMemo(
    () => new Set([...persistedAcknowledged, ...localAcknowledged]),
    [persistedAcknowledged, localAcknowledged],
  );

  const toggleAck = async (id: string) => {
    if (persistedAcknowledged.has(id) || ackWorking != null || tender == null) return;
    setAckWorking(id);
    setAckError(null);
    try {
      await acknowledgeViolation(tender.tender_id, id);
      const next = new Set(localAcknowledged).add(id);
      setLocalAcknowledged(next);
      persistLocalAcks(next);
      // Undo window: after 5 s the ack stays final (no backend revoke).
      if (undoTimerRef.current != null) window.clearTimeout(undoTimerRef.current);
      setUndoableAck(id);
      undoTimerRef.current = window.setTimeout(() => {
        setUndoableAck(null);
        undoTimerRef.current = null;
      }, UNDO_WINDOW_MS);
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.status === 0
            ? t('compliance.ack.errorNetwork')
            : t('compliance.ack.errorHttp')
                .replace('{status}', String(err.status))
                .replace('{message}', err.message)
          : t('compliance.ack.error');
      setAckError({ id, message });
    } finally {
      setAckWorking(null);
    }
  };

  const handleConfirm = async (reviewer: string) => {
    const ok = await approve(reviewer);
    if (ok) {
      setLocalApproval({ by: reviewer, at: new Date().toISOString() });
      setLocalRevoked(false);
      setExportState('idle');
    }
  };

  const handleRevoke = () => {
    setLocalRevoked(true);
    setLocalApproval(null);
    setExportState('idle');
  };

  const undoAck = (id: string) => {
    if (undoTimerRef.current != null) {
      window.clearTimeout(undoTimerRef.current);
      undoTimerRef.current = null;
    }
    setUndoableAck(null);
    const next = new Set(localAcknowledged);
    next.delete(id);
    setLocalAcknowledged(next);
    persistLocalAcks(next);
  };

  const handleDownload = async () => {
    setExportState('running');
    setExportQuota(null);
    try {
      const result = await exportOnlv();
      if (!result) {
        setExportState('failed');
        return;
      }
      const blob = new Blob([result.content], { type: 'application/xml' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = result.filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      setExportState('done');
    } catch (err) {
      // Reliability 2026-12-20: exportOnlv RETHROWS 402 quota errors (the
      // Tarif-Upgrade contract). Uncaught, the button stayed disabled
      // ("running") forever — no recovery without a reload. Quota shows
      // the upgrade panel; everything else recovers to 'failed'.
      if (err instanceof ApiError && err.quota) {
        setExportQuota(err.quota);
        setExportState('failed');
        return;
      }
      setExportState('failed');
    }
  };

  const handleGaebDownload = async () => {
    if (!tender) return;
    setGaebState('running');
    setGaebError(null);
    try {
      const result = await exportTenderGaeb(tender.tender_id, {
        approved_by: review?.priced_lv?.approved_by ?? '',
        approved_at: review?.priced_lv?.approved_at ?? new Date().toISOString(),
      });
      const blob = new Blob([result.content], { type: 'application/xml' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = result.filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      setGaebState('done');
    } catch (err) {
      // 404 = the gaeb_export flag is off: an expected feature-off state,
      // never a hard error (warn tint, ONLV flow unaffected). Everything
      // else lands on the shared export error path.
      if (err instanceof ApiError && err.status === 404) {
        setGaebState('disabled');
        return;
      }
      setGaebError(germanError(err));
      setGaebState('failed');
    }
  };

  if (!tender) {
    return (
      <EmptyState
        title={t('app.noTender')}
        hint={t('compliance.empty.hint')}
        actionLabel={t('compliance.empty.action')}
        to="/upload"
      />
    );
  }

  if (loading) {
    return <LedgerSkeleton />;
  }

  return (
    <div className="grid gap-6">
      {/* ---------------------------------------------------------------- */}
      {/* Titel + Urteil aus echten Daten                                    */}
      {/* ---------------------------------------------------------------- */}
      <header className="grid min-w-0 gap-1">
        <h1 className="font-display text-xl font-semibold text-ink">{t('compliance.title')}</h1>
        <VerdictLine
          gateRan={gateRan}
          blocked={blocked}
          approved={Boolean(effApprovedBy)}
          summary={summary}
        />
      </header>

      {error && <ErrorBanner message={error} detail={errorDetail} onRetry={() => void refresh()} />}

      {/* ---------------------------------------------------------------- */}
      {/* Angehalten: Export verweigert                                     */}
      {/* ---------------------------------------------------------------- */}
      {halted && kos.length > 0 && (
        <Alert variant="destructive" data-testid="halted-alert">
          <CircleX className="size-4" aria-hidden />
          <AlertTitle>{t('compliance.halted.title')}</AlertTitle>
          <AlertDescription>{t('compliance.halted.body')}</AlertDescription>
          <Link
            to="/review"
            data-testid="halted-review-link"
            className={buttonVariants({
              variant: 'outline',
              size: 'sm',
              className: 'col-start-2 mt-2 w-fit',
            })}
          >
            {t('compliance.halted.action')}
          </Link>
        </Alert>
      )}

      {/* ---------------------------------------------------------------- */}
      {/* Prüfung noch nicht ausgeführt                                      */}
      {/* ---------------------------------------------------------------- */}
      {!gateRan && (
        <Alert data-testid="not-run-alert">
          <ShieldAlert className="size-4" aria-hidden />
          <AlertTitle>{t('compliance.notRun.title')}</AlertTitle>
          <AlertDescription>{t('gate.notRun')}</AlertDescription>
          <Link
            to="/pipeline"
            className={buttonVariants({
              variant: 'outline',
              size: 'sm',
              className: 'col-start-2 mt-2 w-fit',
            })}
          >
            {t('compliance.notRun.action')}
          </Link>
        </Alert>
      )}

      {/* ---------------------------------------------------------------- */}
      {/* Prüfbericht — Metadaten                                            */}
      {/* ---------------------------------------------------------------- */}
      {report && (
        <Card data-testid="report-summary">
          <CardHeader className="gap-1">
            <CardTitle className="flex items-center gap-2 font-display text-[13px] font-semibold tracking-wide">
              <ShieldCheck className="size-4 text-ink-2" aria-hidden />
              {t('compliance.meta.title')}
            </CardTitle>
            <CardDescription className="text-xs text-ink-2">
              {t('home.compliance.checkedAt')}{' '}
              <span className="data-number">{formatTs(report.checked_at)}</span>
              <span aria-hidden className="mx-1.5 text-ink-3">
                ·
              </span>
              <span className="data-number">{formatCount(report.rules_run.length)}</span>{' '}
              {plural(
                report.rules_run.length,
                t('compliance.meta.rulesOne'),
                t('compliance.meta.rulesMany'),
              )}
            </CardDescription>
          </CardHeader>
          <CardContent className="pb-4">
            <dl className="hairline-t grid gap-1 pt-3 text-[13px]">
              <div className="flex flex-wrap gap-x-2">
                <dt className="text-ink-2">{t('compliance.meta.subject')}</dt>
                <dd className="text-ink">
                  {report.subject_type}
                  <span className="data-number ml-1.5 text-ink-2">{report.subject_id}</span>
                </dd>
              </div>
              <div className="flex flex-wrap gap-x-2">
                <dt className="text-ink-2">{t('compliance.meta.version')}</dt>
                <dd className="data-number text-ink">
                  {report.validator_version ?? t('common.none')}
                </dd>
              </div>
            </dl>
          </CardContent>
        </Card>
      )}

      {/* ---------------------------------------------------------------- */}
      {/* Verstöße — Haarlinien-Ledger, KO zuerst                            */}
      {/* ---------------------------------------------------------------- */}
      {report && (
        <section
          aria-label={t('compliance.violationsAria')}
          className="grid gap-5"
          data-testid="violations-list"
        >
          {kos.length === 0 && warnings.length === 0 && infos.length === 0 && (
            <Alert variant="success" data-testid="clean-report">
              <ShieldCheck className="size-4" aria-hidden />
              <AlertTitle>{t('review.compliance.okTitle')}</AlertTitle>
              <AlertDescription>{t('review.compliance.okBody')}</AlertDescription>
            </Alert>
          )}

          {kos.length > 0 && (
            <ViolationGroup
              count={kos.length}
              label={plural(kos.length, t('compliance.count.koOne'), t('compliance.count.koMany'))}
              violations={kos}
              remediationAction={
                <p className="px-1">
                  <Link
                    to="/review"
                    data-testid="violation-remediation-link"
                    className={buttonVariants({ variant: 'outline', size: 'sm' })}
                  >
                    {t('compliance.halted.action')}
                  </Link>
                </p>
              }
              acknowledged={effectiveAcknowledged}
              persisted={persistedAcknowledged}
              onToggleAck={(id) => void toggleAck(id)}
              ackError={ackError}
              ackWorking={ackWorking}
              selectBeleg={selectBeleg}
            />
          )}

          {warnings.length > 0 && (
            <div className="grid gap-3">
              <ViolationGroup
                count={warnings.length}
                label={plural(
                  warnings.length,
                  t('compliance.count.warnOne'),
                  t('compliance.count.warnMany'),
                )}
                violations={warnings}
                acknowledged={effectiveAcknowledged}
                persisted={persistedAcknowledged}
                onToggleAck={(id) => void toggleAck(id)}
                ackError={ackError}
                ackWorking={ackWorking}
                selectBeleg={selectBeleg}
              />
              <p className="px-1 text-xs text-ink-2">{t('compliance.ack.note')}</p>
            </div>
          )}

          {infos.length > 0 && (
            <ViolationGroup
              count={infos.length}
              label={plural(
                infos.length,
                t('compliance.count.infoOne'),
                t('compliance.count.infoMany'),
              )}
              violations={infos}
              acknowledged={effectiveAcknowledged}
              persisted={persistedAcknowledged}
              onToggleAck={(id) => void toggleAck(id)}
              ackError={ackError}
              ackWorking={ackWorking}
              selectBeleg={selectBeleg}
            />
          )}
        </section>
      )}

      {undoableAck != null && (
        <div
          data-testid="ack-undo-banner"
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-rule bg-surface px-3 py-2"
        >
          <span className="text-[13px] text-ink-2">{t('compliance.ack.undoNote')}</span>
          <Button
            size="sm"
            variant="outline"
            data-testid="ack-undo-button"
            onClick={() => undoAck(undoableAck)}
          >
            {t('compliance.ack.undo')}
          </Button>
        </div>
      )}

      {/* ---------------------------------------------------------------- */}
      {/* Der Stempel — das Freigabe-Gate                                     */}
      {/* ---------------------------------------------------------------- */}
      <StampGate
        totals={totals}
        umsatzsteuerPercent={pricedLv?.umsatzsteuer_percent ?? 0}
        gateRan={gateRan}
        blocked={blocked}
        kos={kos}
        approvedBy={effApprovedBy}
        approvedAt={effApprovedAt}
        onConfirm={(r) => void handleConfirm(r)}
        onRevoke={handleRevoke}
        busy={working}
      />

      {localRevoked && (
        <Alert variant="warning" data-testid="revoke-note">
          <CircleAlert className="size-4" aria-hidden />
          <AlertDescription>{t('compliance.revokeNote')}</AlertDescription>
        </Alert>
      )}

      {/* ---------------------------------------------------------------- */}
      {/* Export — erst nach der Freigabe                                    */}
      {/* ---------------------------------------------------------------- */}
      {showExport && (
        <Card data-testid="export-panel" className="border-ok/60 bg-ok-bg">
          <CardHeader className="gap-1">
            <CardTitle className="flex items-center gap-2 font-display text-sm tracking-wide">
              <BadgeCheck className="size-4 text-ok" aria-hidden />
              {t('gate.released')}
            </CardTitle>
            <CardDescription className="flex flex-wrap items-center gap-x-2 text-xs text-ink-2">
              <span>{effApprovedBy}</span>
              <span aria-hidden className="text-ink-3">
                ·
              </span>
              <span className="data-number">
                {effApprovedAt ? formatStampDate(effApprovedAt) : t('common.unknown')}
              </span>
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-4">
            {exportQuota && (
              <Alert variant="warning" data-testid="export-quota" className="bg-warn-bg text-warn">
                <AlertTitle className="font-display font-semibold">
                  {t('upload.quota.title')}
                </AlertTitle>
                <AlertDescription className="text-ink-2">
                  {t('upload.quota.body')
                    .replace('{plan}', exportQuota.plan)
                    .replace('{limit}', formatCount(exportQuota.limit))}
                </AlertDescription>
              </Alert>
            )}
            <Button
              data-testid="export-download"
              size="lg"
              variant="success"
              disabled={working || exportState === 'running'}
              onClick={() => void handleDownload()}
            >
              <Download className="size-4" aria-hidden />
              {exportState === 'running' ? t('export.downloading') : t('export.download')}
            </Button>

            {gaebFlagOn !== false && (
              <Button
                data-testid="export-gaeb-download"
                size="sm"
                variant="outline"
                className="w-fit"
                disabled={working || exportState === 'running' || gaebState === 'running'}
                onClick={() => void handleGaebDownload()}
              >
                <Download className="size-4" aria-hidden />
                {gaebState === 'running' ? t('export.downloading') : t('compliance.exportGaeb')}
              </Button>
            )}

            {gaebState === 'done' && (
              <Alert variant="success" data-testid="export-gaeb-success">
                <BadgeCheck className="size-4" aria-hidden />
                <AlertTitle>{t('export.success')}</AlertTitle>
                <AlertDescription>{t('compliance.exportGaebSuccess')}</AlertDescription>
              </Alert>
            )}

            {gaebState === 'disabled' && (
              <Alert variant="warning" role="status" data-testid="export-gaeb-disabled">
                <Info className="size-4" aria-hidden />
                <AlertDescription>{t('compliance.exportGaebDisabled')}</AlertDescription>
              </Alert>
            )}

            {gaebState === 'failed' && (
              <Alert variant="destructive" data-testid="export-gaeb-error">
                <CircleX className="size-4" aria-hidden />
                <AlertTitle>{t('export.errorNote')}</AlertTitle>
                <AlertDescription>
                  {gaebError?.message ?? t('error.unexpected')}
                  {gaebError?.detail && (
                    <span className="mt-1 block font-mono text-xs">{gaebError.detail}</span>
                  )}
                </AlertDescription>
              </Alert>
            )}

            {exportState === 'done' && (
              <Alert variant="success" data-testid="export-success">
                <BadgeCheck className="size-4" aria-hidden />
                <AlertTitle>{t('export.success')}</AlertTitle>
                <AlertDescription>{t('export.successNote')}</AlertDescription>
              </Alert>
            )}

            {exportState === 'failed' && (
              <Alert variant="destructive" data-testid="export-error">
                <CircleX className="size-4" aria-hidden />
                <AlertTitle>{t('export.errorNote')}</AlertTitle>
                <AlertDescription>
                  {error ?? t('error.unexpected')}
                  {errorDetail && (
                    <span className="mt-1 block font-mono text-xs">{errorDetail}</span>
                  )}
                </AlertDescription>
              </Alert>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------------- */
/* Helpers (owned by this screen)                                          */
/* ---------------------------------------------------------------------- */

/**
 * One-line verdict from real data: mono severity counts ("3 KO-Verletzungen,
 * 2 Warnungen") or the pass verdict, plus the gate state chip. Never brand.
 */
function VerdictLine({
  gateRan,
  blocked,
  approved,
  summary,
}: {
  gateRan: boolean;
  blocked: boolean;
  approved: boolean;
  summary: { KO: number; WARNING: number; INFO: number } | null;
}) {
  if (!gateRan || !summary) {
    return (
      <p data-testid="compliance-verdict">
        <Badge variant="outline" data-testid="compliance-status">
          {t('compliance.status.pending')}
        </Badge>
      </p>
    );
  }

  const allParts: { count: number; one: DeKey; many: DeKey }[] = [
    { count: summary.KO, one: 'compliance.count.koOne', many: 'compliance.count.koMany' },
    { count: summary.WARNING, one: 'compliance.count.warnOne', many: 'compliance.count.warnMany' },
    { count: summary.INFO, one: 'compliance.count.infoOne', many: 'compliance.count.infoMany' },
  ];
  const parts = allParts.filter((p) => p.count > 0);

  return (
    <p
      data-testid="compliance-verdict"
      className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[13px] text-ink-2"
    >
      {parts.length === 0 ? (
        <span>{t('review.compliance.okTitle')}</span>
      ) : (
        parts.map((p, i) => (
          <Fragment key={p.one}>
            {i > 0 && (
              <span aria-hidden className="text-ink-3">
                ,
              </span>
            )}
            <span className="data-number text-ink">{formatCount(p.count)}</span>
            <span>{plural(p.count, t(p.one), t(p.many))}</span>
          </Fragment>
        ))
      )}
      {blocked ? (
        <Badge variant="destructive" className="ml-1 gap-1" data-testid="compliance-status">
          <CircleX className="size-3" aria-hidden />
          {t('gate.locked')}
        </Badge>
      ) : approved ? (
        <Badge variant="success" className="ml-1 gap-1" data-testid="compliance-status">
          <BadgeCheck className="size-3" aria-hidden />
          {t('gate.released')}
        </Badge>
      ) : (
        <Badge variant="warning" className="ml-1" data-testid="compliance-status">
          {t('gate.ready')}
        </Badge>
      )}
    </p>
  );
}

/**
 * Severity cell: tint fill + icon + frozen German label (status is never
 * color alone). The tint stays on the chip — the ledger row itself stays
 * quiet on hairlines.
 */
function SeverityChip({ severity }: { severity: Severity }) {
  if (severity === 'KO') {
    return (
      <span className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-ko-bg px-1.5 py-0.5 text-xs font-medium text-ko">
        <CircleX className="size-3.5 shrink-0" aria-hidden />
        {t('severity.KO')}
      </span>
    );
  }
  if (severity === 'WARNING') {
    return (
      <span className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-warn-bg px-1.5 py-0.5 text-xs font-medium text-warn">
        <TriangleAlert className="size-3.5 shrink-0" aria-hidden />
        {t('severity.WARNING')}
      </span>
    );
  }
  return (
    <span className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-info-bg px-1.5 py-0.5 text-xs font-medium text-info">
      <Info className="size-3.5 shrink-0" aria-hidden />
      {t('severity.INFO')}
    </span>
  );
}

/** Skeleton matching the violation ledger row shape (no spinner). */
function LedgerSkeleton() {
  return (
    <div role="status" aria-label={t('compliance.loadingAria')}>
      <span className="sr-only">{t('compliance.loadingAria')}</span>
      <Card className="overflow-hidden border-rule bg-surface" aria-hidden>
        <ul className="divide-y divide-rule">
          {Array.from({ length: 5 }, (_, i) => (
            <li key={i} className="grid gap-2 px-4 py-3.5">
              <div className="flex items-center gap-2">
                <div className="h-4 w-24 animate-pulse rounded-sm bg-muted" />
                <div className="h-3 w-20 animate-pulse rounded-sm bg-muted" />
                <div className="ml-auto h-3 w-16 animate-pulse rounded-sm bg-muted" />
              </div>
              <div className="h-3 w-full max-w-md animate-pulse rounded-sm bg-muted" />
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

function ViolationGroup({
  label,
  count,
  violations,
  remediationAction,
  acknowledged,
  persisted,
  onToggleAck,
  ackError,
  ackWorking,
  selectBeleg,
}: {
  label: string;
  count: number;
  violations: Violation[];
  remediationAction?: ReactNode;
  acknowledged: Set<string>;
  persisted: Set<string>;
  onToggleAck: (id: string) => void;
  ackError: { id: string; message: string } | null;
  ackWorking: string | null;
  selectBeleg: (b: BelegSelection) => void;
}) {
  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2 px-1">
        <h2 className="text-[13px] font-semibold text-ink-2">{label}</h2>
        <span className="data-number text-[12px] text-ink-2">{formatCount(count)}</span>
      </div>
      {remediationAction}
      <Card className="overflow-hidden border-rule bg-surface">
        <ul className="divide-y divide-rule">
          {violations.map((v) => (
            <ViolationRow
              key={v.violation_id}
              violation={v}
              showAck={v.severity === 'WARNING'}
              isAcked={acknowledged.has(v.violation_id)}
              isPersisted={persisted.has(v.violation_id)}
              isBusy={ackWorking === v.violation_id}
              errorMessage={ackError?.id === v.violation_id ? ackError.message : null}
              onToggleAck={() => onToggleAck(v.violation_id)}
              onSelectCitation={(c) =>
                selectBeleg({
                  citation: c,
                  meta: { position: v.position_number },
                })
              }
            />
          ))}
        </ul>
      </Card>
    </div>
  );
}

function ViolationRow({
  violation: v,
  showAck,
  isAcked,
  isPersisted,
  isBusy,
  errorMessage,
  onToggleAck,
  onSelectCitation,
}: {
  violation: Violation;
  showAck: boolean;
  isAcked: boolean;
  isPersisted: boolean;
  isBusy: boolean;
  errorMessage: string | null;
  onToggleAck: () => void;
  onSelectCitation: (c: NonNullable<Violation['citation']>) => void;
}) {
  return (
    <li
      data-testid={`violation-${v.violation_id}`}
      className="px-4 py-3 transition-colors hover:bg-muted/50"
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <SeverityChip severity={v.severity} />
        <span className="data-number font-medium text-ink">{v.code}</span>
        {v.position_number && <span className="data-number text-ink-2">{v.position_number}</span>}
        {v.rule_reference && (
          <span className="data-number ml-auto pl-2 text-ink-3">{v.rule_reference}</span>
        )}
      </div>

      {/* Compliance reasons wrap, never truncate. */}
      <p className="mt-1.5 max-w-prose text-[13px] leading-snug text-ink">{v.message}</p>

      {v.observed != null && v.expected != null && (
        <p className="data-number mt-1 text-xs text-ink-2">
          {t('compliance.observed')}: {v.observed}
          <span aria-hidden className="mx-1.5 text-ink-3">
            ·
          </span>
          {t('compliance.expected')}: {v.expected}
        </p>
      )}

      {v.remediation && (
        <p className="mt-1.5 max-w-prose text-[13px] leading-snug">
          <span className="font-medium text-ink">{t('pipeline.halted.remediation')}:</span>{' '}
          <span className="text-ink-2">{v.remediation}</span>
        </p>
      )}

      <div className="mt-2">
        <CitationDisplay citation={v.citation} onSelect={onSelectCitation} />
      </div>

      {showAck && (
        <div className="hairline-t mt-2.5 pt-2.5">
          <div className="flex items-center gap-2.5">
            <Checkbox
              id={`ack-${v.violation_id}`}
              data-testid={`compliance-ack-${v.violation_id}`}
              checked={isAcked}
              disabled={isPersisted || isBusy}
              onCheckedChange={onToggleAck}
              aria-label={t('compliance.ack.aria').replace('{code}', v.code)}
            />
            <Label
              htmlFor={`ack-${v.violation_id}`}
              className="text-[13px] leading-snug font-normal text-ink"
            >
              {isAcked ? (
                <span className="inline-flex items-center gap-1.5 text-ok">
                  <Check className="size-3.5" aria-hidden />
                  {t('compliance.ack.done')}
                </span>
              ) : (
                t('compliance.ack.label')
              )}
            </Label>
          </div>
          {errorMessage && (
            <p
              role="alert"
              data-testid={`compliance-ack-error-${v.violation_id}`}
              className="mt-1.5 text-xs text-ko"
            >
              {errorMessage}
            </p>
          )}
        </div>
      )}
    </li>
  );
}
