import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { RequireAuth, resetAuthCache } from '@/components/auth/RequireAuth';
import { ApiError, type AuthSession } from '@/api';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    authMe: vi.fn(),
  };
});

import { authMe } from '@/api';

const mockMe = authMe as ReturnType<typeof vi.fn>;

const session: AuthSession = {
  user: { id: 'u-1', name: 'Kim Käufer', email: 'kim@example.example.com', role: 'admin' },
};

/** Stub /login route that renders the preserved `from` state for assertions. */
function LoginProbe() {
  const location = useLocation();
  const state = location.state as { from?: unknown } | null;
  return (
    <p data-testid="login-probe">
      {typeof state?.from === 'string' && state.from ? state.from : 'no-from'}
    </p>
  );
}

function renderGuarded(initialEntries: string[]) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <Routes>
        <Route path="/login" element={<LoginProbe />} />
        <Route
          path="*"
          element={
            <RequireAuth>
              <p data-testid="guarded">Geschützter Bereich</p>
            </RequireAuth>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockMe.mockReset();
  resetAuthCache();
});

describe('RequireAuth', () => {
  it('shows the German loading state while the session is being checked', async () => {
    let resolveMe: (value: AuthSession) => void = () => {};
    mockMe.mockReturnValue(
      new Promise<AuthSession>((resolve) => {
        resolveMe = resolve;
      }),
    );
    renderGuarded(['/review']);

    expect(screen.getByTestId('require-auth-loading')).toHaveTextContent('Wird geladen …');
    expect(screen.queryByTestId('guarded')).not.toBeInTheDocument();

    resolveMe(session);
    await waitFor(() => {
      expect(screen.getByTestId('guarded')).toBeInTheDocument();
    });
  });

  it('redirects a 401 to /login and preserves the intended location as from state', async () => {
    mockMe.mockRejectedValue(new ApiError(401, 'Nicht angemeldet.'));
    renderGuarded(['/review?pipeline=42']);

    await waitFor(() => {
      expect(screen.getByTestId('login-probe')).toBeInTheDocument();
    });
    expect(screen.getByTestId('login-probe')).toHaveTextContent('/review?pipeline=42');
    expect(screen.queryByTestId('guarded')).not.toBeInTheDocument();
  });

  it('redirects a server error (500) to /login too — a logged-out visitor must never see the shell', async () => {
    mockMe.mockRejectedValue(new ApiError(500, 'Serverfehler'));
    renderGuarded(['/home']);

    await waitFor(() => {
      expect(screen.getByTestId('login-probe')).toBeInTheDocument();
    });
    expect(screen.getByTestId('login-probe')).toHaveTextContent('/home');
    expect(screen.queryByTestId('guarded')).not.toBeInTheDocument();
  });

  it('redirects a rate limit (429) to /login instead of rendering the shell', async () => {
    mockMe.mockRejectedValue(new ApiError(429, 'too many auth attempts'));
    renderGuarded(['/home']);

    await waitFor(() => {
      expect(screen.getByTestId('login-probe')).toBeInTheDocument();
    });
    expect(screen.getByTestId('login-probe')).toHaveTextContent('/home');
    expect(screen.queryByTestId('guarded')).not.toBeInTheDocument();
  });

  it('reuses the cached session on a second mount (no repeated authMe call)', async () => {
    mockMe.mockResolvedValue(session);
    const first = renderGuarded(['/home']);
    await waitFor(() => {
      expect(screen.getByTestId('guarded')).toBeInTheDocument();
    });
    expect(mockMe).toHaveBeenCalledTimes(1);

    first.unmount();
    mockMe.mockReset(); // a second call would now reject, proving the cache short-circuits
    renderGuarded(['/preisspiegel']);
    await waitFor(() => {
      expect(screen.getByTestId('guarded')).toBeInTheDocument();
    });
    expect(mockMe).not.toHaveBeenCalled();
  });

  it('renders children on a successful session check', async () => {
    mockMe.mockResolvedValue(session);
    renderGuarded(['/review']);

    await waitFor(() => {
      expect(screen.getByTestId('guarded')).toBeInTheDocument();
    });
    expect(screen.getByTestId('guarded')).toHaveTextContent('Geschützter Bereich');
    expect(screen.queryByTestId('login-probe')).not.toBeInTheDocument();
  });

  it('renders children on a network error (status 0) so offline dev does not bounce to /login', async () => {
    mockMe.mockRejectedValue(new ApiError(0, 'network'));
    renderGuarded(['/review']);

    await waitFor(() => {
      expect(screen.getByTestId('guarded')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('login-probe')).not.toBeInTheDocument();
  });
});
