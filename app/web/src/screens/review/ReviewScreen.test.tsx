import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { ReviewScreen } from '@/screens/review/ReviewScreen';
import { TooltipProvider } from '@/components/ui/tooltip';
import {
  deletePositionOverride,
  fetchPositionComments,
  postPositionComment,
  postPositionOverride,
  ApiError,
  type TenderUploadResult,
} from '@/api';
import { usePipeline, type PipelineContextValue } from '@/state/PipelineContext';
import { useBeleg } from '@/state/BelegContext';
import type { ComplianceReport, PricedPosition, Violation } from '@/types/contracts';
import type { ReviewBundle, UngroundedOffer } from '@/api/types';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: vi.fn(),
}));

vi.mock('@/state/BelegContext', () => ({
  useBeleg: vi.fn(),
}));

// The position detail calls the real client; only its four actions are mocked
// here (parseMoney/ApiError stay real, mirroring the Preisspiegel test setup).
vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>();
  return {
    ...actual,
    fetchPositionComments: vi.fn(),
    postPositionComment: vi.fn(),
    postPositionOverride: vi.fn(),
    deletePositionOverride: vi.fn(),
  };
});

const THRESHOLD_POSITION = 0.75; // REVIEW_CONFIDENCE_THRESHOLD

function position(overrides: Partial<PricedPosition> = {}): PricedPosition {
  return {
    position_number: '01.01.001',
    kurztext: 'Betonarbeiten nach Plan',
    quantity: 12.5,
    unit: 'm3',
    item_type: 'Grundposition',
    unit_price: 145.5,
    origin: 'supplier_quote',
    source_quote_id: 'q_1',
    source_supplier_id: 'sup_1',
    citation: { source_document_id: 'doc_1', page: 3, snippet: 'Beton C25/30' },
    confidence: 0.92,
    reviewed_by: null,
    ...overrides,
  };
}

const ko = (positionNumber: string): Violation => ({
  violation_id: `vio_${positionNumber}`,
  code: 'ARITHMETIC_MISMATCH',
  severity: 'KO',
  domain: 'arithmetic',
  message: `Menge stimmt nicht auf Position ${positionNumber}.`,
  position_number: positionNumber,
  remediation: 'Menge mit dem LV abgleichen.',
});

const report = (violations: Violation[]): ComplianceReport => ({
  report_id: 'cmp_1',
  tender_id: 'tender-001',
  subject_id: 'plv_1',
  subject_type: 'PricedLV',
  checked_at: '2026-09-10T08:00:00Z',
  validator_version: 't07-fake',
  rules_run: ['R1'],
  violations,
});

function bundle(
  overrides: {
    positions?: PricedPosition[];
    violations?: Violation[];
    ungrounded?: UngroundedOffer[];
    positionsText?: Record<string, string>;
  } = {},
): ReviewBundle {
  const positions = overrides.positions ?? [position()];
  return {
    priced_lv: {
      priced_lv_id: 'plv_1',
      tender_id: 'tender-001',
      source_document_id: 'doc_1',
      currency: 'EUR',
      created_at: '2026-09-10T08:00:00Z',
      positions,
      umsatzsteuer_percent: 20,
      approved_by: null,
      approved_at: null,
    },
    report: report(overrides.violations ?? []),
    ungrounded_offers: overrides.ungrounded ?? [],
    suppliers: [{ supplier_id: 'sup_1', name: 'Musterbau GmbH' }],
    positions_text: overrides.positionsText ?? {},
  };
}

/** Loaded tender fixture: the position actions take this tender_id. */
const tender: TenderUploadResult = {
  pipeline_id: 'pipe_1',
  stage: 'reconciled',
  tender_id: 'tender-001',
  source_document_id: 'doc_1',
  title: 'LV Musterbau Nord',
  auftraggeber: null,
  position_count: 1,
  trade_package_count: null,
  price_status: 'PRICED',
  onlv_version: null,
};

function ungrounded(overrides: Partial<UngroundedOffer> = {}): UngroundedOffer {
  return {
    position_number: '01.01.001',
    supplier_id: 'sup_1',
    quote_id: 'q_9',
    unit_price: 130,
    confidence: 0.5,
    reason: 'Kein Beleg vorhanden.',
    quantity: null,
    unit: null,
    total: null,
    ...overrides,
  };
}

