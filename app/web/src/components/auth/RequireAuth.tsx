import { useEffect, useState, type ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { ApiError, authMe, type AuthSession } from '@/api';

type AuthCheckState = 'checking' | 'authed' | 'anonymous' | 'offline';

/**
 * Verified-session cache. The backend rate-limits /api/v1/auth/* to 10
 * requests/min per client IP (app/api/security.py), so the gate must not
 * re-verify the session on every route mount (React StrictMode double-mounts
 * in dev). Only SUCCESS is cached: a 401 is never cached, so the gate keeps
 * redirecting until a real login succeeds. The resolved session is cached
 * with the check, and concurrent callers share the in-flight promise via
 * getAuthSession(), so feature consumers (the MarketChip admin check) read
 * the role from the SAME single call per session.
 */
const AUTH_CACHE_TTL_MS = 10 * 60 * 1000;
let authCache: { at: number; session: AuthSession } | null = null;
let authInFlight: Promise<AuthSession> | null = null;

/** Test hook + login screens: forget the verified-session cache. */
export function resetAuthCache(): void {
  authCache = null;
  authInFlight = null;
}

/**
 * GET /api/v1/auth/me, deduped to one request per session: a fresh cache hit
 * resolves synchronously, concurrent callers (route gates, the MarketChip
 * role check) share the in-flight promise. Only success is cached (TTL
 * above); a rejection is never cached so the gate keeps redirecting.
 */
export function getAuthSession(): Promise<AuthSession> {
  if (authCache && Date.now() - authCache.at < AUTH_CACHE_TTL_MS) {
    return Promise.resolve(authCache.session);
  }
  if (authInFlight == null) {
    authInFlight = authMe()
      .then((session) => {
        authCache = { at: Date.now(), session };
        return session;
      })
      .finally(() => {
        authInFlight = null;
      });
  }
  return authInFlight;
}

/**
 * Route guard for session-protected surfaces. Calls GET /api/v1/auth/me
 * (HttpOnly certus_session cookie) once per browser session (cached) and
 * gates the children:
 * - any API response other than success (401 anonymous, 429 rate limit,
 *   5xx backend error) → redirect to /login. A logged-out visitor must
 *   NEVER see the app shell ("Nicht angemeldet" inside the layout) — the
 *   login screen is public and degrades with its own honest error.
 * - status 0 (network error / timeout) → tolerant: render children so
 *   local dev without a backend does not bounce out of the app.
 * The success cache keeps authMe at ~1 call per page session, far under
 * the backend's /api/v1/auth/* rate limit (10/min per IP).
 */
export function RequireAuth({ children }: { children: ReactNode }) {
  const location = useLocation();
  const [state, setState] = useState<AuthCheckState>('checking');

  useEffect(() => {
    if (authCache && Date.now() - authCache.at < AUTH_CACHE_TTL_MS) {
      setState('authed');
      return;
    }
    let cancelled = false;
    getAuthSession()
      .then(() => {
        if (cancelled) return;
        setState('authed');
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 0) {
          setState('offline');
        } else {
          setState('anonymous');
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (state === 'checking') {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <p className="text-sm text-ink-2" data-testid="require-auth-loading">
          Wird geladen …
        </p>
      </div>
    );
  }
  if (state === 'anonymous') {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }
  // 'authed' and 'offline' both render the guarded children.
  return <>{children}</>;
}
