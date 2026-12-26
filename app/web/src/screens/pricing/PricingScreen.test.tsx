import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  ApiError,
  fetchAtlasLookup,
  fetchFeatures,
  fetchReview,
  fetchStlbSuggest,
  suggestPrices,
  validateBottomUp,
} from '@/api';
import type { AtlasMatch, BottomUpValidation, PositionSuggestion, ReviewBundle } from '@/api';
import { TooltipProvider } from '@/components/ui/tooltip';
import { PricingScreen } from '@/screens/pricing/PricingScreen';

// The screen types long textarea input and mounts Vault/Calibration panels:
// under a loaded machine the default 5s testTimeout is not enough.
vi.setConfig({ testTimeout: 15000 });

/** The app mounts inside a global TooltipProvider (main.tsx) — mirror that. */
function renderWithProviders(ui: React.ReactElement) {
  return render(<TooltipProvider>{ui}</TooltipProvider>);
}

vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>();
  return {
    ...actual,
    fetchPricingClasses: vi
      .fn()
      .mockResolvedValue({ classes: [], regulations: [], cost_ranges: [] }),
    fetchVault: vi.fn().mockResolvedValue({ records: [] }),
    fetchCalibration: vi.fn().mockRejectedValue(new Error('offline')),
    suggestPrices: vi.fn(),
    fetchAtlasLookup: vi.fn(),
    fetchStlbSuggest: vi.fn(),
    validateBottomUp: vi.fn(),
    createPricingRfq: vi.fn(),
    fetchReview: vi.fn(),
    fetchFeatures: vi.fn().mockResolvedValue({ flags: {}, demo_mode: false }),
  };
});

const SUGGESTION: PositionSuggestion = {
  position_text: 'Schotter 0/32 liefern und einbauen',
  class: 'UO-1',
  class_conf: 0.97,
  price: '28.50',
  confidence: 0.92,
  mode: 'fast_path',
  vetoes: [],
  flags: [],
  citation: {
    record_id: 'vrec_002',
    provenance: { source: 'api', doc: 'lv-2025.xlsx', page: 5, line: 4 },
    gaeb_code: '01.01.002',
    unit: 't',
  },
  action: 'prefill_confirm',
  action_reason: 'fast-path-gaeb',
};

/** Wire shape straight from docs/openapi.json (range valorized server-side). */
const ATLAS_MATCH: AtlasMatch = {
  atlas_code: 'EX-010-02',
  position_text: 'Schotter 0/32 liefern und einbauen',
  unit: 't',
  region: 'AT',
  source: 'EXAMPLE',
  price_date: '2019-01-01',
  confidence: 'medium',
  match_score: 0.88,
  price_range: { low: '20.00', mid: '25.00', high: '30.00' },
  components: null,
};

const BOTTOM_UP_REVIEW: BottomUpValidation = {
  status: 'REVIEW',
  reconstructed_price: '22.00',
  deviation: 0.29,
  components: null,
  message: null,
  source: null,
};

/** Paste one engine line into the collapsible paste area (single change event). */
async function pastePositions(user: ReturnType<typeof userEvent.setup>, value: string) {
  await user.click(screen.getByTestId('pricing-paste-toggle'));
  fireEvent.change(screen.getByLabelText('Positionen – eine pro Zeile'), {
    target: { value },
  });
}

async function runSuggest() {
  const user = userEvent.setup();
  renderWithProviders(<PricingScreen />);
  await pastePositions(user, 'Schotter 0/32 liefern und einbauen | t | 01.01.002');
  await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));
  // The card renders first; the reference lookups settle right after.
  await screen.findByTestId('pricing-light-0');
}

