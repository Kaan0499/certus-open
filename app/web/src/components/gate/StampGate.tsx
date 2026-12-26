/**
 * StampGate — the signature element of Certus.
 *
 * In Austrian construction, a bid becomes binding when it is stamped and
 * signed (Firmenstempel + Unterschrift). The human-confirm gate therefore IS
 * a stamp ceremony: while any KO is open the document carries a red
 * "EXPORT GESPERRT" stamp and the confirm controls are locked; after a real
 * human action the document is stamped "FREIGEGEBEN" with name and time.
 *
 * Liability rules enforced here (UI side; the backend re-checks on export):
 *  - export is impossible without confirmation (checkbox + identity),
 *  - a single KO blocks the gate — KO cannot be acknowledged away,
 *  - the audit note is visible: who confirmed what, when.
 */

import { useMemo, useState } from 'react';
import { BadgeCheck, CircleX, Loader2, ShieldAlert, StampIcon } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { t } from '@/lib/i18n';
import { formatEur, formatStampDate } from '@/lib/format';
import { cn } from '@/lib/utils';
import type { Violation } from '@/types/contracts';

export interface OfferTotals {
  netto: number;
  eventual: number;
  ust: number;
  brutto: number;
}

interface StampGateProps {
  totals: OfferTotals | null;
  umsatzsteuerPercent: number;
  gateRan: boolean;
  blocked: boolean;
  kos: Violation[];
  approvedBy: string | null;
  approvedAt: string | null;
  onConfirm: (reviewer: string) => void;
  onRevoke: () => void;
  busy?: boolean;
  prefillReviewer?: string;
}

