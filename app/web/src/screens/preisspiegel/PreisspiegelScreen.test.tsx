import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ApiError, fetchAtlasLookup } from '@/api';
import { TooltipProvider } from '@/components/ui/tooltip';
import { PreisspiegelScreen } from '@/screens/preisspiegel/PreisspiegelScreen';
import { usePipeline, type PipelineContextValue } from '@/state/PipelineContext';
import { useBeleg } from '@/state/BelegContext';
import type { PipelineStatusResponse, PreisspiegelBundle } from '@/api';
import type { Preisspiegel, Supplier } from '@/types/contracts';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: vi.fn(),
}));

vi.mock('@/state/BelegContext', () => ({
  useBeleg: vi.fn(),
}));

// Keep the real parseMoney/ApiError; only the atlas lookup is mocked here.
vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>();
  return {
    ...actual,
    fetchAtlasLookup: vi.fn(),
  };
});

// Shared component built in parallel — stub it so this file never loads it.
vi.mock('@/screens/pricing/AtlasRangeBar', () => ({
  AtlasRangeBar: ({
    range,
    price,
    className,
  }: {
    range: { low: string; mid: string; high: string };
    price?: string | number | null;
    className?: string;
  }) => (
    <div
      data-testid="atlas-range-bar-stub"
      className={className}
      data-low={range.low}
      data-mid={range.mid}
      data-high={range.high}
      data-price={price == null ? '' : String(price)}
    />
  ),
}));

const supplier: Supplier = {
  supplier_id: 'sup-1',
  name: 'Belgor Bau GmbH',
  email: 'angebote@belgor-bau.example.com',
  trades: ['MAURER'],
};

const preisspiegel: Preisspiegel = {
  preisspiegel_id: 'psg_1',
  tender_id: 'tender-001',
  package_ids: ['pkg_1'],
  supplier_ids: ['sup-1'],
  currency: 'EUR',
  generated_at: '2026-09-03T08:00:00Z',
  rows: [
    {
      position_number: '01.01.03.01.01',
      quantity: 250,
      unit: 'm3',
      cells: [],
      selected_supplier_id: null,
    },
  ],
  gaps: ['01.01.07.03.01', 'Z02.01.13.01.02'],
};

const bundle: PreisspiegelBundle = { preisspiegel, suppliers: [supplier] };

const citation = {
  source_document_id: 'doc_1',
  page: 12,
  clause: 'LV 01.01',
  snippet: 'Beton C25/30',
};

const richSuppliers: Supplier[] = [
  { supplier_id: 'sup-1', name: 'Belgor Bau GmbH', email: 'angebote@belgor-bau.example.com' },
  {
    supplier_id: 'sup-2',
    name: 'Hubex & Söhne Bau GmbH',
    email: 'preise@hubex-soehne.example.com',
  },
  { supplier_id: 'sup-3', name: 'Musterbau GmbH' },
];

const richPreisspiegel: Preisspiegel = {
  preisspiegel_id: 'psg_2',
  tender_id: 'tender-001',
  package_ids: ['pkg_1'],
  supplier_ids: ['sup-1', 'sup-2', 'sup-3'],
  currency: 'EUR',
  generated_at: '2026-09-03T08:00:00Z',
  rows: [
    {
      position_number: '01.01.03.01.01',
      quantity: 250,
      unit: 'm3',
      cells: [
        {
          supplier_id: 'sup-1',
          quote_id: 'q-1',
          unit_price: 100,
          confidence: 0.9,
          citation,
          is_outlier: false,
        },
        {
          supplier_id: 'sup-2',
          quote_id: 'q-2',
          unit_price: 500,
          confidence: 0.8,
          citation,
          is_outlier: true,
          remark: "Einheit weicht ab: Angebot nennt 'to', LV nennt 'm3'.",
        },
      ],
      selected_supplier_id: 'sup-1',
      selection_rationale: 'Günstigstes belegtes Angebot.',
    },
    {
      position_number: '01.01.07.03.01',
      quantity: 10,
      unit: 'Stk',
      cells: [
        {
          supplier_id: 'sup-1',
          quote_id: 'q-3',
          unit_price: 42,
          confidence: 0.7,
          citation: null,
          is_outlier: false,
        },
      ],
      selected_supplier_id: null,
    },
  ],
  gaps: [],
};

