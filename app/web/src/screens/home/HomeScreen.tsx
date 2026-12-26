import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowRight, CircleCheck, CircleX, FileUp } from 'lucide-react';
import { fetchVault, type PipelineStatusResponse, type TenderUploadResult } from '@/api';
import { usePipeline } from '@/state/PipelineContext';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { stageLabel, STAGE_ACTIONS, type StageValue } from '@/lib/pipeline';
import { t, type DeKey } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { ErrorBanner } from '@/screens/pipeline/ErrorBanner';
import { formatCount } from '@/screens/pipeline/format';
import { reportSummary, type ComplianceReport, type Severity } from '@/types/contracts';

/**
 * Stage → the ONE next action. Derived from real pipeline state only: the
 * early stages live in the pipeline screen, the reconciled tender moves to
 * the price review, a passed gate to the release, and an exported tender
 * keeps the Preisspiegel as its evidence.
 */

interface VaultStats {
  total: number | null;
  confirmed: number | null;
}

/**
 * Engine KPIs from the org vault (GET /vault), fetched the same way
 * VaultPanel does. A record carries the quality tag "user-confirmed" once a
 * human has confirmed or corrected its price. On failure the stats degrade
 * to null — the card is then omitted entirely.
 */
function useVaultStats(): VaultStats {
  const [stats, setStats] = useState<VaultStats>({ total: null, confirmed: null });
  useEffect(() => {
    let cancelled = false;
    fetchVault()
      .then((v) => {
        if (cancelled) return;
        setStats({
          total: v.records.length,
          confirmed: v.records.filter((r) => r.quality.includes('user-confirmed')).length,
        });
      })
      .catch(() => {
        if (cancelled) return;
        setStats({ total: null, confirmed: null });
      });
    return () => {
      cancelled = true;
    };
  }, []);
  return stats;
}

/**
 * "Übersicht" — the next-action-first home screen. One primary card answers
 * "Was ist der nächste Schritt?" from the real pipeline state; a quiet
 * secondary row (stage, compliance, Preisspiegel, price database) renders
 * only the cards whose data actually exists.
 */