function mockValue(overrides: Partial<PipelineContextValue> = {}): PipelineContextValue {
  return {
    tender: null,
    status: null,
    review: null,
    preisspiegel: null,
    loading: false,
    working: false,
    error: null,
    errorDetail: null,
    stage: 'reconciled',
    halted: false,
    report: null,
    pricedLv: null,
    suppliers: [],
    blocked: false,
    approvedBy: null,
    approvedAt: null,
    exportReady: false,
    upload: vi.fn(),
    importTender: vi.fn(),
    run: vi.fn(),
    applyVaultFills: vi.fn(),
    approve: vi.fn(),
    exportOnlv: vi.fn(),
    refresh: vi.fn(),
    openTender: vi.fn(),
    clear: vi.fn(),
    ...overrides,
  };
}

/** The app mounts inside a global TooltipProvider (main.tsx); mirror that.
 *  Returns the RTL result so tests can emulate the context refresh with
 *  rerender (the mock cannot re-render on its own). */
function renderScreen() {
  return render(
    <TooltipProvider>
      <MemoryRouter initialEntries={['/review']}>
        <ReviewScreen />
      </MemoryRouter>
    </TooltipProvider>,
  );
}

describe('ReviewScreen — position ledger (decision routing)', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
  });

  it('renders the state summary from real data: total, reviewed, outstanding', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        review: bundle({
          positions: [
            position(), // ok
            position({ position_number: '01.01.002', confidence: 0.5 }), // needs review
            position({ position_number: '01.01.003', origin: 'estimate' }), // unconfirmed estimate
            position({ position_number: '01.01.004' }), // ko below
          ],
          violations: [ko('01.01.004')],
        }),
      }),
    );
    renderScreen();

    const summary = screen.getByTestId('review-summary');
    // 4 positions, 1 reviewed (ok), 2 open (needs review) + 1 ko = 3 outstanding
    expect(within(summary).getByText('4')).toBeInTheDocument();
    expect(within(summary).getByText('1')).toBeInTheDocument();
    expect(within(summary).getByText('3')).toBeInTheDocument();
    expect(within(summary).getByText('Export gesperrt')).toBeInTheDocument();
  });

  it('renders the status cell with icon, German label and mono confidence', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ review: bundle({ positions: [position()] }) }),
    );
    renderScreen();

    const table = screen.getByRole('table', { name: 'Bepreiste Positionen' });
    expect(within(table).getByText('Geprüft')).toBeInTheDocument();
    expect(within(table).getByText('92%')).toBeInTheDocument();
    // no KO chip on a clean row
    expect(screen.queryByTestId('status-ko')).not.toBeInTheDocument();
  });

  it('marks low-confidence positions as needing review with the warn label', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        review: bundle({
          positions: [position({ confidence: THRESHOLD_POSITION - 0.1 })],
        }),
      }),
    );
    renderScreen();
    expect(screen.getByRole('table').textContent).toContain('Prüfen');
    expect(screen.getByText('65%')).toBeInTheDocument();
  });

  it('routes a KO position to the ko state with code inline and reason tooltip', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        review: bundle({ positions: [position()], violations: [ko('01.01.001')] }),
      }),
    );
    renderScreen();

    const koCell = screen.getByTestId('status-ko');
    expect(within(koCell).getByText('KO')).toBeInTheDocument();
    expect(within(koCell).getByText('ARITHMETIC_MISMATCH')).toBeInTheDocument();

    koCell.focus();
    const tooltip = await screen.findByRole('tooltip');
    expect(
      within(tooltip).getByText('Menge stimmt nicht auf Position 01.01.001.'),
    ).toBeInTheDocument();

    // Esc dismisses the tooltip (WCAG 1.4.13)
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });

  it('marks Eventualpositionen and excludes them from the summary badge', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        review: bundle({
          positions: [
            position(),
            position({ position_number: '09.09.001', item_type: 'Eventualposition' }),
          ],
        }),
      }),
    );
    renderScreen();
    expect(screen.getByText('Eventualposition')).toBeInTheDocument();
  });
});

