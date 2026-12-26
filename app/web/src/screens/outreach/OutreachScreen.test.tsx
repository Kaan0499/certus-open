import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { OutreachScreen } from './OutreachScreen';
import { ApiError } from '@/api';
import type { OutboxOverviewResponse } from '@/api';
import { TooltipProvider } from '@/components/ui/tooltip';
import { usePipeline, type PipelineContextValue } from '@/state/PipelineContext';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: vi.fn(),
}));

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchPricingRfqDrafts: vi.fn(),
    fetchPipelineRequests: vi.fn(),
    fetchEmailOutbox: vi.fn(),
    sendReminder: vi.fn(),
  };
});

import { fetchEmailOutbox, fetchPipelineRequests, fetchPricingRfqDrafts } from '@/api';

const mockDrafts = fetchPricingRfqDrafts as ReturnType<typeof vi.fn>;
const mockRequests = fetchPipelineRequests as ReturnType<typeof vi.fn>;
const mockOutbox = fetchEmailOutbox as ReturnType<typeof vi.fn>;

const OUTBOX: OutboxOverviewResponse = {
  entries: [
    {
      id: 'e1',
      request_id: 'r1',
      pipeline_id: 'p1',
      status: 'queued',
      email_to: 'a@example.com',
      email_subject: 'Preisanfrage LV-42',
      dedup_key: null,
      attempts: 0,
      error_text: null,
      dispatched_at: null,
      created_at: '2026-09-14T07:00:00Z',
    },
    {
      id: 'e2',
      request_id: 'r2',
      pipeline_id: 'p1',
      status: 'queued',
      email_to: 'b@example.com',
      email_subject: 'Preisanfrage LV-43',
      dedup_key: null,
      attempts: 0,
      error_text: null,
      dispatched_at: null,
      created_at: '2026-09-14T07:05:00Z',
    },
    {
      id: 'e3',
      request_id: 'r3',
      pipeline_id: 'p1',
      status: 'failed',
      email_to: 'c@example.com',
      email_subject: 'Preisanfrage LV-44',
      dedup_key: null,
      attempts: 3,
      error_text: 'SMTP unreachable',
      dispatched_at: null,
      created_at: '2026-09-14T07:10:00Z',
    },
  ],
  total: 3,
  dispatch_enabled: false,
};

function renderScreen() {
  return render(
    <MemoryRouter>
      <TooltipProvider>
        <OutreachScreen />
      </TooltipProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockDrafts.mockResolvedValue({ drafts: [] });
  mockRequests.mockResolvedValue({ requests: [] });
});

describe('OutreachScreen drafts section', () => {
  it('links the empty drafts state to the pricing screen', async () => {
    mockOutbox.mockResolvedValue({ entries: [], total: 0, dispatch_enabled: false });
    vi.mocked(usePipeline).mockReturnValue({
      tender: { tender_id: 't-1' },
      status: null,
      loading: false,
      working: false,
      refresh: vi.fn(),
    } as unknown as PipelineContextValue);
    renderScreen();

    expect(await screen.findByText('Keine offenen Entwürfe')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Preisfindung öffnen' })).toBeInTheDocument();
  });
});

describe('OutreachScreen outbox section', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('shows queued and failed counts with a gated dispatch affordance', async () => {
    mockOutbox.mockResolvedValue(OUTBOX);
    vi.mocked(usePipeline).mockReturnValue({
      tender: { tender_id: 't-1' },
      status: null,
      loading: false,
      working: false,
      refresh: vi.fn(),
      request_ids: [],
    } as unknown as PipelineContextValue);
    renderScreen();

    expect(await screen.findByTestId('outreach-outbox-section')).toBeInTheDocument();
    expect(screen.getByText('Wartend')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument();
    expect(screen.getByText(/Fehlgeschlagen/)).toBeInTheDocument();
    expect(screen.getByText('1')).toBeInTheDocument();

    const gate = screen.getByTestId('outreach-dispatch-gate');
    const button = gate.querySelector('button');
    expect(button).not.toBeNull();
    expect(button).toBeDisabled();
  });

  it('keeps the dispatch affordance disabled and explains the operator gate', async () => {
    mockOutbox.mockResolvedValue({ ...OUTBOX, dispatch_enabled: true });
    vi.mocked(usePipeline).mockReturnValue({
      tender: { tender_id: 't-1' },
      status: null,
      loading: false,
      working: false,
      refresh: vi.fn(),
    } as unknown as PipelineContextValue);
    renderScreen();

    await waitFor(() => {
      expect(mockOutbox).toHaveBeenCalledTimes(1);
    });
    const gate = await screen.findByTestId('outreach-dispatch-gate');
    expect(gate.querySelector('button')).toBeDisabled();

    await userEvent.hover(gate);
    expect(
      await screen.findByText('Versand erfolgt durch den Operator.', {}, { timeout: 2000 }),
    ).toBeInTheDocument();
    await userEvent.unhover(gate);
  });

  it('shows the disabled-gate tooltip wording when dispatch is off', async () => {
    mockOutbox.mockResolvedValue(OUTBOX);
    vi.mocked(usePipeline).mockReturnValue({
      tender: { tender_id: 't-1' },
      status: null,
      loading: false,
      working: false,
      refresh: vi.fn(),
    } as unknown as PipelineContextValue);
    renderScreen();

    const gate = await screen.findByTestId('outreach-dispatch-gate');
    await userEvent.hover(gate);
    expect(
      await screen.findByText('Versand ist für diesen Bereich deaktiviert', {}, { timeout: 2000 }),
    ).toBeInTheDocument();
    await userEvent.unhover(gate);
  });

  it('fetches the outbox once per load, never on a background poll', async () => {
    mockOutbox.mockResolvedValue(OUTBOX);
    const refresh = vi.fn();
    vi.mocked(usePipeline).mockReturnValue({
      tender: { tender_id: 't-1' },
      status: null,
      loading: false,
      working: false,
      refresh,
    } as unknown as PipelineContextValue);
    renderScreen();

    await waitFor(() => {
      expect(mockOutbox).toHaveBeenCalledTimes(1);
    });
    await userEvent.click(screen.getByRole('button', { name: 'Aktualisieren' }));
    await waitFor(() => {
      expect(mockOutbox).toHaveBeenCalledTimes(2);
    });
    // No background poll: counts stay put without further fetches.
    await new Promise((r) => setTimeout(r, 400));
    expect(mockOutbox).toHaveBeenCalledTimes(2);
  });

  it('renders the honest error state when the outbox fails to load', async () => {
    mockOutbox.mockRejectedValue(new ApiError(500, 'boom'));
    vi.mocked(usePipeline).mockReturnValue({
      tender: { tender_id: 't-1' },
      status: null,
      loading: false,
      working: false,
      refresh: vi.fn(),
    } as unknown as PipelineContextValue);
    renderScreen();

    expect(
      await screen.findByText('Der Postausgang konnte nicht geladen werden.'),
    ).toBeInTheDocument();
    expect(screen.getByText('boom')).toBeInTheDocument();
  });

  it('renders the empty state when no emails are queued', async () => {
    mockOutbox.mockResolvedValue({ entries: [], total: 0, dispatch_enabled: false });
    vi.mocked(usePipeline).mockReturnValue({
      tender: { tender_id: 't-1' },
      status: null,
      loading: false,
      working: false,
      refresh: vi.fn(),
    } as unknown as PipelineContextValue);
    renderScreen();

    expect(await screen.findByText('Keine E-Mails in der Warteschlange.')).toBeInTheDocument();
  });
});