export function HomeScreen() {
  const vaultStats = useVaultStats();
  const {
    tender,
    status,
    loading,
    error,
    errorDetail,
    stage,
    halted,
    report,
    preisspiegel,
    blocked,
  } = usePipeline();

  const hasTender = Boolean(tender || status);
  const stageKey = (stage ?? 'created') as StageValue;
  const exportBlocked = Boolean(status?.export_blocked) || blocked;

  const showStageCard = status !== null;
  const showComplianceCard = report !== null;
  const showPreisspiegelCard = preisspiegel !== null;
  const showVaultCard = hasTender && vaultStats.total !== null;
  const hasSecondaryRow =
    showStageCard || showComplianceCard || showPreisspiegelCard || showVaultCard;

  if (!hasTender && loading) {
    return (
      <div data-testid="home-screen" className="mx-auto grid w-full max-w-3xl gap-6">
        <HomeHeader />
        <Card aria-hidden className="border-rule bg-surface shadow-card">
          <CardContent className="grid gap-3 px-5 py-5">
            <div className="h-5 w-2/3 animate-pulse rounded-sm bg-muted" />
            <div className="h-3 w-1/3 animate-pulse rounded-sm bg-muted" />
            <div className="h-3 w-3/5 animate-pulse rounded-sm bg-muted" />
            <div className="mt-1 h-9 w-44 animate-pulse rounded-md bg-muted" />
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div data-testid="home-screen" className="mx-auto grid w-full max-w-3xl gap-6">
      <HomeHeader />
      <ErrorBanner message={error} detail={errorDetail} />
      <section data-testid="home-cockpit" className="grid gap-4">
        {hasTender ? (
          <NextActionCard
            tender={tender}
            stageKey={stageKey}
            halted={halted}
            exportBlocked={exportBlocked}
          />
        ) : (
          <EmptyStateCard />
        )}
        {hasSecondaryRow && (
          <div className="grid gap-4 sm:grid-cols-2">
            {showStageCard && <StageCard status={status} stageKey={stageKey} halted={halted} />}
            {showComplianceCard && <ComplianceCard report={report} />}
            {showPreisspiegelCard && (
              <PreisspiegelCard rows={preisspiegel.preisspiegel.rows.length} />
            )}
            {showVaultCard && <VaultCard stats={vaultStats} />}
          </div>
        )}
      </section>
    </div>
  );
}

function HomeHeader() {
  return (
    <header className="grid gap-1">
      <h1 className="font-display text-xl font-semibold text-ink">{t('home.title')}</h1>
      <p className="text-sm text-ink-2">{t('home.subtitle')}</p>
    </header>
  );
}

/**
 * The signature element: tender, current stage and the one next action.
 * The screen's single brand accent is the left rail marking this card.
 */
function NextActionCard({
  tender,
  stageKey,
  halted,
  exportBlocked,
}: {
  tender: TenderUploadResult | null;
  stageKey: StageValue;
  halted: boolean;
  exportBlocked: boolean;
}) {
  const navigate = useNavigate();
  const action = STAGE_ACTIONS[stageKey];
  const done = stageKey === 'exported';
  return (
    <Card
      data-testid="home-next-card"
      className="relative overflow-hidden border-rule bg-surface shadow-card"
    >
      <span aria-hidden className="absolute inset-y-0 left-0 w-0.5 bg-brand" />
      <CardContent className="grid gap-3 px-5 py-5">
        <div className="grid gap-1">
          <h2 className="min-w-0 truncate font-display text-base font-semibold text-ink">
            {tender?.title ?? t('app.noTender')}
          </h2>
          <p className="flex items-center gap-1.5 text-xs font-medium">
            {halted && <CircleX className="size-3.5 shrink-0 text-ko" aria-hidden />}
            {done && <CircleCheck className="size-3.5 shrink-0 text-ok" aria-hidden />}
            <span className={cn(halted ? 'text-ko' : 'text-ink-2')}>{stageLabel(stageKey)}</span>
          </p>
        </div>
        <p className="max-w-xl text-sm text-ink-2">{t(action.bodyKey)}</p>
        {exportBlocked && !done && (
          <div data-testid="home-blocked-note" className="grid gap-1 rounded-md bg-ko-bg px-3 py-2">
            <p className="flex items-center gap-1.5 text-[13px] font-medium text-ko">
              <CircleX className="size-3.5 shrink-0" aria-hidden />
              {t('gate.locked')}
            </p>
            <p className="text-xs text-ink-2">
              {t('home.next.blockedBody')}{' '}
              <Link
                to="/review"
                className="focus-ring rounded-sm font-medium text-ko underline underline-offset-2 hover:text-ink"
              >
                {t('home.next.reviewCta')}
              </Link>
            </p>
          </div>
        )}
        <div>
          <Button onClick={() => navigate(action.to)} data-testid="home-next-cta">
            {t(action.ctaKey)}
            <ArrowRight className="size-3.5" aria-hidden />
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

/** Empty state: invitation to act (graphic, primary text, secondary text, one action). */
function EmptyStateCard() {
  const navigate = useNavigate();
  return (
    <Card data-testid="home-empty-card" className="border-rule bg-surface shadow-card">
      <CardContent className="grid justify-items-center gap-3 px-6 py-12 text-center">
        <FileUp className="size-6 text-ink-3" aria-hidden />
        <div className="grid gap-1">
          <h2 className="font-display text-lg font-semibold text-ink">{t('home.empty.title')}</h2>
          <p className="max-w-md text-sm text-ink-2">{t('home.empty.body')}</p>
        </div>
        <div className="mt-1">
          <Button onClick={() => navigate('/upload')}>
            {t('nav.upload')}
            <ArrowRight className="size-3.5" aria-hidden />
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function StatRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-xs text-ink-2">{label}</dt>
      <dd className="data-number text-ink">{value}</dd>
    </div>
  );
}

/** Stage summary: stage name, halted state, and the real position counts. */
function StageCard({
  status,
  stageKey,
  halted,
}: {
  status: PipelineStatusResponse;
  stageKey: StageValue;
  halted: boolean;
}) {
  return (
    <Card data-testid="home-stage-card" className="border-rule bg-surface shadow-card">
      <CardContent className="grid gap-3 px-4 py-3">
        <div className="grid gap-0.5">
          <p className="font-display text-[13px] font-semibold text-ink">{t('home.stage.title')}</p>
          <p className="text-xs font-medium text-ink-2">{stageLabel(stageKey)}</p>
          {halted && (
            <p className="flex items-center gap-1.5 text-xs font-medium text-ko">
              <CircleX className="size-3.5 shrink-0" aria-hidden />
              {t('gate.locked')}
            </p>
          )}
        </div>
        <dl className="grid gap-1.5">
          <StatRow label={t('home.stage.positions')} value={formatCount(status.position_count)} />
          <StatRow
            label={t('home.stage.priced')}
            value={formatCount(status.priced_position_count)}
          />
          <StatRow label={t('home.stage.unpriced')} value={formatCount(status.unpriced_count)} />
        </dl>
      </CardContent>
    </Card>
  );
}

/**
 * Compliance snapshot: violation counts per severity with tint + text label
 * (never color alone). A severity with no violations renders untinted.
 */
function ComplianceCard({ report }: { report: ComplianceReport }) {
  const counts = reportSummary(report);
  const checkedAt = new Date(report.checked_at).toLocaleDateString('de-AT');
  return (
    <Card data-testid="home-compliance-card" className="border-rule bg-surface shadow-card">
      <CardContent className="grid gap-3 px-4 py-3">
        <div className="grid gap-0.5">
          <p className="font-display text-[13px] font-semibold text-ink">
            {t('home.compliance.title')}
          </p>
          <p className="text-xs text-ink-3">
            {t('home.compliance.checkedAt')} {checkedAt}
          </p>
        </div>
        <ul className="grid gap-1">
          <SeverityRow severity="KO" count={counts.KO} />
          <SeverityRow severity="WARNING" count={counts.WARNING} />
          <SeverityRow severity="INFO" count={counts.INFO} />
        </ul>
        <p>
          <Link
            to="/compliance"
            className="focus-ring inline-flex items-center gap-1 rounded-sm text-xs font-medium text-ink-2 transition-colors hover:text-ink"
          >
            {t('home.compliance.cta')}
            <ArrowRight className="size-3.5" aria-hidden />
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}

function SeverityRow({ severity, count }: { severity: Severity; count: number }) {
  const active = count > 0;
  return (
    <li
      data-testid={`home-severity-${severity.toLowerCase()}`}
      className={cn(
        'flex items-center justify-between gap-3 rounded-sm px-2 py-1',
        active && severity === 'KO' && 'bg-ko-bg',
        active && severity === 'WARNING' && 'bg-warn-bg',
        active && severity === 'INFO' && 'bg-info-bg',
      )}
    >
      <span
        className={cn(
          'text-xs font-semibold',
          active && severity === 'KO' && 'text-ko',
          active && severity === 'WARNING' && 'text-warn',
          active && severity === 'INFO' && 'text-info',
          !active && 'text-ink-3',
        )}
      >
        {t(`severity.${severity}` as DeKey)}
      </span>
      <span
        className={cn(
          'data-number',
          active && severity === 'KO' && 'text-ko',
          active && severity === 'WARNING' && 'text-warn',
          active && severity === 'INFO' && 'text-info',
          !active && 'text-ink-3',
        )}
      >
        {formatCount(count)}
      </span>
    </li>
  );
}

/** Link card to the Preisspiegel — rendered only when the bundle is loaded. */
function PreisspiegelCard({ rows }: { rows: number }) {
  return (
    <Card
      data-testid="home-preisspiegel-card"
      className="border-rule bg-surface shadow-card transition-colors hover:border-rule-strong"
    >
      <Link to="/preisspiegel" className="focus-ring grid gap-2 px-4 py-3">
        <p className="font-display text-[13px] font-semibold text-ink">{t('nav.preisspiegel')}</p>
        <p className="text-xs text-ink-2">{t('home.preisspiegel.body')}</p>
        <p className="mt-auto flex items-baseline justify-between gap-3">
          <span className="flex items-baseline gap-2">
            <span className="text-xs text-ink-2">{t('home.stage.positions')}</span>
            <span className="data-number text-ink">{formatCount(rows)}</span>
          </span>
          <ArrowRight className="size-3.5 shrink-0 self-center text-ink-2" aria-hidden />
        </p>
      </Link>
    </Card>
  );
}

/** Link card to the Preisfindung engine — rendered only when the vault answered. */
function VaultCard({ stats }: { stats: VaultStats }) {
  return (
    <Card
      data-testid="home-vault-card"
      className="border-rule bg-surface shadow-card transition-colors hover:border-rule-strong"
    >
      <Link to="/pricing" className="focus-ring grid gap-2 px-4 py-3">
        <p className="font-display text-[13px] font-semibold text-ink">{t('home.vault.title')}</p>
        <dl className="grid gap-1.5">
          <div data-testid="home-stat-vault">
            <StatRow label={t('home.engine.vaultEntries')} value={formatCount(stats.total)} />
          </div>
          <div data-testid="home-stat-confirmed">
            <StatRow
              label={t('home.engine.confirmedPrices')}
              value={formatCount(stats.confirmed)}
            />
          </div>
        </dl>
        <p className="mt-auto flex items-center justify-between gap-3">
          <span className="text-xs font-medium text-ink-2">{t('home.engine.cta')}</span>
          <ArrowRight className="size-3.5 shrink-0 text-ink-2" aria-hidden />
        </p>
      </Link>
    </Card>
  );
}
