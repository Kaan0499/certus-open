import { useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { CircleAlert, Loader2 } from 'lucide-react';
import { ApiError, authLogin } from '@/api/client';
import { DemoStartButton } from '@/components/auth/DemoStartButton';
import { Wordmark } from '@/components/brand/Wordmark';
import { LanguageSwitch } from '@/components/shell/LanguageSwitch';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useDemoMode } from '@/hooks/useDemoMode';
import { lt, t } from '@/lib/i18n';

/** German error mapping for POST /api/v1/auth/login (backend: routes_auth.py). */
function describeAuthError(err: unknown): { message: string; detail: string | null } {
  if (err instanceof ApiError) {
    if (err.status === 0) {
      return { message: t('common.backendUnavailable'), detail: null };
    }
    if (err.status === 401) {
      return {
        message: lt('E-Mail-Adresse oder Passwort ist falsch.', 'Wrong email or password.'),
        detail: null,
      };
    }
    const detail = `Status ${err.status}${err.message ? ` · ${err.message}` : ''}`;
    return { message: t('auth.login.unavailable'), detail };
  }
  return { message: t('error.unexpected'), detail: err instanceof Error ? err.message : null };
}

/**
 * "Anmelden" — standalone auth screen (outside the app shell). The signature
 * element is the centered surface card with the popover shadow on the paper
 * canvas. Wired to the typed client calling POST /api/v1/auth/login
 * (routes_auth.py); API and network failures render as honest German error
 * states — no fabricated login.
 */
export function LoginScreen() {
  const navigate = useNavigate();
  const { demo } = useDemoMode();
  const location = useLocation();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [working, setWorking] = useState(false);
  const [authError, setAuthError] = useState<{ message: string; detail: string | null } | null>(
    null,
  );

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (working) return;
    setAuthError(null);
    setWorking(true);
    try {
      await authLogin({ email: email.trim(), password });
      // Return to the guarded route that bounced here (RequireAuth sets
      // `from`), else the home screen.
      const state = location.state as { from?: unknown } | null;
      const from = typeof state?.from === 'string' && state.from ? state.from : null;
      navigate(from ?? '/home');
    } catch (err) {
      setAuthError(describeAuthError(err));
    } finally {
      setWorking(false);
    }
  };

  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-paper px-4 py-10">
      <h1 className="sr-only">{t('auth.login.title')}</h1>
      <header className="mb-8">
        <Wordmark />
      </header>

      {demo && <DemoStartButton />}

      <Card className="w-full max-w-md border-rule bg-surface shadow-popover">
        <CardHeader className="gap-1.5">
          <CardTitle className="font-display text-lg font-semibold text-ink">
            {t('auth.login.title')}
          </CardTitle>
          <CardDescription className="text-sm text-ink-2">
            {t('auth.login.description')}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4 pb-4">
          {authError && (
            <Alert variant="destructive" data-testid="login-error">
              <CircleAlert className="mt-0.5 size-4" aria-hidden />
              <AlertTitle>{authError.message}</AlertTitle>
              {authError.detail && (
                <AlertDescription className="data-number">{authError.detail}</AlertDescription>
              )}
            </Alert>
          )}

          <form className="flex flex-col gap-4" onSubmit={handleSubmit}>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="login-email">{t('auth.field.email')}</Label>
              <Input
                id="login-email"
                name="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                onInput={(e) => e.currentTarget.setCustomValidity('')}
                onInvalid={(e) => {
                  const el = e.currentTarget;
                  if (el.validity.valueMissing) {
                    el.setCustomValidity(t('auth.error.emailRequired'));
                  } else if (el.validity.typeMismatch) {
                    el.setCustomValidity(t('auth.error.emailInvalid'));
                  }
                }}
              />
            </div>

            <div className="flex flex-col gap-1.5">
              <Label htmlFor="login-password">{t('auth.field.password')}</Label>
              <Input
                id="login-password"
                name="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                onInput={(e) => e.currentTarget.setCustomValidity('')}
                onInvalid={(e) => {
                  if (e.currentTarget.validity.valueMissing) {
                    e.currentTarget.setCustomValidity(t('auth.error.passwordRequired'));
                  }
                }}
              />
            </div>

            <Button
              type="submit"
              size="lg"
              disabled={working}
              data-testid="login-submit"
              className="mt-1 w-full bg-brand text-white hover:bg-brand/90"
            >
              {working && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {working ? t('auth.login.submitting') : t('auth.login.title')}
            </Button>
          </form>
        </CardContent>
        <CardFooter className="justify-center border-t border-rule">
          <p className="text-sm text-ink-2">
            {t('auth.login.noAccount')}{' '}
            <Link
              to="/register"
              className="focus-ring rounded-sm font-medium text-ink-2 underline underline-offset-4 hover:text-ink"
            >
              {t('auth.register.title')}
            </Link>
          </p>
        </CardFooter>
      </Card>

      {!demo && (
        <>
          <p className="mt-8 text-center text-xs text-ink-3">{t('auth.login.pilotBody')}</p>
          <Link
            to="/upload"
            className="focus-ring mt-1 rounded-sm text-sm font-medium text-ink-2 underline underline-offset-4 hover:text-ink"
          >
            {t('auth.login.pilotLink')}
          </Link>
        </>
      )}
      <LanguageSwitch className="mt-8" />
    </main>
  );
}