describe('PricingScreen — Wave-3 pricing references', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(suggestPrices).mockReset();
    vi.mocked(fetchAtlasLookup).mockReset();
    vi.mocked(fetchStlbSuggest).mockReset();
    vi.mocked(validateBottomUp).mockReset();
  });

  it('renders the Atlas-Referenz block once the lookups resolve', async () => {
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [SUGGESTION] });
    vi.mocked(fetchAtlasLookup).mockResolvedValue(ATLAS_MATCH);
    vi.mocked(fetchStlbSuggest).mockResolvedValue([]);
    vi.mocked(validateBottomUp).mockResolvedValue(BOTTOM_UP_REVIEW);

    await runSuggest();

    expect(await screen.findByTestId('atlas-block-0')).toBeInTheDocument();
    expect(screen.getByTestId('atlas-range-bar')).toHaveTextContent('25.00');
    expect(screen.getByTestId('bottomup-line-0')).toBeInTheDocument();
    // The suggested price 28.50 lies within [20.00, 30.00] -> no warning chip.
    expect(screen.queryByTestId('atlas-outside-chip-0')).not.toBeInTheDocument();

    await waitFor(() => {
      expect(fetchAtlasLookup).toHaveBeenCalledWith('Schotter 0/32 liefern und einbauen');
      expect(fetchStlbSuggest).toHaveBeenCalledWith('Schotter 0/32 liefern und einbauen', 0.85);
      expect(validateBottomUp).toHaveBeenCalledWith({
        position_text: 'Schotter 0/32 liefern und einbauen',
        suggested_price: '28.50',
        unit: 't',
      });
    });
  });

  it('treats an atlas 404 as "no reference" and still shows the other references', async () => {
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [SUGGESTION] });
    vi.mocked(fetchAtlasLookup).mockRejectedValue(
      new ApiError(404, 'Keine Atlas-Referenz für diese Position'),
    );
    vi.mocked(fetchStlbSuggest).mockResolvedValue([]);
    vi.mocked(validateBottomUp).mockResolvedValue(BOTTOM_UP_REVIEW);

    await runSuggest();

    // The bottom-up line proves the parallel reference batch has settled.
    expect(await screen.findByTestId('bottomup-line-0')).toBeInTheDocument();
    expect(screen.queryByTestId('atlas-block-0')).not.toBeInTheDocument();
    expect(screen.queryByTestId('ref-skeleton-0')).not.toBeInTheDocument();
  });

  it('skips the bottom-up check for a position without a suggested price', async () => {
    const unpriced: PositionSuggestion = { ...SUGGESTION, price: null };
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [unpriced] });
    vi.mocked(fetchAtlasLookup).mockResolvedValue(ATLAS_MATCH);
    vi.mocked(fetchStlbSuggest).mockResolvedValue([]);

    await runSuggest();

    expect(await screen.findByTestId('atlas-block-0')).toBeInTheDocument();
    await waitFor(() => {
      expect(fetchAtlasLookup).toHaveBeenCalledTimes(1);
      expect(fetchStlbSuggest).toHaveBeenCalledTimes(1);
    });
    expect(validateBottomUp).not.toHaveBeenCalled();
    expect(screen.queryByTestId('bottomup-line-0')).not.toBeInTheDocument();
  });
});

