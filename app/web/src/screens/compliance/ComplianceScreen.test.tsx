import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { ComplianceScreen } from '@/screens/compliance/ComplianceScreen';
import { usePipeline, type PipelineContextValue } from '@/state/PipelineContext';
import { useBeleg } from '@/state/BelegContext';
import { ApiError, acknowledgeViolation, exportTenderGaeb, fetchFeatures } from '@/api';
import type { ComplianceReport, Violation } from '@/types/contracts';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: vi.fn(),
}));

vi.mock('@/state/BelegContext', () => ({
  useBeleg: vi.fn(),
}));

vi.mock('@/api', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  acknowledgeViolation: vi.fn(),
  exportTenderGaeb: vi.fn(),
  fetchFeatures: vi.fn(),
}));

const report = (violations: Violation[]): ComplianceReport => ({
  report_id: 'cmp_1',
  tender_id: 'tender-001',
  subject_id: 'plv_1',
  subject_type: 'PricedLV',
  checked_at: '2026-09-03T08:00:00Z',
  validator_version: 't07-fake',
  rules_run: ['R1'],
  violations,
});

function mockValue(overrides: Partial<PipelineContextValue> = {}): PipelineContextValue {
  return {
    tender: {
      pipeline_id: 'pipeline-001',
      stage: 'ingested',
      tender_id: 'tender-001',
      source_document_id: 'doc-001',
      title: 'Hauptbauarbeiten',
      auftraggeber: 'Stadt Wien',
      position_count: 6,
      trade_package_count: 3,
      price_status: 'UNPRICED',
      onlv_version: '3.5',
    },
    status: null,
    review: null,
    preisspiegel: null,
    loading: false,
    working: false,
    error: null,
    errorDetail: null,
    stage: 'compliance_checked',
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

function renderScreen() {
  return render(
    <MemoryRouter>
      <ComplianceScreen />
    </MemoryRouter>,
  );
}

describe('ComplianceScreen — WARNING acknowledgments', () => {
  beforeEach(() => {
    // The screen persists session-local acks in localStorage — start clean.
    window.localStorage.clear();
    vi.mocked(usePipeline).mockReset();
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
    vi.mocked(acknowledgeViolation).mockReset();
    vi.mocked(acknowledgeViolation).mockResolvedValue({ id: 'vio_2', acknowledged_by: 'x' });
  });

  it('restores persisted acks pre-checked and disabled from the report', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        report: report([
          {
            violation_id: 'vio_1',
            code: 'FAKE_WARN_OPEN',
            severity: 'WARNING',
            domain: 'oenorm',
            message: 'offene Warnung',
          },
          {
            violation_id: 'vio_2',
            code: 'FAKE_WARN_ACKED',
            severity: 'WARNING',
            domain: 'oenorm',
            message: 'bestätigte Warnung',
            acknowledged_by: 'reviewer@certus.example.com',
          },
        ]),
      }),
    );
    renderScreen();

    const persisted = screen.getByTestId('compliance-ack-vio_2');
    expect(persisted).toBeChecked();
    expect(persisted).toBeDisabled();
    expect(screen.queryByText('Zur Kenntnis genommen')).toBeInTheDocument();

    const open = screen.getByTestId('compliance-ack-vio_1');
    expect(open).not.toBeChecked();
    expect(open).toBeEnabled();
  });

  it('persists the ack via the API and only then flips local state', async () => {
    const user = userEvent.setup();
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        report: report([
          {
            violation_id: 'vio_1',
            code: 'FAKE_WARN_OPEN',
            severity: 'WARNING',
            domain: 'oenorm',
            message: 'offene Warnung',
          },
        ]),
      }),
    );
    renderScreen();

    await user.click(screen.getByTestId('compliance-ack-vio_1'));

    expect(acknowledgeViolation).toHaveBeenCalledWith('tender-001', 'vio_1');
    await screen.findByText('Zur Kenntnis genommen');
  });

  it('shows an inline error and keeps the checkbox open when the API fails', async () => {
    const user = userEvent.setup();
    vi.mocked(acknowledgeViolation).mockRejectedValue(new ApiError(409, 'blocked'));
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        report: report([
          {
            violation_id: 'vio_1',
            code: 'FAKE_WARN_OPEN',
            severity: 'WARNING',
            domain: 'oenorm',
            message: 'offene Warnung',
          },
        ]),
      }),
    );
    renderScreen();

    await user.click(screen.getByTestId('compliance-ack-vio_1'));

    const error = screen.getByTestId('compliance-ack-error-vio_1');
    expect(error).toBeInTheDocument();
    expect(error.textContent).toContain('409');
    expect(screen.getByTestId('compliance-ack-vio_1')).not.toBeChecked();
  });

  it('documents the persisted storage without the old Lücke note', () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({
        report: report([
          {
            violation_id: 'vio_1',
            code: 'FAKE_WARN_OPEN',
            severity: 'WARNING',
            domain: 'oenorm',
            message: 'offene Warnung',
          },
        ]),
      }),
    );
    renderScreen();

    expect(
      screen.getByText('Die Quittierung wird im Prüfprotokoll gespeichert.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Lücke/)).not.toBeInTheDocument();
    expect(acknowledgeViolation).not.toHaveBeenCalled();
  });
});