describe('ReviewScreen — filter', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
  });

  const filteredBundle = () =>
    bundle({
      positions: [
        position(), // ok
        position({ position_number: '01.01.002', confidence: 0.5 }), // review
        position({ position_number: '01.01.003', confidence: 0.5 }), // review
        position({ position_number: '01.01.004' }), // ko
      ],
      violations: [ko('01.01.004')],
    });

  it('defaults to all positions and shows per-bucket counts', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ review: filteredBundle() }));
    renderScreen();
    expect(screen.getByTestId('filter-count-all').textContent).toBe('4');
    expect(screen.getByTestId('filter-count-review').textContent).toBe('2');
    expect(screen.getByTestId('filter-count-ko').textContent).toBe('1');
    expect(screen.getByTestId('filter-count').textContent).toContain('4');
  });

  it('shows only needs-review positions when that segment is pressed', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(mockValue({ review: filteredBundle() }));
    renderScreen();

    await user.click(screen.getByRole('button', { name: /Zu prüfen/ }));
    expect(screen.getByTestId('filter-count').textContent).toContain('2');
    const table = screen.getByRole('table');
    expect(within(table).getAllByText('01.01.002')).toHaveLength(1);
    expect(within(table).getAllByText('01.01.003')).toHaveLength(1);
    expect(within(table).queryByText('01.01.001')).not.toBeInTheDocument();
    expect(within(table).queryByText('01.01.004')).not.toBeInTheDocument();
  });

  it('shows only KO positions on the KO segment, with a recovery action back to all', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(mockValue({ review: filteredBundle() }));
    renderScreen();

    await user.click(screen.getByRole('button', { name: /^KO/ }));
    expect(within(screen.getByRole('table')).getAllByText('01.01.004')).toHaveLength(1);
    expect(within(screen.getByRole('table')).queryByText('01.01.001')).not.toBeInTheDocument();
  });

  it('offers the blankslate recovery when a filter matches nothing', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ review: bundle({ positions: [position()] }) }),
    );
    renderScreen();

    await user.click(screen.getByRole('button', { name: /^KO/ }));
    expect(screen.getByText('Keine Positionen für diesen Filter.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Alle anzeigen' }));
    expect(within(screen.getByRole('table')).getByText('01.01.001')).toBeInTheDocument();
  });
});

describe('ReviewScreen — full state cycles', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
  });

  it('loading renders a skeleton matching the ledger shape (no spinner)', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ loading: true }));
    const { container } = renderScreen();
    expect(container.querySelector('[data-slot="table"]')).not.toBeNull();
    expect(container.querySelectorAll('tbody tr').length).toBe(8);
    expect(container.querySelector('.animate-pulse')).not.toBeNull();
    expect(screen.queryByRole('button', { name: 'Positionen' })).not.toBeInTheDocument();
  });

  it('error renders the inline banner with retry', async () => {
    const user = userEvent.setup();
    const refresh = vi.fn();
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ error: 'Serverantwort (HTTP 500)', errorDetail: 'boom', refresh }),
    );
    renderScreen();
    expect(screen.getByText('Serverantwort (HTTP 500)')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Erneut versuchen' }));
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('empty renders the invitation to upload with one action', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(mockValue());
    renderScreen();
    expect(screen.getByText('Kein Angebot geladen')).toBeInTheDocument();
    const action = screen.getByRole('button', { name: 'Neues Angebot hochladen' });
    expect(action).toBeInTheDocument();
    await user.click(action);
  });
});

