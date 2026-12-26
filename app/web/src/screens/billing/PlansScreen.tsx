import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ApiError,
  fetchBillingPlans,
  fetchPortalLink,
  fetchSubscription,
  startCheckout,
  type BillingPlan,
  type SubscriptionState,
} from '@/api';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Check, CircleAlert, CreditCard } from 'lucide-react';

/**
 * Abrechnung (P2.1) — plan catalogue + this org's subscription state.
 *
 * Billing is feature-flagged: when the `billing` flag is off, the
 * subscription endpoint returns 404 and the screen shows an honest
 * "deactivated" blankslate while the public plan catalogue stays browsable.
 * Checkout/portal are explicit human actions (Stripe hosted pages).
 */

function eur(cents: number, currency: string): string {
  const symbol = currency.toLowerCase() === 'eur' ? '€' : currency.toUpperCase();
  return `${(cents / 100).toFixed(2).replace('.', ',')} ${symbol}`;
}

function statusLabel(status: string): string {
  switch (status) {
    case 'active':
      return t('billing.status.active');
    case 'trialing':
      return t('billing.status.trialing');
    case 'past_due':
      return t('billing.status.past_due');
    case 'canceled':
      return t('billing.status.canceled');
    default:
      return status;
  }
}

export function PlansScreen() {
  const [plans, setPlans] = useState<BillingPlan[]>([]);
  const [plansLoaded, setPlansLoaded] = useState(false);
  const [sub, setSub] = useState<SubscriptionState | null>(null);
  const [billingDisabled, setBillingDisabled] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(() => {
    // 404 from /subscription means "billing flag off" — show the honest state.
    fetchBillingPlans()
      .then((r) => {
        setPlans(r.plans);
        setPlansLoaded(true);
      })
      .catch(() => {
        setPlans([]);
        setPlansLoaded(true);
      });
    return fetchSubscription()
      .then(setSub)
      .catch((err: unknown) => {
        if (err instanceof ApiError && err.status === 404) {
          setBillingDisabled(true);
          setSub(null);
        } else if (err instanceof ApiError && err.status === 0) {
          setError('Der Certus-Server ist nicht erreichbar.');
        } else {
          setError(t('billing.error'));
        }
      });
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCheckout = async (plan: string) => {
    setBusy(plan);
    setError(null);
    try {
      const result = await startCheckout({
        plan,
        success_url: `${window.location.origin}/billing?checkout=success`,
        cancel_url: `${window.location.origin}/billing?checkout=cancel`,
      });
      window.location.assign(result.url);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status !== 0 ? err.message : t('billing.checkoutError'),
      );
    } finally {
      setBusy(null);
    }
  };

  const handlePortal = async () => {
    setBusy('portal');
    setError(null);
    try {
      const result = await fetchPortalLink();
      window.location.assign(result.url);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status !== 0 ? err.message : t('billing.portalError'),
      );
    } finally {
      setBusy(null);
    }
  };

  const ent = sub?.entitlements;

  return (
    <div className="mx-auto grid w-full max-w-3xl gap-6">
      <h1 className="font-display text-xl font-semibold tracking-wide text-ink">
        {t('billing.title')}
      </h1>

      {error && (
        <div className="grid gap-3">
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
          <div>
            <Button variant="outline" size="sm" type="button" onClick={() => void load()}>
              {t('common.retry')}
            </Button>
          </div>
        </div>
      )}

      {billingDisabled ? (
        <BillingDisabledBlankslate />
      ) : (
        sub && (
          <Card className="border-rule bg-surface shadow-card">
            <CardHeader className="gap-1 px-4 py-3">
              <CardTitle className="flex flex-wrap items-center gap-2 font-display text-[13px] font-semibold tracking-wide text-ink">
                {t('billing.current')}
                <Badge
                  variant={sub.status === 'active' ? 'secondary' : 'outline'}
                  className="text-[10px]"
                >
                  {statusLabel(sub.status)}
                </Badge>
                {!ent?.service_active && (
                  <Badge variant="destructive" className="text-[10px]">
                    {t('billing.inactive')}
                  </Badge>
                )}
              </CardTitle>
            </CardHeader>
            <CardContent className="grid gap-2 px-4 pb-4">
              <p className="text-sm text-ink">
                {sub.plan === 'none' ? t('billing.noPlan') : sub.plan}{' '}
                <span className="text-xs text-ink-2">
                  {ent &&
                    `· ${ent.used_tenders}/${ent.included_tenders} ${t('billing.tendersUsed')}`}
                </span>
              </p>
              {sub.dunning.failed_payment_count > 0 && (
                <p className="text-xs text-warn">
                  {t('billing.dunningNotice').replace(
                    '{n}',
                    String(sub.dunning.failed_payment_count),
                  )}
                </p>
              )}
              {sub.status === 'active' && (
                <Button
                  variant="outline"
                  size="sm"
                  className="w-fit"
                  onClick={() => void handlePortal()}
                  disabled={busy === 'portal'}
                >
                  {t('billing.portal')}
                </Button>
              )}
            </CardContent>
          </Card>
        )
      )}

      {plansLoaded && plans.length === 0 && (
        <Card data-testid="plans-empty" className="border-rule bg-surface shadow-card">
          <CardContent className="grid justify-items-center gap-2 px-6 py-10 text-center">
            <p className="font-display text-base font-semibold text-ink">{t('common.empty')}</p>
            <Button variant="outline" size="sm" className="mt-1" onClick={() => void load()}>
              {t('common.retry')}
            </Button>
          </CardContent>
        </Card>
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        {plans.map((p) => {
          const current = sub?.plan === p.name;
          return (
            <Card
              key={p.name}
              className={cn(
                'relative overflow-hidden border-rule bg-surface shadow-card',
                current && 'border-rule-strong',
              )}
            >
              {current && <span aria-hidden className="absolute inset-y-0 left-0 w-0.5 bg-brand" />}
              <CardHeader className="gap-1 px-4 pt-4 pb-0">
                <CardTitle className="flex items-center justify-between gap-2 font-display text-[13px] font-semibold tracking-wide text-ink">
                  {p.display_name}
                  {current && (
                    <Badge className="bg-brand-bg text-ink">{t('billing.currentPlanChip')}</Badge>
                  )}
                </CardTitle>
              </CardHeader>
              <CardContent className="grid gap-3 px-4 pt-2.5 pb-4">
                <p className="data-number text-lg text-ink">
                  {eur(p.monthly_amount_cents, p.currency)}
                  <span className="ml-1 font-sans text-xs text-ink-2">{t('billing.perMonth')}</span>
                </p>
                <p className="data-number text-ink-2">
                  {p.included_tenders} {t('billing.includedTenders')} ·{' '}
                  {eur(p.overage_per_tender_cents, p.currency)} {t('billing.perTenderOverage')}
                </p>
                {p.features.length > 0 && (
                  <ul className="grid divide-y divide-rule">
                    {p.features.map((feature) => (
                      <li
                        key={feature}
                        className="flex items-center gap-2 py-1.5 text-[13px] text-ink-2 first:pt-0 last:pb-0"
                      >
                        <Check className="size-3.5 shrink-0 text-ok" aria-hidden />
                        {feature}
                      </li>
                    ))}
                  </ul>
                )}
                {p.configured_price_id ? (
                  <Button
                    className="mt-1 w-full"
                    disabled={current || busy === p.name}
                    onClick={() => void handleCheckout(p.name)}
                  >
                    {current ? t('billing.currentBadge') : t('billing.checkout')}
                  </Button>
                ) : (
                  <div className="flex items-start gap-2 rounded-sm bg-warn-bg px-2.5 py-2">
                    <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-warn" aria-hidden />
                    <div className="grid gap-0.5">
                      <p className="text-xs font-semibold text-warn">
                        {t('billing.priceNotConfiguredChip')}
                      </p>
                      <p className="text-xs text-ink-2">{t('billing.priceNotConfiguredBody')}</p>
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>
          );
        })}
      </div>
    </div>
  );
}

/**
 * The billing-flag-off (404) state as a composed blankslate: graphic, title,
 * explanation, one action back to home. The catalogue below stays browsable.
 */
function BillingDisabledBlankslate() {
  const navigate = useNavigate();
  return (
    <Card data-testid="billing-disabled" className="border-rule bg-surface shadow-card">
      <CardContent className="grid justify-items-center gap-3 px-6 py-12 text-center">
        <CreditCard className="size-6 text-ink-3" aria-hidden />
        <div className="grid gap-1">
          <h2 className="font-display text-lg font-semibold text-ink">
            {t('billing.disabledTitle')}
          </h2>
          <p className="max-w-md text-sm text-ink-2">{t('billing.disabled')}</p>
        </div>
        <div className="mt-1">
          <Button onClick={() => navigate('/home')}>{t('billing.disabledCta')}</Button>
        </div>
      </CardContent>
    </Card>
  );
}
