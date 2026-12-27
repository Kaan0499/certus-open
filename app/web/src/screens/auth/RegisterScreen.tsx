import { useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { CircleAlert, Loader2 } from 'lucide-react';
import { ApiError, authRegister } from '@/api/client';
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
import { useDemoStart } from '@/hooks/useDemoStart';
import { lt, t } from '@/lib/i18n';
import { cn } from '@/lib/utils';

/** German error mapping for POST /api/v1/auth/register (backend: routes_auth.py). */
function describeAuthError(err: unknown): { message: string; detail: string | null } {
  if (err instanceof ApiError) {
    if (err.status === 0) {
      return { message: t('common.backendUnavailable'), detail: null };
    }
    if (err.status === 422) return { message: t('auth.register.passwordHint'), detail: null };
    if (err.status === 409) {
      return {
        message: lt(
          'Für diese E-Mail-Adresse gibt es schon ein Konto.',
          'There is already an account with this email address.',
        ),
        detail: null,
      };
    }
    const detail = `Status ${err.status}${err.message ? ` · ${err.message}` : ''}`;
    return { message: t('auth.register.unavailable'), detail };
  }
  return { message: t('error.unexpected'), detail: err instanceof Error ? err.message : null };
}

/**
 * "Konto erstellen" — standalone auth screen (outside the app shell), same
 * signature card as the login. Wired to the typed client calling
 * POST /api/v1/auth/register (routes_auth.py); a created account continues
 * into the first-run onboarding. API and network failures render as honest
 * German error states — no fabricated registration.
 */
export function RegisterScreen() {
  const navigate = useNavigate();
  const { demo } = useDemoMode();
  const { openExample } = useDemoStart();
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [passwordRepeat, setPasswordRepeat] = useState('');
  const [repeatError, setRepeatError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const [authError, setAuthError] = useState<{ message: string; detail: string | null } | null>(
    null,
  );
  const repeatRef = useRef<HTMLInputElement>(null);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (working) return;
    if (password !== passwordRepeat) {
      setRepeatError(t('auth.error.passwordMismatch'));
      repeatRef.current?.focus();
      return;
    }
    setRepeatError(null);
    setAuthError(null);
    setWorking(true);
    try {
      await authRegister({ name: name.trim(), email: email.trim(), password });
      if (demo) await openExample();
      else navigate('/onboarding');
    } catch (err) {
      setAuthError(describeAuthError(err));
    } finally {
      setWorking(false);
    }
  };

  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-paper px-4 py-10">
      <h1 className="sr-only">{t('auth.register.title')}</h1>
      <header className="mb-8">
        <Wordmark />
      </header>

      {demo && <DemoStartButton />}

      <Card className="w-full max-w-md border-rule bg-surface shadow-popover">
        <CardHeader className="gap-1.5">
          <CardTitle className="font-display text-lg font-semibold text-ink">
            {t('auth.register.title')}
          </CardTitle>
          <CardDescription className="text-sm text-ink-2">
            {t('auth.register.description')}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4 pb-4">
          {authError && (
            <Alert variant="destructive" data-testid="register-error">
              <CircleAlert className="mt-0.5 size-4" aria-hidden />
              <AlertTitle>{authError.message}</AlertTitle>
              {authError.detail && (
                <AlertDescription className="data-number">{authError.detail}</AlertDescription>
              )}
            </Alert>
          )}

          <form className="flex flex-col gap-4" onSubmit={handleSubmit}>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="register-name">{t('auth.field.name')}</Label>
              <Input
                id="register-name"
                name="name"
                type="text"
                autoComplete="name"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                onInput={(e) => e.currentTarget.setCustomValidity('')}
                onInvalid={(e) => {
                  if (e.currentTarget.validity.valueMissing) {
                    e.currentTarget.setCustomValidity(t('auth.error.nameRequired'));
                  }
                }}
              />
            </div>

            <div className="flex flex-col gap-1.5">
              <Label htmlFor="register-email">{t('auth.field.email')}</Label>
              <Input
                id="register-email"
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
              <Label htmlFor="register-password">{t('auth.field.password')}</Label>
              <Input
                id="register-password"
                name="password"
                type="password"
                autoComplete="new-password"
                minLength={8}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                onInput={(e) => e.currentTarget.setCustomValidity('')}
                onInvalid={(e) => {
                  const el = e.currentTarget;
                  if (el.validity.valueMissing) {
                    el.setCustomValidity(t('auth.error.passwordRequired'));
                  } else if (el.validity.tooShort) {
                    el.setCustomValidity(t('auth.error.passwordShort'));
                  }
                }}
              />
              <p className="text-xs text-ink-3">{t('auth.register.passwordHint')}</p>
            </div>

            <div className="flex flex-col gap-1.5">
              <Label htmlFor="register-password-repeat">{t('auth.field.passwordRepeat')}</Label>
              <Input
                ref={repeatRef}
                id="register-password-repeat"
                name="passwordRepeat"
                type="password"
                autoComplete="new-password"
                required
                aria-invalid={repeatError ? true : undefined}
                aria-describedby={repeatError ? 'password-repeat-error' : undefined}
                value={passwordRepeat}
                onChange={(e) => {
                  setPasswordRepeat(e.target.value);
                  if (e.target.value === password) setRepeatError(null);
                }}
                onInput={(e) => e.currentTarget.setCustomValidity('')}
                onInvalid={(e) => {
                  if (e.currentTarget.validity.valueMissing) {
                    e.currentTarget.setCustomValidity(t('auth.error.repeatRequired'));
                  }
                }}
                className={cn(repeatError && 'border-ko focus-visible:ring-ko')}
              />
              {repeatError && (
                <p id="password-repeat-error" className="text-xs text-ko" role="alert">
                  {repeatError}
                </p>
              )}
            </div>

            <Button
              type="submit"
              size="lg"
              disabled={working}
              data-testid="register-submit"
              className="mt-1 w-full bg-brand text-white hover:bg-brand/90"
            >
              {working && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {working ? t('auth.register.submitting') : t('auth.register.title')}
            </Button>
          </form>
        </CardContent>
        <CardFooter className="justify-center border-t border-rule">
          <p className="text-sm text-ink-2">
            {t('auth.register.hasAccount')}{' '}
            <Link
              to="/login"
              className="focus-ring rounded-sm font-medium text-ink-2 underline underline-offset-4 hover:text-ink"
            >
              {t('auth.login.title')}
            </Link>
          </p>
        </CardFooter>
      </Card>
      <LanguageSwitch className="mt-8" />
    </main>
  );
}
