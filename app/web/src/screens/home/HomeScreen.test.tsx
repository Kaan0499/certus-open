import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { HomeScreen } from '@/screens/home/HomeScreen';
import { usePipeline, type PipelineContextValue } from '@/state/PipelineContext';
import {
  fetchVault,
  type PipelineStatusResponse,
  type PreisspiegelBundle,
  type TenderUploadResult,
  type VaultRecord,
} from '@/api';
import type { ComplianceReport, Violation } from '@/types/contracts';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: vi.fn(),
}));

vi.mock('@/api', () => ({
  fetchVault: vi.fn(),
}));

const tender: TenderUploadResult = {
  pipeline_id: 'pipeline-001',
  stage: 'ingested',
  tender_id: 'tender-001',
  source_document_id: 'doc-001',
  title: 'Hauptbauarbeiten Umfahrung St. Pölten',
  auftraggeber: 'Landesstraßenverwaltung NÖ',
  position_count: 142,
  trade_package_count: 7,
  price_status: 'UNPRICED',
  onlv_version: '3.5',
};

const status: PipelineStatusResponse = {
  pipeline_id: 'pipeline-001',
  stage: 'reconciled',
  halted: false,
  position_count: 142,
  package_count: 7,
  request_count: 6,
  request_ids: ['req-1'],
  quote_count: 5,
  priced_position_count: 120,
  unpriced_count: 22,
  export_blocked: false,
  export_ready: false,
  report: null,
  ko_violation_codes: [],
  warnings: [],
};

function violation(id: string, severity: Violation['severity']): Violation {
  return {
    violation_id: id,
    code: `R${id}`,
    severity,
    domain: 'completeness',
    message: 'Beispielverstoß',
  };
}

const report: ComplianceReport = {
  report_id: 'report-001',
  tender_id: 'tender-001',
  subject_id: 'subject-001',
  subject_type: 'priced_lv',
  checked_at: '2026-09-03T10:00:00Z',
  rules_run: ['R1'],
  violations: [
    violation('1', 'KO'),
    violation('2', 'WARNING'),
    violation('3', 'WARNING'),
    violation('4', 'INFO'),
  ],
};

const preisspiegel: PreisspiegelBundle = {
  preisspiegel: {
    preisspiegel_id: 'ps-001',
    tender_id: 'tender-001',
    package_ids: ['pkg-1'],
    supplier_ids: ['sup-1'],
    currency: 'EUR',
    generated_at: '2026-09-03T10:00:00Z',
    rows: [
      {
        position_number: '01.01.001',
        quantity: 12,
        unit: 'm³',
        cells: [],
        selected_supplier_id: null,
        selection_rationale: null,
      },
    ],
    gaps: [],
  },
  suppliers: [],
};