describe('ComplianceScreen — GAEB (DA86) export', () => {
  /** jsdom implements no blob URLs — stub the two URL methods the download uses. */
  function stubObjectUrls() {
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      writable: true,
      value: vi.fn(() => 'blob:mock'),
    });
    Object.defineProperty(URL, 'revokeObjectURL', {
      configurable: true,
      writable: true,
      value: vi.fn(),
    });
  }

  const released = {
    approvedBy: 'reviewer@certus.example.com',
    approvedAt: '2026-09-03T09:00:00Z',
  };

  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(usePipeline).mockReset();
    vi.mocked(useBeleg).mockReset();
    vi.mocked(useBeleg).mockReturnValue({ selection: null, selectBeleg: vi.fn() });
    vi.mocked(exportTenderGaeb).mockReset();
    stubObjectUrls();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    // Remove the jsdom stubs so other describes see the pristine URL class.
    Reflect.deleteProperty(URL, 'createObjectURL');
    Reflect.deleteProperty(URL, 'revokeObjectURL');
  });

  it('hides the GAEB affordance when the gaeb_export flag is off (GET /features)', async () => {
    vi.mocked(fetchFeatures).mockResolvedValue({
      flags: { gaeb_export: { enabled: false, description: 'GAEB-Export' } },
    });
    vi.mocked(usePipeline).mockReturnValue(mockValue(released));
    renderScreen();

    await waitFor(() =>
      expect(screen.queryByTestId('export-gaeb-download')).not.toBeInTheDocument(),
    );
    // The ONLV path stays fully intact.
    expect(screen.getByTestId('export-download')).toBeEnabled();
  });

  it('downloads the GAEB file on click (flag on)', async () => {
    const user = userEvent.setup();
    vi.mocked(fetchFeatures).mockResolvedValue({ flags: { gaeb_export: { enabled: true } } });
    vi.mocked(exportTenderGaeb).mockResolvedValue({
      filename: 'Hauptbauarbeiten.X86',
      content: '<GAEB/>',
      report: report([]),
    });
    vi.mocked(usePipeline).mockReturnValue(mockValue(released));
    renderScreen();

    await user.click(await screen.findByTestId('export-gaeb-download'));

    expect(exportTenderGaeb).toHaveBeenCalledWith(
      'tender-001',
      expect.objectContaining({ approved_by: '' }),
    );
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('export-gaeb-success')).toBeInTheDocument();
  });

  it('shows the quiet feature-off note (warn, not ko) on 404 and keeps ONLV intact', async () => {
    const user = userEvent.setup();
    vi.mocked(fetchFeatures).mockResolvedValue({ flags: {} });
    vi.mocked(exportTenderGaeb).mockRejectedValue(new ApiError(404, 'GAEB-Export deaktiviert.'));
    vi.mocked(usePipeline).mockReturnValue(mockValue(released));
    renderScreen();

    await user.click(await screen.findByTestId('export-gaeb-download'));

    const note = screen.getByTestId('export-gaeb-disabled');
    expect(note).toBeInTheDocument();
    expect(note.textContent).toContain('GAEB-Export ist nicht aktiviert.');
    // An expected feature-off state is never a hard error.
    expect(screen.queryByTestId('export-gaeb-error')).not.toBeInTheDocument();
    expect(screen.getByTestId('export-download')).toBeEnabled();
  });

  it('uses the export error path for any other failure (e.g. 403)', async () => {
    const user = userEvent.setup();
    vi.mocked(fetchFeatures).mockResolvedValue({ flags: { gaeb_export: { enabled: true } } });
    vi.mocked(exportTenderGaeb).mockRejectedValue(new ApiError(403, 'keine Freigabe'));
    vi.mocked(usePipeline).mockReturnValue(mockValue(released));
    renderScreen();

    await user.click(await screen.findByTestId('export-gaeb-download'));

    expect(screen.getByTestId('export-gaeb-error')).toBeInTheDocument();
    expect(screen.queryByTestId('export-gaeb-disabled')).not.toBeInTheDocument();
  });
});
