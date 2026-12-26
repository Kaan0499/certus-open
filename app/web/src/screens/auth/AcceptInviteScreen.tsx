import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { CircleAlert, Loader2 } from 'lucide-react';
import { ApiError, acceptTeamInvite } from '@/api/client';
import { Wordmark } from '@/components/brand/Wordmark';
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
import { de, t } from '@/lib/i18n';

function describeAcceptError(err: unknown): { message: string; detail: string | null } {
  if (err instanceof ApiError) {
    if (err.status === 410 || err.status === 400) {
      return { message: de['auth.accept.invalid'], detail: null };
    }
    return { message: err.message, detail: null };
  }
  return { message: de['error.unexpected'], detail: err instanceof Error ? err.message : null };
}

/**
 * "Einladung annehmen" — public screen behind the invite email link
 * (/invite/accept?token=...): mints the account (password set here) and
 * lands signed-in on /upload. 400/410 render the honest invalid-invite
 * state; no fabricated success.
 */
export function AcceptInviteScreen() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const token = params.get('token') ?? '';
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [working, setWorking] = useState(false);
  const [acceptError, setAcceptError] = useState<{ message: string; detail: string | null } | null>(
    null,
  );

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (working) return;
    setAcceptError(null);
    setWorking(true);
    try {
      const result = await acceptTeamInvite({
        token: token.trim(),
        name: name.trim() || undefined,
        password,
      });
      navigate(result.status === 'accepted' ? '/upload' : '/login');
    } catch (err) {
      setAcceptError(describeAcceptError(err));
    } finally {
      setWorking(false);
    }
  };

  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-paper px-4 py-10">
      <h1 className="sr-only">{t('auth.accept.title')}</h1>
      <header className="mb-8">
        <Wordmark />
      </header>

      <Card
        className="w-full max-w-md border-rule bg-surface shadow-popover"
        data-testid="accept-invite-card"
      >
        <CardHeader className="gap-1.5">
          <CardTitle className="font-display text-lg font-semibold text-ink">
            {t('auth.accept.title')}
          </CardTitle>
          <CardDescription className="text-sm text-ink-2">
            {t('auth.accept.description')}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {!token ? (
            <Alert variant="destructive" data-testid="accept-invite-error">
              <CircleAlert className="mt-0.5 size-4" aria-hidden />
              <AlertTitle>{de['auth.accept.invalid']}</AlertTitle>
            </Alert>
          ) : (
            <>
              {acceptError && (
                <Alert variant="destructive" data-testid="accept-invite-error">
                  <CircleAlert className="mt-0.5 size-4" aria-hidden />
                  <AlertTitle>{acceptError.message}</AlertTitle>
                  {acceptError.detail && (
                    <AlertDescription className="data-number">
                      {acceptError.detail}
                    </AlertDescription>
                  )}
                </Alert>
              )}
              <form className="flex flex-col gap-4" onSubmit={handleSubmit}>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="accept-name">{t('auth.accept.name')}</Label>
                  <Input
                    id="accept-name"
                    name="name"
                    autoComplete="name"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                  />
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="accept-password">{t('auth.field.password')}</Label>
                  <Input
                    id="accept-password"
                    name="password"
                    type="password"
                    autoComplete="new-password"
                    required
                    minLength={8}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                  />
                </div>
                <Button
                  type="submit"
                  size="lg"
                  disabled={working}
                  data-testid="accept-invite-submit"
                  className="mt-1 w-full bg-brand text-white hover:bg-brand/90"
                >
                  {working && <Loader2 className="size-4 animate-spin" aria-hidden />}
                  {working ? t('auth.accept.submitting') : t('auth.accept.submit')}
                </Button>
              </form>
            </>
          )}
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
    </main>
  );
}