function vaultRecord(id: string, quality: string[]): VaultRecord {
  return {
    id,
    position_text: 'Beton C25/30 einbauen und abziehen',
    gaeb_code: '01.29.0012',
    unit: 'm³',
    price_raw: '120.50',
    price_valorized: '120.50',
    date: '2026-08-01',
    supplier: 'Betonbau GmbH',
    project: 'Umfahrung St. Pölten',
    provenance: { source: 'offer', doc: 'lv-2025.xlsx', page: 3, line: 12 },
    quality,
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
    stage: null,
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

function renderHome() {
  return render(
    <MemoryRouter>
      <HomeScreen />
    </MemoryRouter>,
  );
}

describe('HomeScreen', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(usePipeline).mockReturnValue(mockValue());
    vi.mocked(fetchVault).mockReset();
    vi.mocked(fetchVault).mockResolvedValue({ records: [] });
  });

  it('renders the Übersicht header and the upload invitation when no tender is loaded', () => {
    renderHome();
    expect(screen.getByTestId('home-screen')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Übersicht' })).toBeInTheDocument();
    expect(screen.getByTestId('home-empty-card')).toBeInTheDocument();
    expect(screen.getByText('Noch kein Angebot geladen')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'LV hochladen' })).toBeInTheDocument();
  });

  it('renders a skeleton in place of the next-action card while the first load runs', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ loading: true }));
    renderHome();
    expect(screen.getByTestId('home-screen')).toBeInTheDocument();
    expect(screen.queryByTestId('home-empty-card')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'LV hochladen' })).not.toBeInTheDocument();
  });

  it('shows the tender, the current stage and the stage-dependent next action', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, status, stage: status.stage, halted: false }),
    );
    renderHome();
    expect(screen.getByTestId('home-next-card')).toBeInTheDocument();
    expect(screen.getByText('Hauptbauarbeiten Umfahrung St. Pölten')).toBeInTheDocument();
    expect(screen.getAllByText('Preisspiegel erstellt').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Preisprüfung öffnen' })).toBeInTheDocument();
  });

  it('routes early stages to the pipeline view as the next action', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, status: { ...status, stage: 'matched' }, stage: 'matched' }),
    );
    renderHome();
    expect(screen.getByRole('button', { name: 'Pipeline ansehen' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Preisprüfung öffnen' })).not.toBeInTheDocument();
  });

  it('renders the stage summary card with halted state and the real counts', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, status, stage: status.stage, halted: false }),
    );
    renderHome();
    expect(screen.getByTestId('home-stage-card')).toBeInTheDocument();
    expect(screen.getByText('Verarbeitungsstand')).toBeInTheDocument();
    expect(screen.getByText('Positionen')).toBeInTheDocument();
    expect(screen.getByText('Bepreist')).toBeInTheDocument();
    expect(screen.getByText('Unbepreist')).toBeInTheDocument();
    expect(screen.getByText('142')).toBeInTheDocument();
    expect(screen.getByText('120')).toBeInTheDocument();
    expect(screen.getByText('22')).toBeInTheDocument();
  });

  it('marks the halted state with a text label next to the stage name', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        tender,
        status: { ...status, stage: 'halted', halted: true, export_blocked: true },
        stage: 'halted',
        halted: true,
      }),
    );
    renderHome();
    expect(screen.getAllByText('Export gesperrt').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Prüfung öffnen' })).toBeInTheDocument();
  });

  it('shows the ko-tinted export-blocked note with a link to the price review', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, status: { ...status, export_blocked: true }, stage: status.stage }),
    );
    renderHome();
    expect(screen.getByTestId('home-blocked-note')).toBeInTheDocument();
    expect(screen.getByText('Export gesperrt')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: 'Preisprüfung öffnen' });
    expect(link).toHaveAttribute('href', '/review');
  });

  it('renders the compliance snapshot with per-severity counts when a report exists', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        tender,
        status,
        stage: status.stage,
        report,
        blocked: true,
      }),
    );
    renderHome();
    expect(screen.getByTestId('home-compliance-card')).toBeInTheDocument();
    expect(screen.getByTestId('home-severity-ko')).toHaveTextContent('KO');
    expect(screen.getByTestId('home-severity-ko')).toHaveTextContent('1');
    expect(screen.getByTestId('home-severity-warning')).toHaveTextContent('2');
    expect(screen.getByTestId('home-severity-info')).toHaveTextContent('1');
    expect(screen.getByRole('link', { name: /Prüfung öffnen/ })).toHaveAttribute(
      'href',
      '/compliance',
    );
  });

  it('omits the compliance card when no report data exists', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ tender, status, stage: status.stage }));
    renderHome();
    expect(screen.queryByTestId('home-compliance-card')).not.toBeInTheDocument();
  });

  it('renders the Preisspiegel link card when the bundle is loaded', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, status, stage: status.stage, preisspiegel }),
    );
    renderHome();
    expect(screen.getByTestId('home-preisspiegel-card')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: /Preisspiegel/ });
    expect(link).toHaveAttribute('href', '/preisspiegel');
  });

  it('renders the price database card from the vault next to the stage card', async () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, status, stage: status.stage, halted: false }),
    );
    vi.mocked(fetchVault).mockResolvedValue({
      records: [vaultRecord('vr-1', ['user-confirmed']), vaultRecord('vr-2', [])],
    });
    renderHome();
    expect(await screen.findByTestId('home-vault-card')).toBeInTheDocument();
    expect(screen.getByTestId('home-stat-vault')).toHaveTextContent('2');
    expect(screen.getByTestId('home-stat-confirmed')).toHaveTextContent('1');
  });

  it('omits the price database card when the vault is unavailable', async () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, status, stage: status.stage, halted: false }),
    );
    vi.mocked(fetchVault).mockRejectedValue(new Error('network down'));
    renderHome();
    expect(await screen.findByTestId('home-stage-card')).toBeInTheDocument();
    expect(screen.queryByTestId('home-vault-card')).not.toBeInTheDocument();
  });

  it('keeps the empty state focused: no secondary cards without a tender', async () => {
    vi.mocked(fetchVault).mockResolvedValue({ records: [] });
    renderHome();
    await screen.findByTestId('home-empty-card');
    expect(screen.queryByTestId('home-vault-card')).not.toBeInTheDocument();
    expect(screen.queryByTestId('home-stage-card')).not.toBeInTheDocument();
  });
});
