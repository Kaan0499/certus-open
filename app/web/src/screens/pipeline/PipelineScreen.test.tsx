import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { PipelineScreen } from '@/screens/pipeline/PipelineScreen';
import { usePipeline, type PipelineContextValue } from '@/state/PipelineContext';
import type { PipelineStatusResponse } from '@/api';
import type { ComplianceReport, Supplier, Violation } from '@/types/contracts';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: vi.fn(),
}));

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchSuppliers: vi.fn(),
    fetchCompetitors: vi.fn(),
  };
});

import { fetchCompetitors, fetchSuppliers } from '@/api';

const tender = {
  pipeline_id: 'pipeline-001',
  stage: 'ingested' as const,
  tender_id: 'tender-001',
  source_document_id: 'doc-001',
  title: 'Hauptbauarbeiten Umfahrung St. Pölten',
  auftraggeber: 'Landesstraßenverwaltung NÖ',
  position_count: 142,
  trade_package_count: 7,
  price_status: 'UNPRICED' as const,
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

const emptySupplier: Supplier = {
  supplier_id: 'sup-1',
  name: 'Bau GmbH & Co KG',
  email: 'angebote@bau-demo.example.com',
  trades: ['MAURER'],
  active: true,
};

function violation(id: string, severity: Violation['severity']): Violation {
  return {
    violation_id: id,
    code: `R${id}`,
    severity,
    domain: 'completeness',
    message: 'Beispielverstoß',
    position_number: '01.01.001',
    remediation: 'Position bepreisen',
  };
}

const koReport: ComplianceReport = {
  report_id: 'report-001',
  tender_id: 'tender-001',
  subject_id: 'subject-001',
  subject_type: 'priced_lv',
  checked_at: '2026-09-03T10:00:00Z',
  rules_run: ['R1'],
  violations: [violation('1', 'KO')],
};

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

function renderPipeline() {
  return render(
    <MemoryRouter initialEntries={['/pipeline']}>
      <PipelineScreen />
    </MemoryRouter>,
  );
}

describe('PipelineScreen — Stage-Ledger', () => {
  beforeEach(() => {
    vi.mocked(usePipeline).mockReset();
    vi.mocked(usePipeline).mockReturnValue(mockValue());
    vi.mocked(fetchSuppliers).mockReset();
    vi.mocked(fetchSuppliers).mockResolvedValue({ suppliers: [emptySupplier] });
    vi.mocked(fetchCompetitors).mockReset();
    vi.mocked(fetchCompetitors).mockResolvedValue([]);
  });

  it('renders the blankslate with one upload action when no tender is loaded', () => {
    renderPipeline();
    expect(screen.getByText('Noch kein Angebot geladen')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'LV hochladen' })).toBeInTheDocument();
  });

  it('renders skeleton rows in place of the ledger while the status loads', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ loading: true }));
    renderPipeline();
    expect(screen.getByTestId('pipeline-skeleton')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'LV hochladen' })).not.toBeInTheDocument();
  });

  it('renders the 8-stage ledger with the current step marked and the suppliers panel', async () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, status: { ...status, stage: 'ingested' }, stage: 'ingested' }),
    );
    renderPipeline();
    await screen.findByTestId('suppliers-directory');
    expect(screen.getByTestId('pipeline-ledger')).toBeInTheDocument();
    expect(screen.getByText('Parsen')).toBeInTheDocument();
    expect(screen.getByText('Freigabe & Export')).toBeInTheDocument();
    expect(screen.getAllByText('Aktuell')).toHaveLength(1);
    expect(screen.getAllByText('Offen')).toHaveLength(7);
    expect(screen.queryByText('Erledigt')).not.toBeInTheDocument();
  });

  it('shows the quiet forward link to the review at stage reconciled', () => {
    vi.mocked(usePipeline).mockReturnValue(mockValue({ tender, status, stage: 'reconciled' }));
    renderPipeline();
    const link = screen.getByRole('link', { name: /Weiter zur Preisprüfung/ });
    expect(link).toHaveAttribute('href', '/review');
  });

  it('marks the halted gate row as failed with the KO reason inline', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        tender,
        status: { ...status, stage: 'halted', halted: true, export_blocked: true },
        stage: 'halted',
        halted: true,
        report: koReport,
        blocked: true,
      }),
    );
    renderPipeline();
    expect(screen.getAllByText('Fehlgeschlagen')).toHaveLength(1);
    expect(screen.getByTestId('halted-alert')).toBeInTheDocument();
    expect(screen.getByText('Export gesperrt')).toBeInTheDocument();
    expect(screen.getByText('R1')).toBeInTheDocument();
    expect(screen.getByText('Beispielverstoß')).toBeInTheDocument();
    expect(screen.getByText('01.01.001')).toBeInTheDocument();
  });

  it('marks every row done after export and links on to the Preisspiegel', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ tender, status: { ...status, stage: 'exported' }, stage: 'exported' }),
    );
    renderPipeline();
    expect(screen.getAllByText('Erledigt')).toHaveLength(8);
    const link = screen.getByRole('link', { name: /Weiter zum Preisspiegel/ });
    expect(link).toHaveAttribute('href', '/preisspiegel');
  });

  it('routes the passed gate on to the release screen', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        tender,
        status: { ...status, stage: 'compliance_checked' },
        stage: 'compliance_checked',
      }),
    );
    renderPipeline();
    expect(screen.getByText('Prüfung bestanden')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: /Weiter zur Freigabe/ });
    expect(link).toHaveAttribute('href', '/compliance');
  });
});
