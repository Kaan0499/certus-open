import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { ApiError, authMe, fetchOrgMarket, updateOrgMarket, type AuthSession } from '@/api';
import { resetAuthCache } from '@/components/auth/RequireAuth';
import { TopBar } from '@/components/shell/TopBar';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    authMe: vi.fn(),
    fetchOrgMarket: vi.fn(),
    updateOrgMarket: vi.fn(),
  };
});

const adminSession: AuthSession = {
  user: { id: 'u-1', name: 'Anna Admin', email: 'anna@example.example.com', role: 'admin' },
};

const reviewerSession: AuthSession = {
  user: {
    id: 'u-2',
    name: 'Rudolf Reviewer',
    email: 'rudolf@example.example.com',
    role: 'reviewer',
  },
};

// MarketChip reads the role through the shared session cache in RequireAuth:
// reset it per test so a cached admin session never leaks across tests.
beforeEach(() => {
  resetAuthCache();
  vi.mocked(authMe).mockReset();
  vi.mocked(authMe).mockResolvedValue(adminSession);
});

function renderTopBar() {
  return render(
    <MemoryRouter>
      <TopBar
        title="LV Umbau Bauhof Nord"
        auftraggeber="Stadt Wien"
        sourceDocument="doc_001"
        positionCount={12}
        stage="reconciled"
        halted={false}
      />
    </MemoryRouter>,
  );
}

describe('TopBar - Basis', () => {
  it('renders the tender identity and the stage chip', async () => {
    vi.mocked(fetchOrgMarket).mockResolvedValue({ market: 'at' });
    renderTopBar();
    expect(screen.getByText('LV Umbau Bauhof Nord')).toBeInTheDocument();
    expect(screen.getByText('Stadt Wien')).toBeInTheDocument();
    expect(screen.getByText('12 Pos.')).toBeInTheDocument();
    await screen.findByTestId('topbar-market-chip');
  });

  it('shows the quiet no-tender hint without a title', () => {
    vi.mocked(fetchOrgMarket).mockResolvedValue({ market: 'at' });
    render(
      <MemoryRouter>
        <TopBar
          title={null}
          auftraggeber={null}
          sourceDocument={null}
          positionCount={null}
          stage={null}
          halted={false}
        />
      </MemoryRouter>,
    );
    expect(screen.getByText('Kein Angebot geladen')).toBeInTheDocument();
  });
});

describe('TopBar - Markt-Chip', () => {
  beforeEach(() => {
    vi.mocked(fetchOrgMarket).mockReset();
    vi.mocked(updateOrgMarket).mockReset();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders the market chip after the fetch resolves (quiet while loading)', async () => {
    vi.mocked(fetchOrgMarket).mockResolvedValue({ market: 'at' });
    renderTopBar();

    expect(screen.queryByTestId('topbar-market-chip')).not.toBeInTheDocument();
    expect(await screen.findByTestId('topbar-market-chip')).toHaveTextContent('Markt AT');
    expect(fetchOrgMarket).toHaveBeenCalledTimes(1);
    // The role check shares the session call: one authMe per chip mount.
    expect(authMe).toHaveBeenCalledTimes(1);
  });

  it('renders no chip when the market cannot be loaded (ambient, console only)', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.mocked(fetchOrgMarket).mockRejectedValue(new ApiError(404, 'Organisation unbekannt'));
    renderTopBar();

    await waitFor(() => expect(fetchOrgMarket).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByTestId('topbar-market-chip')).not.toBeInTheDocument();
    expect(warn).toHaveBeenCalled();
  });

  it('saves the switched market via PATCH and updates the chip', async () => {
    const user = userEvent.setup();
    vi.mocked(fetchOrgMarket).mockResolvedValue({ market: 'at' });
    vi.mocked(updateOrgMarket).mockResolvedValue({ market: 'de' });
    renderTopBar();

    await user.click(await screen.findByTestId('topbar-market-chip'));
    const dialog = await screen.findByTestId('market-dialog');
    expect(dialog).toHaveTextContent('Österreich');
    expect(dialog).toHaveTextContent('Deutschland');
    // Consequence note: future pipeline runs only, existing ones unaffected.
    expect(dialog).toHaveTextContent('künftige Verarbeitungen');
    expect(dialog).toHaveTextContent('bestehende Verarbeitungen bleiben unverändert');

    await user.click(screen.getByTestId('market-option-de'));
    await user.click(screen.getByRole('button', { name: 'Speichern' }));

    await waitFor(() => expect(updateOrgMarket).toHaveBeenCalledWith({ market: 'de' }));
    await waitFor(() => expect(screen.queryByTestId('market-dialog')).not.toBeInTheDocument());
    expect(screen.getByTestId('topbar-market-chip')).toHaveTextContent('Markt DE');
  });

  it('renders the chip read-only with a quiet hint for non-admin roles (no dialog)', async () => {
    const user = userEvent.setup();
    vi.mocked(authMe).mockResolvedValue(reviewerSession);
    vi.mocked(fetchOrgMarket).mockResolvedValue({ market: 'at' });
    renderTopBar();

    const chip = await screen.findByTestId('topbar-market-chip');
    expect(chip).toHaveTextContent('Markt AT');
    // Quiet read-only hint, not an alarm.
    expect(chip).toHaveAttribute('title', 'Nur Organisations-Admins können den Markt wechseln.');
    await user.click(chip);
    expect(screen.queryByTestId('market-dialog')).not.toBeInTheDocument();
  });

  it('stays quiet (no chip, console only) when the session check fails', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.mocked(authMe).mockRejectedValue(new ApiError(401, 'Nicht angemeldet.'));
    vi.mocked(fetchOrgMarket).mockResolvedValue({ market: 'at' });
    renderTopBar();

    await waitFor(() => expect(authMe).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByTestId('topbar-market-chip')).not.toBeInTheDocument();
    expect(warn).toHaveBeenCalled();
  });

  it('keeps the dialog open and shows the server detail on a 422', async () => {
    const user = userEvent.setup();
    vi.mocked(fetchOrgMarket).mockResolvedValue({ market: 'at' });
    vi.mocked(updateOrgMarket).mockRejectedValue(
      new ApiError(422, 'Ungültiger Markt: nur at oder de'),
    );
    renderTopBar();

    await user.click(await screen.findByTestId('topbar-market-chip'));
    await user.click(screen.getByTestId('market-option-de'));
    await user.click(screen.getByRole('button', { name: 'Speichern' }));

    const error = await screen.findByTestId('market-dialog-error');
    expect(error).toHaveTextContent('Der Markt konnte nicht gespeichert werden.');
    expect(error).toHaveTextContent('Ungültiger Markt: nur at oder de');
    // Dialog stays open so the user can retry; the chip keeps the old market.
    expect(screen.getByTestId('market-dialog')).toBeInTheDocument();
    expect(screen.getByTestId('topbar-market-chip')).toHaveTextContent('Markt AT');
  });
});