export function StampGate({
  totals,
  umsatzsteuerPercent,
  gateRan,
  blocked,
  kos,
  approvedBy,
  approvedAt,
  onConfirm,
  onRevoke,
  busy = false,
  prefillReviewer = '',
}: StampGateProps) {
  const [reviewer, setReviewer] = useState(prefillReviewer);
  const [confirmed, setConfirmed] = useState(false);

  const released = Boolean(approvedBy);
  const locked = blocked;
  const showControls = gateRan && !locked && !released;

  const stampText = useMemo(() => {
    if (locked) return t('gate.stampLocked');
    if (released) return t('gate.stampReleased');
    return null;
  }, [locked, released]);

  const stampClass = locked ? 'text-ko border-ko' : released ? 'text-brand border-brand' : '';

  return (
    <Card
      data-testid="stamp-gate"
      className={cn(
        'shadow-popover',
        locked && 'border-ko/60',
        !locked && released && 'border-ok/60',
      )}
    >
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div className="grid gap-1.5">
          <CardTitle className="flex items-center gap-2 font-display text-sm tracking-wide">
            <StampIcon className="size-4 text-ink-2" aria-hidden />
            {t('gate.title')}
          </CardTitle>
          <CardDescription>
            {t('gate.exportNote')} {t('gate.auditNote')}
          </CardDescription>
        </div>
        {locked && (
          <Badge variant="destructive" className="gap-1" data-testid="gate-badge-locked">
            <CircleX className="size-3" aria-hidden />
            {t('gate.locked')}
          </Badge>
        )}
        {released && (
          <Badge variant="success" className="gap-1" data-testid="gate-badge-released">
            <BadgeCheck className="size-3" aria-hidden />
            {t('gate.released')}
          </Badge>
        )}
      </CardHeader>

      <CardContent className="grid gap-5">
        {/* ------------------------------------------------------------ */}
        {/* The document that gets stamped: the Angebotssumme              */}
        {/* ------------------------------------------------------------ */}
        <div
          data-testid="stamp-document"
          className="relative overflow-hidden rounded-md border border-rule bg-paper p-5"
        >
          <div className="grid gap-1.5">
            <p className="eyebrow">{t('export.netto')}</p>
            {totals ? (
              <>
                <p className="data-number tnum text-[28px] leading-none font-medium text-ink">
                  {formatEur(totals.netto)}
                </p>
                <div className="mt-2 flex flex-wrap items-baseline gap-x-6 gap-y-1 text-xs text-muted-foreground">
                  <span className="flex items-baseline gap-1.5">
                    <span>
                      {t('export.ust')} (<span className="data-number">{umsatzsteuerPercent}%</span>
                      )
                    </span>
                    <span className="data-number">{formatEur(totals.ust)}</span>
                  </span>
                  <span className="flex items-baseline gap-1.5">
                    <span>{t('export.brutto')}</span>
                    <span className="data-number">{formatEur(totals.brutto)}</span>
                  </span>
                  <span className="flex items-baseline gap-1.5">
                    <span>{t('export.eventual')}</span>
                    <span className="data-number">{formatEur(totals.eventual)}</span>
                  </span>
                </div>
              </>
            ) : (
              <p className="text-sm text-ink-3">—</p>
            )}
          </div>

          {stampText && (
            <div
              data-testid={locked ? 'stamp-lock' : 'stamp-release'}
              className="pointer-events-none absolute inset-0 flex items-center justify-center"
              role="status"
              aria-label={locked ? t('gate.locked') : t('gate.released')}
            >
              <div
                className={`animate-[stamp-in_220ms_ease-out] rounded-md border-4 px-8 py-4 text-center ${stampClass}`}
                style={{ transform: 'rotate(-2deg)', borderStyle: 'double' }}
              >
                <p className="font-display text-3xl font-bold tracking-[0.18em] uppercase">
                  {stampText}
                </p>
                {released && (
                  <p className="data-number mt-1 text-xs">
                    {approvedBy} · {approvedAt ? formatStampDate(approvedAt) : ''}
                  </p>
                )}
              </div>
            </div>
          )}
        </div>

        {/* ------------------------------------------------------------ */}
        {/* State blocks                                                   */}
        {/* ------------------------------------------------------------ */}
        {!gateRan && !released && (
          <Alert>
            <ShieldAlert className="size-4" aria-hidden />
            <AlertTitle>{t('gate.notRun')}</AlertTitle>
          </Alert>
        )}

        {locked && (
          <Alert variant="destructive" data-testid="gate-ko-block">
            <CircleX className="size-4" aria-hidden />
            <AlertTitle>
              {t('gate.koHeader')} ({kos.length})
            </AlertTitle>
            <AlertDescription>{t('gate.koIntro')}</AlertDescription>
            <ul className="col-start-2 mt-3 grid gap-0 divide-y divide-ko/25">
              {kos.map((v) => (
                <li key={v.violation_id} className="py-2.5 first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <span className="data-number font-medium text-ko">{v.code}</span>
                    {v.position_number && (
                      <span className="data-number text-ink-2">{v.position_number}</span>
                    )}
                    {v.rule_reference && (
                      <span className="data-number ml-auto text-ink-3">{v.rule_reference}</span>
                    )}
                  </div>
                  <p className="mt-1 text-[13px]">{v.message}</p>
                  {v.remediation && (
                    <p className="mt-1 text-[13px] text-ink-2">
                      <span className="font-medium">{t('pipeline.halted.remediation')}:</span>{' '}
                      {v.remediation}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          </Alert>
        )}

        {released && (
          <Alert variant="success" data-testid="gate-released-block">
            <BadgeCheck className="size-4" aria-hidden />
            <AlertTitle>{t('gate.released')}</AlertTitle>
            <AlertDescription>
              {approvedBy}
              {approvedAt && (
                <>
                  {' · '}
                  {formatStampDate(approvedAt)}
                </>
              )}
              {' · '}
              {t('gate.auditNote')}
            </AlertDescription>
          </Alert>
        )}

        {/* ------------------------------------------------------------ */}
        {/* Confirm controls (only when the gate ran, no KO, not released) */}
        {/* ------------------------------------------------------------ */}
        {showControls && (
          <div data-testid="gate-controls" className="grid max-w-xl gap-3">
            <div className="grid gap-1.5">
              <Label htmlFor="gate-reviewer">{t('gate.reviewerLabel')}</Label>
              <Input
                id="gate-reviewer"
                data-testid="gate-reviewer"
                value={reviewer}
                autoComplete="name"
                placeholder={t('gate.reviewerPlaceholder')}
                onChange={(e) => setReviewer(e.target.value)}
              />
            </div>
            <div className="flex items-start gap-2.5 rounded-md border border-rule bg-paper/60 p-3">
              <Checkbox
                id="gate-confirm-checkbox"
                data-testid="gate-confirm-checkbox"
                checked={confirmed}
                onCheckedChange={(c) => setConfirmed(Boolean(c))}
                aria-label={t('gate.confirmText')}
              />
              <Label
                htmlFor="gate-confirm-checkbox"
                className="text-[13px] leading-snug font-normal text-ink"
              >
                {t('gate.confirmText')}
              </Label>
            </div>
            {reviewer.trim() === '' || !confirmed ? (
              <p className="text-xs text-ink-2">
                {reviewer.trim() === '' ? t('gate.reviewerRequired') : t('gate.confirmRequired')}
              </p>
            ) : null}
            <div>
              <Button
                data-testid="gate-confirm-button"
                size="lg"
                disabled={busy || reviewer.trim() === '' || !confirmed}
                className="bg-brand text-white hover:bg-brand/90"
                onClick={() => {
                  onConfirm(reviewer.trim());
                  setConfirmed(false);
                }}
              >
                {busy ? (
                  <Loader2 className="size-4 animate-spin" aria-hidden />
                ) : (
                  <StampIcon className="size-4" aria-hidden />
                )}
                {t('gate.action')}
              </Button>
            </div>
          </div>
        )}

        {released && (
          <div>
            <Button variant="ghost" size="sm" data-testid="gate-revoke-button" onClick={onRevoke}>
              {t('gate.actionRevoke')}
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
