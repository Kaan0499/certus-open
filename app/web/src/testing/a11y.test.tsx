import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import axe from 'axe-core';
import { LoginScreen } from '@/screens/auth/LoginScreen';
import { HomeScreen } from '@/screens/home/HomeScreen';
import { UploadScreen } from '@/screens/upload/UploadScreen';
import { PlansScreen } from '@/screens/billing/PlansScreen';
import { TooltipProvider } from '@/components/ui/tooltip';
import { usePipeline, type PipelineContextValue } from '@/state/PipelineContext';
import type { SubscriptionState } from '@/api';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: vi.fn(),
}));

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  // Values live inside the factory: vi.mock factories are hoisted and run
  // during import resolution, before this module's own consts initialize.
  const plans = {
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
  const sub: SubscriptionState = {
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
  return {
    ...mod,
    fetchVault: vi.fn().mockResolvedValue({ records: [] }),
    fetchBillingPlans: vi.fn().mockResolvedValue(plans),
    fetchSubscription: vi.fn().mockResolvedValue(sub),
  };
});

function pipelineMock(overrides: Partial<PipelineContextValue> = {}): PipelineContextValue {
  return {
    tender: null,
    status: null,
    review: null,
    preisspiegel: null,
    loading: false,
    working: false,
    error: null,
    errorDetail: null,
    stage: null,
    halted: false,
    report: null,
    pricedLv: null,
    suppliers: [],
    blocked: false,
    approvedBy: null,
    approvedAt: null,
    exportReady: false,
    upload: vi.fn(async () => null),
    importTender: vi.fn(async () => null),
    run: vi.fn(async () => null),
    applyVaultFills: vi.fn(async () => null),
    approve: vi.fn(async () => false),
    exportOnlv: vi.fn(async () => null),
    refresh: vi.fn(async () => undefined),
    openTender: vi.fn(),
    clear: vi.fn(),
    ...overrides,
  };
}

function renderWithProviders(ui: React.ReactElement, route = '/') {
  return render(
    <TooltipProvider>
      <MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>
    </TooltipProvider>,
  );
}

/**
 * jsdom implements no layout engine, so two rule families cannot be judged
 * here and are disabled for this gate only:
 * - color-contrast: needs computed foreground/background colors on real
 *   rendered geometry; jsdom never lays out, every check would be a guess.
 * - target-size: needs real hit-area rectangles from layout, same reason.
 * The gate then asserts zero critical/serious violations on document.body.
 */
async function expectNoBlockingViolations() {
  const { violations } = await axe.run(document.body, {
    rules: {
      'color-contrast': { enabled: false },
      'target-size': { enabled: false },
    },
  });
  const blocking = violations
    .filter((v) => v.impact === 'critical' || v.impact === 'serious')
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`);
  expect(blocking).toEqual([]);
}

beforeEach(() => {
  vi.mocked(usePipeline).mockReturnValue(pipelineMock());
});

describe('a11y gate (axe-core, critical/serious)', () => {
  it('LoginScreen has no blocking violations', async () => {
    renderWithProviders(<LoginScreen />, '/login');
    await expectNoBlockingViolations();
  });

  it('HomeScreen empty state has no blocking violations', async () => {
    renderWithProviders(<HomeScreen />, '/home');
    await expectNoBlockingViolations();
  });

  it('UploadScreen has no blocking violations', async () => {
    renderWithProviders(<UploadScreen />, '/upload');
    await expectNoBlockingViolations();
  });

  it('PlansScreen has no blocking violations', async () => {
    renderWithProviders(<PlansScreen />, '/billing');
    await expectNoBlockingViolations();
  });
});