const richBundle: PreisspiegelBundle = { preisspiegel: richPreisspiegel, suppliers: richSuppliers };

const statusReconciled: PipelineStatusResponse = {
  pipeline_id: 'pipeline-001',
  stage: 'reconciled',
  halted: false,
  position_count: 6,
  package_count: 3,
  request_count: 3,
  request_ids: ['req-1'],
  quote_count: 1,
  priced_position_count: 4,
  unpriced_count: 2,
  vault_fill_available: 2,
  export_blocked: null,
  export_ready: false,
  report: null,
  ko_violation_codes: [],
  warnings: [],
};

function mockValue(overrides: Partial<PipelineContextValue> = {}): PipelineContextValue {
  return {
    tender: null,
    status: statusReconciled,
    review: null,
    preisspiegel: bundle,
    loading: false,
    working: false,
    error: null,
    errorDetail: null,
    stage: 'reconciled',
    halted: false,
    report: null,
    pricedLv: null,
    suppliers: [supplier],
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

/** The app mounts inside a global TooltipProvider (main.tsx) — mirror that.
 *  Routes carry stub targets so empty-state CTA navigation is assertable. */
function renderScreen() {
  return render(
    <TooltipProvider>
      <MemoryRouter initialEntries={['/preisspiegel']}>
        <Routes>
          <Route path="/preisspiegel" element={<PreisspiegelScreen />} />
          <Route path="/upload" element={<div data-testid="upload-stub" />} />
          <Route path="/pipeline" element={<div data-testid="pipeline-stub" />} />
        </Routes>
      </MemoryRouter>
    </TooltipProvider>,
  );
}

/** Atlas corridor for the rich fixture's first position: the 500 € outlier
 *  cell sits above the high, the 100 € cheapest sits inside. Wire shape of
 *  AtlasMatch (spec/contracts/pricing_reference.py) — range valorized to
 *  TODAY server-side. */
const ATLAS_MATCH: Awaited<ReturnType<typeof fetchAtlasLookup>> = {
  atlas_code: 'UO-1-0001',
  position_text: 'Schotter 0/32 liefern und einbauen',
  unit: 'm3',
  region: 'AT-W',
  source: 'EXAMPLE',
  price_date: '2019-01-01',
  confidence: 'medium',
  price_range: { low: '40.00', mid: '80.00', high: '120.00' },
  match_score: 0.83,
  components: null,
};

/** Corridor hit for position 01.01.03.01.01, 404 for every other position —
 *  exercising match, no-match and outside-range rendering in one window. */
function mockAtlasMatch() {
  vi.mocked(fetchAtlasLookup).mockImplementation(async (text: string) => {
    if (text.startsWith('01.01.03.01.01')) {
      return ATLAS_MATCH;
    }
    throw new ApiError(404, 'kein Atlas-Treffer');
  });
}

describe('PreisspiegelScreen — matrix', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(usePipeline).mockReturnValue(mockValue());
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
    vi.mocked(fetchAtlasLookup).mockReset();
    vi.mocked(fetchAtlasLookup).mockRejectedValue(new ApiError(404, 'kein Atlas-Treffer'));
  });

  it('renders the header summary from real data: positions × suppliers, coverage', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ preisspiegel: richBundle }));
    renderScreen();
    const summary = screen.getByTestId('ps-summary');
    expect(within(summary).getByText('2')).toBeInTheDocument();
    expect(within(summary).getByText('Positionen')).toBeInTheDocument();
    expect(within(summary).getByText('3')).toBeInTheDocument();
    expect(within(summary).getByText('Lieferanten')).toBeInTheDocument();
    expect(within(summary).getByText('Abdeckung')).toBeInTheDocument();
    expect(within(summary).getByText('50%')).toBeInTheDocument();
  });

  it('renders the native matrix with an accessible name and supplier headers', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ preisspiegel: richBundle }));
    renderScreen();
    const table = screen.getByRole('table', {
      name: 'Preisspiegel, Einheitspreise je Lieferant',
    });
    expect(within(table).getByText('Belgor Bau GmbH')).toBeInTheDocument();
    expect(within(table).getByText('01.01.03.01.01')).toBeInTheDocument();
  });

  it('marks the cheapest grounded cell with an ok label, the outlier with a warn label', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ preisspiegel: richBundle }));
    renderScreen();
    expect(screen.getByText('Günstigster')).toBeInTheDocument();
    expect(screen.getByText('Ausreißer')).toBeInTheDocument();
  });

  it('renders unpriced cells as null: em-dash plus sr-only "Kein Angebot", never as price', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ preisspiegel: richBundle }));
    renderScreen();
    // Row 1: sup-3 has no cell; row 2: sup-2 and sup-3 have no cell.
    expect(screen.getAllByText('Kein Angebot')).toHaveLength(3);
  });

  it('dims ungrounded prices behind the "Nicht belegt" label', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ preisspiegel: richBundle }));
    renderScreen();
    expect(screen.getByText('Nicht belegt')).toBeInTheDocument();
  });

  it('shows the selection rationale row for positions with a selection', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ preisspiegel: richBundle }));
    renderScreen();
    expect(screen.getByText('Auswahl:')).toBeInTheDocument();
    expect(screen.getByText(/Günstigstes belegtes Angebot\./)).toBeInTheDocument();
  });

  it('shows a shaped skeleton while loading', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ loading: true }));
    renderScreen();
    expect(screen.getByTestId('ps-skeleton')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Preisspiegel wird geladen' })).toBeInTheDocument();
  });

  it('shows the no-tender empty state with the upload CTA that navigates to /upload', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ preisspiegel: null, tender: null, status: null }),
    );
    renderScreen();
    expect(screen.getByTestId('ps-empty-no-tender')).toBeInTheDocument();
    expect(screen.getByText('Kein Angebot geladen')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'LV hochladen' }));
    expect(await screen.findByTestId('upload-stub')).toBeInTheDocument();
  });

  it('shows the no-preisspiegel empty state with the pipeline CTA once a tender is loaded', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(mockValue({ preisspiegel: null }));
    renderScreen();
    expect(screen.getByTestId('ps-empty-pipeline')).toBeInTheDocument();
    expect(screen.getByText('Kein Preisspiegel vorhanden')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Pipeline ansehen' }));
    expect(await screen.findByTestId('pipeline-stub')).toBeInTheDocument();
  });

  it('shows the rows empty state when the preisspiegel carries zero rows', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        preisspiegel: { preisspiegel: { ...preisspiegel, rows: [] }, suppliers: [supplier] },
      }),
    );
    renderScreen();
    expect(screen.getByTestId('ps-empty-rows')).toBeInTheDocument();
    expect(screen.getByText('Keine Preisspiegel-Daten vorhanden')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Pipeline ansehen' })).toBeInTheDocument();
  });
});