describe('PricingScreen — structured position rows', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(suggestPrices).mockReset();
    vi.mocked(fetchAtlasLookup).mockResolvedValue(ATLAS_MATCH);
    vi.mocked(fetchStlbSuggest).mockResolvedValue([]);
    vi.mocked(validateBottomUp).mockResolvedValue(BOTTOM_UP_REVIEW);
  });

  it('creates one row per pasted line and enables the suggest flow with N positions', async () => {
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [SUGGESTION] });
    const user = userEvent.setup();
    renderWithProviders(<PricingScreen />);

    await pastePositions(
      user,
      'Bauschutt BM-1 abfahren | t\nSchotter 0/32 liefern und einbauen | t | 01.01.002',
    );

    expect(screen.getByTestId('pricing-row-0')).toBeInTheDocument();
    expect(screen.getByTestId('pricing-row-1')).toBeInTheDocument();
    expect(screen.getByDisplayValue('Bauschutt BM-1 abfahren')).toBeInTheDocument();
    expect(screen.getByDisplayValue('01.01.002')).toBeInTheDocument();
    expect(screen.queryByLabelText('Positionen – eine pro Zeile')).not.toBeInTheDocument();
    expect(screen.getByText('2 Positionen erkannt')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));
    expect(suggestPrices).toHaveBeenCalledWith({
      positions: [
        { position_text: 'Bauschutt BM-1 abfahren', unit: 't' },
        { position_text: 'Schotter 0/32 liefern und einbauen', unit: 't', gaeb_code: '01.01.002' },
      ],
      tender_date: expect.any(String),
    });
    expect(await screen.findByTestId('pricing-light-0')).toBeInTheDocument();
  });

  it('builds the engine line from the add button and the row inputs', async () => {
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [SUGGESTION] });
    const user = userEvent.setup();
    renderWithProviders(<PricingScreen />);

    await user.click(screen.getByTestId('pricing-add-row'));
    await user.type(
      screen.getByLabelText('Position / Kurztext'),
      'Schotter 0/32 liefern und einbauen',
    );
    await user.type(screen.getByLabelText('Einheit'), 't');
    await user.type(screen.getByLabelText('GAEB-Code'), '01.01.002');

    expect(window.localStorage.getItem('certus.pricing.text')).toBe(
      'Schotter 0/32 liefern und einbauen | t | 01.01.002',
    );

    await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));
    expect(suggestPrices).toHaveBeenCalledWith({
      positions: [
        { position_text: 'Schotter 0/32 liefern und einbauen', unit: 't', gaeb_code: '01.01.002' },
      ],
      tender_date: expect.any(String),
    });
  });

  it('shows the empty hint again after the last row is removed', async () => {
    const user = userEvent.setup();
    renderWithProviders(<PricingScreen />);

    await user.click(screen.getByTestId('pricing-add-row'));
    expect(screen.getByTestId('pricing-row-0')).toBeInTheDocument();
    await user.click(screen.getByLabelText('Position entfernen'));

    expect(screen.queryByTestId('pricing-row-0')).not.toBeInTheDocument();
    expect(screen.getAllByText('Noch keine Positionen erkannt').length).toBeGreaterThan(0);
  });

  it('keeps the takeover button present (disabled without a loaded tender)', () => {
    renderWithProviders(<PricingScreen />);
    expect(screen.getByTestId('pricing-takeover')).toBeInTheDocument();
    expect(screen.getByTestId('pricing-takeover')).toBeDisabled();
    expect(screen.getByTestId('pricing-takeover-empty')).toBeInTheDocument();
  });
});