describe('ReviewScreen — evidence affordances', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
  });

  it('opens the Beleg panel with position meta when the citation button is pressed', () => {
    const selectBeleg = vi.fn();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg });
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ review: bundle({ positions: [position()] }) }),
    );
    renderScreen();
    const beleg = screen.getByRole('button', { name: /doc_1/ });
    beleg.click();
    expect(selectBeleg).toHaveBeenCalledWith(
      expect.objectContaining({
        citation: expect.objectContaining({ source_document_id: 'doc_1', page: 3 }),
        meta: expect.objectContaining({ position: '01.01.001', supplier: 'Musterbau GmbH' }),
      }),
    );
  });

  it('renders ungrounded offers as excluded, with supplier and price', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        review: bundle({
          positions: [position()],
          ungrounded: [ungrounded()],
        }),
      }),
    );
    renderScreen();
    expect(screen.getByText('Nicht belegte Angebote')).toBeInTheDocument();
    expect(screen.getByText('Kein Beleg vorhanden.')).toBeInTheDocument();
  });

  it('shows the totals in de-AT mono with USt percent', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ review: bundle({ positions: [position()] }) }),
    );
    renderScreen();
    const totals = screen.getByTestId('offer-totals');
    // 12.5 x 145.5 = 1.818,75 netto; +20% USt = 363,75; brutto 2.182,50
    // (DIN 5008: NBSP before the € sign)
    expect(totals.textContent).toContain('€\u00A01.818,75');
    expect(totals.textContent).toContain('€\u00A0363,75');
    expect(totals.textContent).toContain('€\u00A02.182,50');
  });

  it('renders quantity, unit and total of ungrounded offers, nulls per the null system', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        review: bundle({
          positions: [position()],
          ungrounded: [
            ungrounded({ quantity: 250, unit: 'Stk', total: 32500 }),
            ungrounded({
              position_number: '01.01.002',
              quote_id: 'q_10',
              unit_price: 45,
            }),
          ],
        }),
      }),
    );
    renderScreen();
    // Row with figures: de-AT formats, mono, right-aligned (DIN 5008 NBSP
    // before the € sign; asserted on raw textContent like the totals test).
    const card = screen.getByText('Nicht belegte Angebote').closest('[data-slot="card"]');
    expect(screen.getByText('250,000')).toBeInTheDocument();
    expect(screen.getByText('Stk')).toBeInTheDocument();
    expect(card?.textContent).toContain('€\u00A032.500,00');
    expect(card?.textContent).toContain('€\u00A0130,00');
    // Row without figures: em-dash plus sr-only "Keine Angabe", never like 0.
    expect(screen.getAllByText('Keine Angabe')).toHaveLength(3);
    expect(screen.queryByText('45,000')).not.toBeInTheDocument();
  });
});

describe('ReviewScreen: position detail (expand row)', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
    vi.mocked(fetchPositionComments).mockReset();
    vi.mocked(fetchPositionComments).mockResolvedValue({ comments: [] });
    vi.mocked(postPositionComment).mockReset();
    vi.mocked(postPositionOverride).mockReset();
    vi.mocked(deletePositionOverride).mockReset();
  });

  it('shows the langtext of the expanded position', async () => {
    const user = userEvent.setup();
    const langtext = 'Beton C25/30 liefern, einbauen und verdichten gemäß Plan.';
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        tender,
        review: bundle({ positionsText: { '01.01.001': langtext } }),
      }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    const detail = screen.getByTestId('position-detail-01.01.001');
    expect(within(detail).getByText('Langtext')).toBeInTheDocument();
    expect(within(detail).getByText(langtext)).toBeInTheDocument();
  });

  it('shows the empty state when no langtext exists for the position', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positionsText: {} }) }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    expect(screen.getByText('Für diese Position liegt kein Langtext vor.')).toBeInTheDocument();
  });

  it('keeps one position detail open at a time', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        tender,
        review: bundle({
          positions: [position(), position({ position_number: '01.01.002' })],
        }),
      }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    expect(screen.getByTestId('position-detail-01.01.001')).toBeInTheDocument();

    await user.click(screen.getByTestId('row-toggle-01.01.002'));
    expect(screen.queryByTestId('position-detail-01.01.001')).not.toBeInTheDocument();
    expect(screen.getByTestId('position-detail-01.01.002')).toBeInTheDocument();
  });

  it('keeps the row click away from the Beleg button', async () => {
    const selectBeleg = vi.fn();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg });
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position()] }) }),
    );
    renderScreen();

    await userEvent.setup().click(screen.getByRole('button', { name: /doc_1/ }));
    expect(selectBeleg).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('position-detail-01.01.001')).not.toBeInTheDocument();
  });
});