describe('PreisspiegelScreen — Eigenpreise aus der Preisdatenbank', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(usePipeline).mockReturnValue(mockValue());
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
    vi.mocked(fetchAtlasLookup).mockReset();
    vi.mocked(fetchAtlasLookup).mockRejectedValue(new ApiError(404, 'kein Atlas-Treffer'));
  });

  it('renders the vault-fills card with the unpriced count and a disabled button without unpriced positions', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        status: {
          ...statusReconciled,
          unpriced_count: 0,
          vault_fill_available: 0,
        },
      }),
    );
    renderScreen();
    expect(screen.getByTestId('vault-fills-card')).toBeInTheDocument();
    expect(screen.getByTestId('vault-fills-count')).toHaveTextContent('0');
    expect(screen.getByTestId('vault-fills-button')).toBeDisabled();
    expect(
      screen.getByText('Keine unbepreisten Positionen. Es gibt nichts zu füllen.'),
    ).toBeInTheDocument();
  });

  it('disables the button outside stage "reconciled"', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        stage: 'compliance_checked',
        status: { ...statusReconciled, stage: 'compliance_checked', vault_fill_available: 0 },
      }),
    );
    renderScreen();
    expect(screen.getByTestId('vault-fills-button')).toBeDisabled();
    expect(
      screen.getByText(
        'Eigenpreise können nur ergänzt werden, solange die Konformitätsprüfung noch nicht gelaufen ist (Phase „Preisspiegel erstellt“).',
      ),
    ).toBeInTheDocument();
  });

  it('calls applyVaultFills and shows the success feedback with the filled positions', async () => {
    const user = userEvent.setup();
    const applyVaultFills = vi.fn().mockResolvedValue({
      filled: ['01.01.07.03.01', 'Z02.01.13.01.02'],
      remaining_unpriced: [],
    });
    vi.mocked(usePipeline).mockReturnValue(mockValue({ applyVaultFills }));
    renderScreen();

    await user.type(screen.getByTestId('vault-fills-reviewer'), 'hans@certus.example.com');
    await user.click(screen.getByTestId('vault-fills-button'));

    expect(applyVaultFills).toHaveBeenCalledWith('hans@certus.example.com');
    const result = await screen.findByTestId('vault-fills-result');
    expect(result).toHaveTextContent('2 Positionen aus belegten Eigenpreisen gefüllt.');
    expect(result).toHaveTextContent('01.01.07.03.01 · Z02.01.13.01.02');
  });

  it('shows the error feedback when the fill fails', async () => {
    const user = userEvent.setup();
    const applyVaultFills = vi.fn().mockResolvedValue(null);
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ applyVaultFills, errorDetail: 'Serverantwort (HTTP 409)' }),
    );
    renderScreen();

    await user.type(screen.getByTestId('vault-fills-reviewer'), 'hans@certus.example.com');
    await user.click(screen.getByTestId('vault-fills-button'));

    const result = await screen.findByTestId('vault-fills-result');
    expect(result).toHaveTextContent('Das Füllen aus der Preisdatenbank ist fehlgeschlagen.');
    expect(result).toHaveTextContent('Serverantwort (HTTP 409)');
  });
});