describe('PricingScreen - Mengen und Gesamt je Position', () => {
  const PIPELINE_TENDER = {
    pipeline_id: 'pipe_001',
    stage: 'reconciled',
    tender_id: 'tender_001',
    source_document_id: 'doc_001',
    title: 'LV Umbau Bauhof Nord',
    position_count: 2,
    trade_package_count: null,
    price_status: 'PRICED',
  };

  const REVIEW_BUNDLE: ReviewBundle = {
    priced_lv: {
      priced_lv_id: 'plv_001',
      tender_id: 'tender_001',
      source_document_id: 'doc_001',
      currency: 'EUR',
      created_at: '2026-09-01T10:00:00Z',
      umsatzsteuer_percent: 20,
      positions: [
        {
          position_number: '01.01.001',
          kurztext: 'Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren',
          quantity: 12,
          unit: 't',
          item_type: 'Grundposition',
          unit_price: 90,
          origin: 'manual',
          confidence: 1,
        },
        {
          position_number: '01.01.002',
          kurztext: 'Schotter 0/32 liefern und einbauen',
          quantity: 8,
          unit: 'm3',
          item_type: 'Grundposition',
          unit_price: 30,
          origin: 'manual',
          confidence: 1,
        },
      ],
    },
    report: {
      report_id: 'rep_001',
      tender_id: 'tender_001',
      subject_id: 'tender_001',
      subject_type: 'tender',
      checked_at: '2026-09-01T10:05:00Z',
      rules_run: [],
      violations: [],
    },
    ungrounded_offers: [],
    suppliers: [],
    positions_text: {},
  };

  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(suggestPrices).mockReset();
    vi.mocked(fetchReview).mockReset();
    vi.mocked(fetchAtlasLookup).mockResolvedValue(ATLAS_MATCH);
    vi.mocked(fetchStlbSuggest).mockResolvedValue([]);
    vi.mocked(validateBottomUp).mockResolvedValue(BOTTOM_UP_REVIEW);
  });

  it('displays the imported quantity on tender rows (manual rows keep the input)', async () => {
    const user = userEvent.setup();
    window.localStorage.setItem('certus.pipeline.tender', JSON.stringify(PIPELINE_TENDER));
    vi.mocked(fetchReview).mockResolvedValue(REVIEW_BUNDLE);
    renderWithProviders(<PricingScreen />);

    await user.click(await screen.findByTestId('pricing-takeover'));

    expect(await screen.findByTestId('pricing-row-qty-0')).toHaveTextContent('12,000');
    expect(screen.getByTestId('pricing-row-qty-1')).toHaveTextContent('8,000');
    // Tender quantities survive the round-trip through the persisted text.
    expect(window.localStorage.getItem('certus.pricing.text')).toContain('| 12');
    expect(window.localStorage.getItem('certus.pricing.text')).toContain('| 8');
    // A manually added row starts with an empty quantity input instead.
    await user.click(screen.getByTestId('pricing-add-row'));
    expect(screen.queryByTestId('pricing-row-qty-2')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Menge')).toHaveValue('');
  });

  it('shows the per-row Gesamt with the current suggested price', async () => {
    const user = userEvent.setup();
    window.localStorage.setItem('certus.pipeline.tender', JSON.stringify(PIPELINE_TENDER));
    vi.mocked(fetchReview).mockResolvedValue(REVIEW_BUNDLE);
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [SUGGESTION] });
    renderWithProviders(<PricingScreen />);

    await user.click(await screen.findByTestId('pricing-takeover'));
    await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));

    // Row 0: 12 x 28,50 = 342,00; row 1 has no suggestion and stays empty.
    expect(await screen.findByTestId('pricing-row-total-0')).toHaveTextContent('342,00');
    expect(screen.getByTestId('pricing-row-total-1')).toHaveTextContent('');
    // The card receives the same quantity for its Menge/Gesamt line.
    expect(screen.getByTestId('position-qty-0')).toHaveTextContent('12,000');
  });

  it('accepts a manual quantity and computes the row total from it', async () => {
    vi.mocked(suggestPrices).mockResolvedValue({ suggestions: [SUGGESTION] });
    const user = userEvent.setup();
    renderWithProviders(<PricingScreen />);

    await user.click(screen.getByTestId('pricing-add-row'));
    await user.type(
      screen.getByLabelText('Position / Kurztext'),
      'Schotter 0/32 liefern und einbauen',
    );
    await user.type(screen.getByLabelText('Einheit'), 't');
    await user.type(screen.getByLabelText('Menge'), '2,5');

    expect(screen.getByLabelText('Menge')).toHaveValue('2,5');
    // Manual quantities stay session context: the engine line is unchanged.
    expect(window.localStorage.getItem('certus.pricing.text')).toBe(
      'Schotter 0/32 liefern und einbauen | t',
    );

    await user.click(screen.getByRole('button', { name: /Preise vorschlagen/ }));
    // 2,5 x 28,50 = 71,25.
    expect(await screen.findByTestId('pricing-row-total-0')).toHaveTextContent('71,25');
  });
});