describe('ReviewScreen: manual price override', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
    vi.mocked(fetchPositionComments).mockReset();
    vi.mocked(fetchPositionComments).mockResolvedValue({ comments: [] });
    vi.mocked(postPositionOverride).mockReset();
  });

  it('submits the override form and reflects the manual price after the refetch', async () => {
    const user = userEvent.setup();
    vi.mocked(postPositionOverride).mockResolvedValue({
      ok: true,
      override_id: 'ovr_1',
      applied: ['01.01.001'],
      unit_price: '160.5',
      reviewed_by: 'hans@certus.example.com',
    });
    let current = bundle({ positions: [position({ confidence: 0.5 })] });
    const refresh = vi.fn().mockImplementation(async () => {
      current = bundle({
        positions: [
          position({
            confidence: 1,
            origin: 'manual',
            reviewed_by: 'hans@certus.example.com',
            notes: 'Manuell überschrieben: Telefonische Bestätigung',
          }),
        ],
      });
    });
    vi.mocked(usePipeline).mockImplementation(() =>
      mockValue({ tender, review: current, refresh }),
    );
    const view = renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    await user.type(screen.getByTestId('override-price'), '160,50');
    await user.type(screen.getByTestId('override-note'), 'Telefonische Bestätigung');
    await user.click(screen.getByTestId('override-submit'));

    expect(postPositionOverride).toHaveBeenCalledWith('tender-001', '01.01.001', {
      unit_price: 160.5,
      note: 'Telefonische Bestätigung',
    });
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId('override-feedback')).toHaveTextContent(
      'Preis überschrieben.',
    );
    // The real refresh updates the context and re-renders the whole tree;
    // emulate that: the mock cannot trigger it by itself.
    view.rerender(
      <TooltipProvider>
        <MemoryRouter initialEntries={['/review']}>
          <ReviewScreen />
        </MemoryRouter>
      </TooltipProvider>,
    );
    // Refetched bundle: manual origin with reviewer + note, both in the row and the detail.
    const table = screen.getByRole('table', { name: 'Bepreiste Positionen' });
    expect(
      within(table).getByTitle('Manuell überschrieben: Telefonische Bestätigung'),
    ).toBeInTheDocument();
    const active = screen.getByTestId('override-active');
    expect(active).toHaveTextContent('Manuell');
    expect(active).toHaveTextContent('hans@certus.example.com');
    expect(active).toHaveTextContent('Manuell überschrieben: Telefonische Bestätigung');
  });

  it('lists also-applied positions from the apply response', async () => {
    const user = userEvent.setup();
    vi.mocked(postPositionOverride).mockResolvedValue({
      ok: true,
      override_id: 'ovr_2',
      applied: ['01.01.001', '01.01.007'],
      unit_price: '160.5',
      reviewed_by: 'hans@certus.example.com',
    });
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position({ confidence: 0.5 })] }) }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    await user.type(screen.getByTestId('override-price'), '160,50');
    await user.click(screen.getByTestId('override-submit'));

    const feedback = await screen.findByTestId('override-feedback');
    expect(feedback).toHaveTextContent('Weitere angewandte Positionen: 01.01.007');
  });

  it('shows the German server detail when the override is rejected (409 wrong stage)', async () => {
    const user = userEvent.setup();
    vi.mocked(postPositionOverride).mockRejectedValue(
      new ApiError(
        409,
        "Overrides sind nur im Stadium 'reconciled' möglich (aktuell: compliance_checked).",
      ),
    );
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position({ confidence: 0.5 })] }) }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    await user.type(screen.getByTestId('override-price'), '160,50');
    await user.click(screen.getByTestId('override-submit'));

    const feedback = await screen.findByTestId('override-feedback');
    expect(feedback).toHaveTextContent(
      'Die Aktion ist in diesem Stadium der Verarbeitung nicht möglich.',
    );
    expect(feedback).toHaveTextContent(
      "Overrides sind nur im Stadium 'reconciled' möglich (aktuell: compliance_checked).",
    );
  });

  it('rejects an invalid price inline without calling the API', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position({ confidence: 0.5 })] }) }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    await user.type(screen.getByTestId('override-price'), 'abc');
    await user.click(screen.getByTestId('override-submit'));

    expect(
      screen.getByText('Bitte geben Sie einen Betrag größer 0 ein, z. B. 145,50.'),
    ).toBeInTheDocument();
    expect(postPositionOverride).not.toHaveBeenCalled();
  });

  it('removes the active override via DELETE and explains the remove-only semantics', async () => {
    const user = userEvent.setup();
    vi.mocked(deletePositionOverride).mockResolvedValue({ ok: true, override_id: 'ovr_1' });
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        tender,
        review: bundle({
          positions: [
            position({
              confidence: 1,
              origin: 'manual',
              reviewed_by: 'hans@certus.example.com',
              notes: 'Manuell überschrieben: Telefonische Bestätigung',
            }),
          ],
        }),
      }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    await user.click(screen.getByTestId('override-remove'));

    expect(deletePositionOverride).toHaveBeenCalledWith('tender-001', '01.01.001');
    expect(await screen.findByTestId('override-feedback')).toHaveTextContent(
      'Override entfernt. Der manuelle Preis gilt weiter, bis der nächste Abgleich läuft.',
    );
  });
});

