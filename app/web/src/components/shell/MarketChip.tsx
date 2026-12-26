import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { ApiError, fetchOrgMarket, updateOrgMarket, type OrgMarketValue } from '@/api';
import { getAuthSession } from '@/components/auth/RequireAuth';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';

/**
 * MarketChip - the org's procurement market as a quiet hairline chip at the
 * TopBar's right end. Ambient metadata: while a GET is in flight (or when it
 * fails) nothing renders, so the chip never becomes an alarm. The switch
 * (PATCH /org/market) is admin-only on the backend (403 otherwise) because
 * it changes the compliance rules (R15-R18) of FUTURE pipeline runs
 * org-wide; existing pipelines keep their rule set. Admins open the switch
 * dialog; every other role gets the same chip read-only with a quiet title
 * hint. The role comes from the shared session check (getAuthSession), so
 * the chip adds no extra /auth/me call.
 */
export function MarketChip() {
  const [market, setMarket] = useState<OrgMarketValue | null>(null);
  const [isAdmin, setIsAdmin] = useState<boolean | null>(null);
  const [open, setOpen] = useState(false);
  const [selection, setSelection] = useState<OrgMarketValue>('at');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<{ message: string; detail: string | null } | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchOrgMarket()
      .then((res) => {
        if (!cancelled) setMarket(res.market);
      })
      .catch((err: unknown) => {
        // Ambient metadata: a failed fetch stays quiet (console only).
        console.warn('MarketChip: Markt konnte nicht geladen werden', err);
      });
    getAuthSession()
      .then((session) => {
        if (!cancelled) setIsAdmin(session.user.role === 'admin');
      })
      .catch((err: unknown) => {
        // Ambient metadata: a failed session check stays quiet (console only).
        console.warn('MarketChip: Rolle konnte nicht geladen werden', err);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // The chip renders only with both the market and the role known: a failed
  // fetch keeps ambient metadata hidden instead of turning it into an alarm.
  if (market == null || isAdmin == null) return null;

  const optionLabels: Record<OrgMarketValue, string> = {
    at: t('orgMarket.option.at'),
    de: t('orgMarket.option.de'),
  };

  const chipLabel = market === 'de' ? t('orgMarket.chip.de') : t('orgMarket.chip.at');
  const chipClass =
    'inline-flex shrink-0 items-center rounded border border-rule px-1.5 py-0.5 text-xs text-ink-2';

  if (!isAdmin) {
    return (
      <span
        data-testid="topbar-market-chip"
        title={t('orgMarket.chip.adminOnly')}
        className={chipClass}
      >
        {chipLabel}
      </span>
    );
  }

  const onOpenChange = (next: boolean) => {
    setOpen(next);
    if (next) {
      setSelection(market);
      setError(null);
    }
  };

  const save = async () => {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      const res = await updateOrgMarket({ market: selection });
      setMarket(res.market);
      setOpen(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 0) {
        setError({ message: t('error.network'), detail: null });
      } else {
        setError({
          message: t('orgMarket.error.failed'),
          detail:
            err instanceof Error && err.message && err.message !== 'network' ? err.message : null,
        });
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger asChild>
        <button
          type="button"
          data-testid="topbar-market-chip"
          // WCAG 2.5.3 Label in Name: the accessible name must CONTAIN the
          // visible chip text ("Markt AT"/"Markt DE") — a bare "Markt
          // wechseln" fails axe's label-content-name-mismatch (serious).
          aria-label={`${t('orgMarket.chip.aria')}: ${chipLabel}`}
          title={`${t('orgMarket.chip.aria')}: ${chipLabel}`}
          className={cn(chipClass, 'focus-ring transition-colors hover:text-ink')}
        >
          {chipLabel}
        </button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-md" data-testid="market-dialog">
        <DialogHeader>
          <DialogTitle className="font-display text-lg">{t('orgMarket.dialog.title')}</DialogTitle>
          <DialogDescription>{t('orgMarket.dialog.desc')}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-2">
          <div
            role="group"
            aria-label={t('orgMarket.group.aria')}
            className="inline-flex w-fit items-center rounded-md border border-rule bg-surface p-0.5"
          >
            {(['at', 'de'] as const).map((m) => {
              const active = selection === m;
              return (
                <button
                  key={m}
                  type="button"
                  aria-pressed={active}
                  disabled={saving}
                  onClick={() => setSelection(m)}
                  data-testid={`market-option-${m}`}
                  className={cn(
                    'focus-ring inline-flex h-7 items-center rounded-sm border px-3 text-xs font-medium transition-colors',
                    active
                      ? 'border-rule-strong bg-surface text-ink'
                      : 'border-transparent text-ink-2 hover:text-ink',
                  )}
                >
                  {optionLabels[m]}
                </button>
              );
            })}
          </div>
          <p className="text-xs text-ink-2">{t('orgMarket.dialog.note')}</p>
          {error && (
            <Alert variant="destructive" data-testid="market-dialog-error">
              <AlertTitle>{error.message}</AlertTitle>
              {error.detail && (
                <AlertDescription className="mt-1 break-all font-mono text-[12px]">
                  {error.detail}
                </AlertDescription>
              )}
            </Alert>
          )}
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => setOpen(false)} disabled={saving}>
            {t('common.cancel')}
          </Button>
          <Button type="button" onClick={() => void save()} disabled={saving}>
            {saving && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {t('common.save')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
