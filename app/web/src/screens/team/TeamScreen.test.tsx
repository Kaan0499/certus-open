import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { TeamScreen } from './TeamScreen';
import { ApiError } from '@/api';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchTeamMembers: vi.fn(),
    fetchTeamInvites: vi.fn(),
    createTeamInvite: vi.fn(),
    updateTeamMember: vi.fn(),
    revokeTeamInvite: vi.fn(),
  };
});

import { createTeamInvite, fetchTeamInvites, fetchTeamMembers } from '@/api';

const mockMembers = fetchTeamMembers as ReturnType<typeof vi.fn>;
const mockInvites = fetchTeamInvites as ReturnType<typeof vi.fn>;
const mockCreateInvite = createTeamInvite as ReturnType<typeof vi.fn>;

const MEMBERS = {
  members: [
    {
      id: 'usr_1',
      name: 'Hans Müller',
      email: 'hans@baumeister.example.com',
      role: 'admin',
      is_active: true,
      created_at: '2026-09-01T08:00:00Z',
    },
    {
      id: 'usr_2',
      name: 'Anna Kalkulatorin',
      email: 'anna@baumeister.example.com',
      role: 'estimator',
      is_active: true,
      created_at: '2026-09-10T08:00:00Z',
    },
  ],
};

const INVITES = {
  invites: [
    {
      id: 'inv_1',
      email: 'neu@baumeister.example.com',
      role: 'reviewer',
      status: 'pending',
      invited_by: 'usr_1',
      created_at: '2026-09-11T08:00:00Z',
      expires_at: '2026-09-18T08:00:00Z',
      accepted_at: null,
    },
  ],
};

function renderScreen() {
  return render(
    <MemoryRouter>
      <TeamScreen />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockMembers.mockResolvedValue(MEMBERS);
  mockInvites.mockResolvedValue(INVITES);
});

describe('TeamScreen', () => {
  it('renders the members ledger with role chips and status', async () => {
    renderScreen();

    await waitFor(() => {
      expect(screen.getByText('Hans Müller')).toBeInTheDocument();
    });

    const annaRow = screen.getByText('anna@baumeister.example.com').closest('tr');
    expect(annaRow).not.toBeNull();
    expect(annaRow).toHaveTextContent('Kalkulator');
    expect(annaRow).toHaveTextContent('Aktiv');

    const hansRow = screen.getByText('hans@baumeister.example.com').closest('tr');
    expect(hansRow).not.toBeNull();
    expect(hansRow).toHaveTextContent('Admin');

    // invites ledger renders alongside
    expect(screen.getByText('neu@baumeister.example.com')).toBeInTheDocument();
    expect(screen.getByText('Ausstehend')).toBeInTheDocument();
  });

  it('opens the invite dialog and creates an invite with the accept link', async () => {
    const user = userEvent.setup();
    mockCreateInvite.mockResolvedValue({
      invite: {
        id: 'inv_2',
        email: 'wizard@baumeister.example.com',
        role: 'estimator',
        status: 'pending',
        invited_by: 'usr_1',
        created_at: '2026-09-12T08:00:00Z',
        expires_at: '2026-09-19T08:00:00Z',
        accepted_at: null,
      },
      accept_token: 'tok_123',
      accept_url: 'http://localhost:5173/invite/accept?token=tok_123',
    });
    renderScreen();

    await waitFor(() => {
      expect(screen.getByText('Hans Müller')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Mitglied einladen' }));
    const dialog = await screen.findByTestId('team-invite-dialog');
    expect(dialog).toBeInTheDocument();

    await user.type(screen.getByLabelText('E-Mail'), 'wizard@baumeister.example.com');
    await user.click(screen.getByRole('button', { name: 'Einladen' }));

    await waitFor(() => {
      expect(mockCreateInvite).toHaveBeenCalledWith({
        email: 'wizard@baumeister.example.com',
        role: 'estimator',
      });
    });
    const link = await screen.findByTestId('team-invite-link');
    expect(link).toHaveValue('http://localhost:5173/invite/accept?token=tok_123');
  });

  it('offers the invite action from the empty invites ledger', async () => {
    const user = userEvent.setup();
    mockInvites.mockResolvedValue({ invites: [] });
    renderScreen();

    await waitFor(() => {
      expect(screen.getByText('Keine Einladungen')).toBeInTheDocument();
    });

    // Members header CTA + the empty-state CTA of the invites ledger.
    const inviteButtons = screen.getAllByRole('button', { name: 'Mitglied einladen' });
    expect(inviteButtons).toHaveLength(2);

    await user.click(inviteButtons[1]);
    expect(await screen.findByTestId('team-invite-dialog')).toBeInTheDocument();
  });

  it('shows the 403 blankslate for non-admin members', async () => {
    mockMembers.mockRejectedValue(
      new ApiError(403, 'Nur Organisations-Admins dürfen diese Aktion ausführen.'),
    );
    mockInvites.mockRejectedValue(
      new ApiError(403, 'Nur Organisations-Admins dürfen diese Aktion ausführen.'),
    );
    renderScreen();

    await waitFor(() => {
      expect(screen.getByTestId('team-403')).toBeInTheDocument();
    });
    expect(screen.getByText('Kein Zugriff auf die Teamverwaltung')).toBeInTheDocument();
    // no ledger, no actions
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Mitglied einladen' })).not.toBeInTheDocument();
  });

  it('shows a German network error when the server is unreachable', async () => {
    mockMembers.mockRejectedValue(new ApiError(0, 'network'));
    renderScreen();

    await waitFor(() => {
      const banners = screen.getAllByText(/Der Certus-Server ist nicht erreichbar\./);
      expect(banners.length).toBeGreaterThan(0);
    });
  });
});