describe('PreisspiegelScreen — Atlas Preiskorridor', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(usePipeline).mockReturnValue(mockValue({ preisspiegel: richBundle }));
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
    vi.mocked(fetchAtlasLookup).mockReset();
  });

  it('renders the Atlas column and fetches every paged position once, in parallel', async () => {
    mockAtlasMatch();
    renderScreen();
    expect(screen.getByTestId('ps-col-atlas')).toBeInTheDocument();
    await screen.findByTestId('atlas-range-bar-stub');
    expect(fetchAtlasLookup).toHaveBeenCalledTimes(2);
    expect(fetchAtlasLookup).toHaveBeenCalledWith('01.01.03.01.01', { unit: 'm3' });
    expect(fetchAtlasLookup).toHaveBeenCalledWith('01.01.07.03.01', { unit: 'Stk' });
  });

  it('shows the corridor bar with the cheapest grounded unit price as the dot', async () => {
    mockAtlasMatch();
    renderScreen();
    const td = screen.getByTestId('ps-atlas-01.01.03.01.01');
    const bar = await within(td).findByTestId('atlas-range-bar-stub');
    expect(bar).toHaveAttribute('data-low', '40.00');
    expect(bar).toHaveAttribute('data-mid', '80.00');
    expect(bar).toHaveAttribute('data-high', '120.00');
    expect(bar).toHaveAttribute('data-price', '100');
  });

  it('shows the muted em-dash for a position the atlas does not know (404)', async () => {
    mockAtlasMatch();
    renderScreen();
    const td = screen.getByTestId('ps-atlas-01.01.07.03.01');
    await waitFor(() => expect(within(td).getByText('—')).toBeInTheDocument());
  });

  it('flags a cell above the corridor high with the outside-range chip beside the outlier chip', async () => {
    mockAtlasMatch();
    renderScreen();
    const chip = await screen.findByTestId('ps-atlas-outside');
    expect(chip).toHaveAttribute('title', expect.stringContaining('120.00'));
    expect(screen.getAllByTestId('ps-atlas-outside')).toHaveLength(1);
    expect(screen.getByText('Ausreißer')).toBeInTheDocument();
  });

  it('renders the quiet remark chip only on cells that carry a remark', async () => {
    mockAtlasMatch();
    renderScreen();

    // Three quoted/unquoted cells in the fixture, exactly one with a remark.
    const chips = await screen.findAllByTestId('ps-remark');
    expect(chips).toHaveLength(1);
    expect(chips[0]).toHaveAttribute(
      'title',
      "Einheit weicht ab: Angebot nennt 'to', LV nennt 'm3'.",
    );
    expect(chips[0]).toHaveTextContent('Hinweis');
  });
});