describe('PricingScreen — Demo-Modus Autofill', () => {
  const PIPELINE_TENDER = {
    pipeline_id: 'pipe_001',
    stage: 'reconciled',
    tender_id: 'tender_001',
    source_document_id: 'doc_001',
    title: 'LV Umbau Bauhof Nord',
    position_count: 1,
    trade_package_count: null,
    price_status: 'PRICED',
  };

  const REVIEW_BUNDLE: ReviewBundle = {
    priced_lv: {
      priced_lv_id: 'plv_001',
      tender_id: 'tender_001',
      source_document_id: 'doc_001',
      currency: 'EUR',
      created_at: '2026-09-01T10:00:00Z',
      umsatzsteuer_percent: 20,
      positions: [
        {
          position_number: '01.01.002',
          kurztext: 'Schotter 0/32 liefern und einbauen',
          quantity: 8,
          unit: 'm3',
          item_type: 'Grundposition',
          unit_price: 30,
          origin: 'manual',
          confidence: 1,
        },
      ],
    },
    report: {
      report_id: 'rep_001',
      tender_id: 'tender_001',
      subject_id: 'tender_001',
      subject_type: 'tender',
      checked_at: '2026-09-01T10:05:00Z',
      rules_run: [],
      violations: [],
    },
    ungrounded_offers: [],
    suppliers: [],
    positions_text: {},
  };

  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(suggestPrices).mockReset();
    vi.mocked(fetchReview).mockReset();
    vi.mocked(fetchFeatures).mockReset();
    vi.mocked(fetchFeatures).mockResolvedValue({ flags: {}, demo_mode: false });
    vi.mocked(fetchAtlasLookup).mockResolvedValue(ATLAS_MATCH);
    vi.mocked(fetchStlbSuggest).mockResolvedValue([]);
    vi.mocked(validateBottomUp).mockResolvedValue(BOTTOM_UP_REVIEW);
  });

  it('auto-runs takeover + suggest in demo mode and shows the autofill note while running', async () => {
    vi.mocked(fetchFeatures).mockResolvedValue({ flags: {}, demo_mode: true });
    window.localStorage.setItem('certus.pipeline.tender', JSON.stringify(PIPELINE_TENDER));
    vi.mocked(fetchReview).mockResolvedValue(REVIEW_BUNDLE);
    // Deferred suggest: keeps the autofill note visible until we resolve it.
    let resolveSuggest: (value: { suggestions: PositionSuggestion[] }) => void = () => {};
    vi.mocked(suggestPrices).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSuggest = resolve;
        }),
    );

    renderWithProviders(<PricingScreen />);

    await waitFor(() => {
      expect(fetchFeatures).toHaveBeenCalled();
      expect(fetchReview).toHaveBeenCalledWith('tender_001');
    });
    await waitFor(() => expect(suggestPrices).toHaveBeenCalled());
    expect(suggestPrices).toHaveBeenCalledWith({
      positions: [
        {
          position_text: 'Schotter 0/32 liefern und einbauen',
          unit: 'm3',
          gaeb_code: '01.01.002',
        },
      ],
      tender_date: expect.any(String),
    });
    expect(screen.getByTestId('pricing-autofill-note')).toHaveTextContent(
      'Demo-Modus: Positionen automatisch aus dem Angebot übernommen — Preise wurden vorgeschlagen.',
    );

    resolveSuggest({ suggestions: [SUGGESTION] });
    expect(await screen.findByTestId('pricing-light-0')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByTestId('pricing-autofill-note')).not.toBeInTheDocument(),
    );
  });

  it('does not auto-suggest when demo mode is off', async () => {
    renderWithProviders(<PricingScreen />);

    await waitFor(() => expect(fetchFeatures).toHaveBeenCalled());
    // Let any (wrongly) scheduled autofill effects flush first.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(fetchReview).not.toHaveBeenCalled();
    expect(suggestPrices).not.toHaveBeenCalled();
    expect(screen.queryByTestId('pricing-autofill-note')).not.toBeInTheDocument();
  });

  it('skips the autofill when a previous session was restored (suggestions present)', async () => {
    vi.mocked(fetchFeatures).mockResolvedValue({ flags: {}, demo_mode: true });
    window.localStorage.setItem('certus.pipeline.tender', JSON.stringify(PIPELINE_TENDER));
    window.localStorage.setItem('certus.pricing.suggestions', '[]');

    renderWithProviders(<PricingScreen />);

    await waitFor(() => expect(fetchFeatures).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(fetchReview).not.toHaveBeenCalled();
    expect(suggestPrices).not.toHaveBeenCalled();
    expect(screen.queryByTestId('pricing-autofill-note')).not.toBeInTheDocument();
  });
});