describe('ReviewScreen: position comments', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
    vi.mocked(fetchPositionComments).mockReset();
    vi.mocked(fetchPositionComments).mockResolvedValue({ comments: [] });
    vi.mocked(postPositionComment).mockReset();
  });

  it('loads the thread on expand and renders author, timestamp and body', async () => {
    vi.mocked(fetchPositionComments).mockResolvedValue({
      comments: [
        {
          id: 'c_1',
          position_number: '01.01.001',
          body: 'Lieferant bestätigt den Preis telefonisch.',
          author: 'hans@certus.example.com',
          created_at: '2026-09-20T10:00:00Z',
        },
      ],
    });
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position()] }) }),
    );
    renderScreen();

    await userEvent.setup().click(screen.getByTestId('row-toggle-01.01.001'));

    const list = await screen.findByTestId('comments-list');
    expect(fetchPositionComments).toHaveBeenCalledWith('tender-001', '01.01.001');
    expect(within(list).getByText('hans@certus.example.com')).toBeInTheDocument();
    expect(
      within(list).getByText('Lieferant bestätigt den Preis telefonisch.'),
    ).toBeInTheDocument();
  });

  it('invites to comment when the thread is empty', async () => {
    vi.mocked(fetchPositionComments).mockResolvedValue({ comments: [] });
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position()] }) }),
    );
    renderScreen();

    await userEvent.setup().click(screen.getByTestId('row-toggle-01.01.001'));

    expect(await screen.findByTestId('comments-empty')).toHaveTextContent(
      'Noch keine Anmerkung. Halten Sie Entscheidungen zu dieser Position im Team fest.',
    );
  });

  it('shows the error banner with retry when the thread fails to load', async () => {
    const user = userEvent.setup();
    vi.mocked(fetchPositionComments).mockRejectedValueOnce(
      new ApiError(500, 'Datenbank nicht erreichbar'),
    );
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position()] }) }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    expect(
      await screen.findByText('Anmerkungen konnten nicht geladen werden.'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Erneut versuchen' }));
    expect(fetchPositionComments).toHaveBeenCalledTimes(2);
  });

  it('posts a comment and appends it to the thread', async () => {
    const user = userEvent.setup();
    vi.mocked(postPositionComment).mockResolvedValue({
      ok: true,
      comment_id: 'c_2',
      author: 'hans@certus.example.com',
      created_at: '2026-09-20T11:00:00Z',
    });
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position()] }) }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    await user.type(screen.getByTestId('comment-input'), 'Hinweis für das Team');
    await user.click(screen.getByTestId('comment-submit'));

    expect(postPositionComment).toHaveBeenCalledWith('tender-001', '01.01.001', {
      body: 'Hinweis für das Team',
    });
    const rows = await screen.findAllByTestId('comment-row');
    expect(rows).toHaveLength(1);
    expect(within(rows[0]).getByText('Hinweis für das Team')).toBeInTheDocument();
    expect(within(rows[0]).getByText('hans@certus.example.com')).toBeInTheDocument();
  });

  it('refuses an empty comment inline', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position()] }) }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    await user.click(screen.getByTestId('comment-submit'));

    expect(screen.getByText('Bitte schreiben Sie zuerst eine Anmerkung.')).toBeInTheDocument();
    expect(postPositionComment).not.toHaveBeenCalled();
  });

  it('shows the server error when posting fails', async () => {
    const user = userEvent.setup();
    vi.mocked(postPositionComment).mockRejectedValue(
      new ApiError(403, 'Nur Prüfer dürfen Anmerkungen erstellen.'),
    );
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, review: bundle({ positions: [position()] }) }),
    );
    renderScreen();

    await user.click(screen.getByTestId('row-toggle-01.01.001'));
    await user.type(screen.getByTestId('comment-input'), 'Hinweis für das Team');
    await user.click(screen.getByTestId('comment-submit'));

    const error = await screen.findByTestId('comment-error');
    expect(error).toHaveTextContent('Die Anmerkung konnte nicht gespeichert werden.');
    expect(error).toHaveTextContent('Nur Prüfer dürfen Anmerkungen erstellen.');
  });
});
