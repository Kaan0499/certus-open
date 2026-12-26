import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { PlansScreen } from './PlansScreen';
import { ApiError } from '@/api';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchBillingPlans: vi.fn(),
    fetchSubscription: vi.fn(),
    fetchPortalLink: vi.fn(),
    startCheckout: vi.fn(),
  };
});

import { fetchBillingPlans, fetchSubscription } from '@/api';

const mockPlans = fetchBillingPlans as ReturnType<typeof vi.fn>;
const mockSubscription = fetchSubscription as ReturnType<typeof vi.fn>;

function renderScreen() {
  return render(
    <MemoryRouter>
      <PlansScreen />
    </MemoryRouter>,
  );
}

const PLANS = {
  plans: [
    {
      name: 'starter',
      display_name: 'Certus Starter',
      monthly_amount_cents: 19900,
      currency: 'eur',
      included_tenders: 10,
      overage_per_tender_cents: 4900,
      features: ['onlv_import', 'pipeline'],
      configured_price_id: true,
    },
    {
      name: 'pro',
      display_name: 'Certus Pro',
      monthly_amount_cents: 29900,
      currency: 'eur',
      included_tenders: 50,
      overage_per_tender_cents: 3900,
      features: ['onlv_import', 'pipeline', 'gaeb_export'],
      configured_price_id: false,
    },
  ],
};

const SUB = {
  org_id: 'org-1',
  plan: 'starter',
  status: 'active',
  current_period_end: '2026-10-01T00:00:00Z',
  dunning: { failed_payment_count: 0, next_retry_at: null, exhausted: false },
  entitlements: {
    features: ['onlv_import'],
    included_tenders: 10,
    used_tenders: 3,
    overage_tenders: 0,
    overage_allowed: true,
    service_active: true,
  },
};

beforeEach(() => {
  vi.clearAllMocks();
  mockPlans.mockResolvedValue(PLANS);
});

describe('PlansScreen', () => {
  it('renders the plan catalogue with prices and the current subscription', async () => {
    mockSubscription.mockResolvedValue(SUB);
    renderScreen();

    await waitFor(() => {
      expect(screen.getByText('Certus Starter')).toBeInTheDocument();
    });
    expect(screen.getByText('Certus Pro')).toBeInTheDocument();
    expect(screen.getByText('199,00 €')).toBeInTheDocument();
    expect(screen.getByText(/3\/10/)).toBeInTheDocument();
  });

  it('shows an honest disabled state when the billing flag is off (404)', async () => {
    mockSubscription.mockRejectedValue(new ApiError(404, 'Abrechnung deaktiviert.'));
    renderScreen();

    await waitFor(() => {
      expect(
        screen.getByText(/Abrechnung ist für Ihre Organisation derzeit deaktiviert/),
      ).toBeInTheDocument();
    });
    expect(screen.getByText('Certus Starter')).toBeInTheDocument();
  });

  it('shows a German network error when the server is unreachable', async () => {
    mockSubscription.mockRejectedValue(new ApiError(0, 'network'));
    renderScreen();

    await waitFor(() => {
      expect(screen.getByText('Der Certus-Server ist nicht erreichbar.')).toBeInTheDocument();
    });
  });

  it('offers a retry from the subscription error state', async () => {
    const user = userEvent.setup();
    mockSubscription.mockRejectedValue(new ApiError(500, 'boom'));
    renderScreen();

    await waitFor(() => {
      expect(screen.getByText('Abo-Status konnte nicht geladen werden.')).toBeInTheDocument();
    });
    await user.click(screen.getByRole('button', { name: 'Erneut versuchen' }));
    await waitFor(() => {
      expect(mockSubscription).toHaveBeenCalledTimes(2);
    });
  });

  it('shows an actionable empty state when the plan catalogue fails to load', async () => {
    const user = userEvent.setup();
    mockPlans.mockRejectedValue(new ApiError(500, 'boom'));
    mockSubscription.mockResolvedValue(SUB);
    renderScreen();

    await waitFor(() => {
      expect(screen.getByTestId('plans-empty')).toBeInTheDocument();
    });
    expect(screen.getByText('Keine Einträge')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Erneut versuchen' }));
    await waitFor(() => {
      expect(mockPlans).toHaveBeenCalledTimes(2);
    });
  });
});
