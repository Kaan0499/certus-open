import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { UploadScreen } from '@/screens/upload/UploadScreen';
import { GAEB_EXTENSIONS, detectImportFormat } from '@/screens/upload/importFormats';
import { usePipeline, type PipelineContextValue } from '@/state/PipelineContext';
import {
  ApiError,
  fetchFeatures,
  fetchOrgPricingPreferences,
  seedVaultFromAtlas,
  type QuotaErrorBody,
  type TenderUploadResult,
} from '@/api';

vi.mock('@/state/PipelineContext', () => ({
  usePipeline: vi.fn(),
}));

vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>();
  return {
    ...actual,
    fetchFeatures: vi.fn(),
    fetchOrgPricingPreferences: vi.fn(),
    seedVaultFromAtlas: vi.fn(),
  };
});

/** 402 body of the tender-quota gate (core/billing/entitlements.py). */
const QUOTA_BODY: QuotaErrorBody = {
  code: 'tender_limit_reached',
  plan: 'starter',
  limit: 5,
  overage_price_cents: 0,
};

function mockQuotaUpload(): PipelineContextValue {
  return mockValue({
    upload: vi.fn(async () => {
      throw new ApiError(402, 'Payment Required', QUOTA_BODY);
    }),
  });
}

function mockValue(overrides: Partial<PipelineContextValue> = {}): PipelineContextValue {
  const base: PipelineContextValue = {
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
  };
  return Object.assign(base, overrides);
}

function renderScreen() {
  return render(
    <MemoryRouter>
      <UploadScreen />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.mocked(usePipeline).mockReturnValue(mockValue());
  window.localStorage.clear();
  vi.mocked(fetchFeatures).mockResolvedValue({ flags: {}, demo_mode: false });
  vi.mocked(fetchOrgPricingPreferences).mockResolvedValue({
    default_pricing_region: 'AT',
    default_atlas_source: null,
  });
  vi.mocked(seedVaultFromAtlas).mockResolvedValue({
    seeded: 12,
    skipped_existing: 3,
    errors: [],
  });
});

describe('UploadScreen import options', () => {
  const UPLOADED = { tender_id: 't-1' } as TenderUploadResult;

  it('renders the options block and defaults the region to the org preference (AT)', async () => {
    renderScreen();
    expect(screen.getByTestId('upload-options')).toBeInTheDocument();
    expect(screen.getByText('Import-Optionen')).toBeInTheDocument();
    expect(screen.getByText('Preisdatenbank aus Atlas befüllen')).toBeInTheDocument();
    expect(await screen.findByTestId('upload-region')).toHaveValue('AT');
  });

  it('keeps the seed toggle OFF by default and does not seed after upload', async () => {
    const value = mockValue({ upload: vi.fn(async () => UPLOADED) });
    vi.mocked(usePipeline).mockReturnValue(value);
    const user = userEvent.setup();
    renderScreen();
    expect(screen.getByTestId('upload-seed-atlas')).not.toBeChecked();
    await user.upload(screen.getByTestId('onlv-file-input'), new File(['<ONLV/>'], 'tender.onlv'));
    expect(value.upload).toHaveBeenCalledTimes(1);
    expect(seedVaultFromAtlas).not.toHaveBeenCalled();
  });

  it('seeds the vault from the atlas with the chosen region when toggled on', async () => {
    const value = mockValue({ upload: vi.fn(async () => UPLOADED) });
    vi.mocked(usePipeline).mockReturnValue(value);
    const user = userEvent.setup();
    renderScreen();
    await user.click(screen.getByTestId('upload-seed-atlas'));
    expect(screen.getByTestId('upload-seed-atlas')).toBeChecked();
    expect(window.localStorage.getItem('certus.upload.seedAtlas')).toBe('1');
    await user.upload(screen.getByTestId('onlv-file-input'), new File(['<ONLV/>'], 'tender.onlv'));
    expect(seedVaultFromAtlas).toHaveBeenCalledWith({
      atlas_source: 'EXAMPLE',
      region: 'AT',
    });
    expect(await screen.findByTestId('seed-atlas-status')).toHaveTextContent(
      '12 befüllt, 3 übersprungen',
    );
  });

  it('falls back to the DE region when the org preferences request fails', async () => {
    vi.mocked(fetchOrgPricingPreferences).mockRejectedValue(new Error('offline'));
    renderScreen();
    expect(screen.getByTestId('upload-options')).toBeInTheDocument();
    expect(await screen.findByTestId('upload-region')).toHaveValue('DE');
  });
});

describe('UploadScreen format detection', () => {
  it('routes an .onlv file to the upload endpoint', async () => {
    const value = mockValue();
    vi.mocked(usePipeline).mockReturnValue(value);
    const user = userEvent.setup();
    renderScreen();
    const input = screen.getByTestId('onlv-file-input');
    await user.upload(input, new File(['<ONLV/>'], 'tender.onlv'));
    expect(value.upload).toHaveBeenCalledTimes(1);
    expect(value.importTender).not.toHaveBeenCalled();
  });

  it.each(GAEB_EXTENSIONS)('routes a %s file to the import endpoint', async (ext) => {
    const value = mockValue();
    vi.mocked(usePipeline).mockReturnValue(value);
    const user = userEvent.setup();
    renderScreen();
    const input = screen.getByTestId('onlv-file-input');
    await user.upload(input, new File(['<GAEB/>'], `tender${ext}`));
    expect(value.importTender).toHaveBeenCalledTimes(1);
    expect(value.upload).not.toHaveBeenCalled();
  });

  it('rejects unsupported extensions with the localized hint', async () => {
    const value = mockValue();
    vi.mocked(usePipeline).mockReturnValue(value);
    renderScreen();
    // The file input's accept list filters unsupported extensions natively,
    // so the rejection branch is exercised through the drop-zone handler.
    fireEvent.drop(screen.getByTestId('drop-zone'), {
      dataTransfer: { files: [new File(['MZ'], 'evil.exe')] },
    });
    expect(value.upload).not.toHaveBeenCalled();
    expect(value.importTender).not.toHaveBeenCalled();
    expect(await screen.findByText(/Nur ONLV- oder GAEB-Dateien/)).toBeInTheDocument();
  });

  it('shows the detected format as a badge after a valid GAEB file is chosen', async () => {
    const user = userEvent.setup();
    renderScreen();
    expect(screen.queryByTestId('format-badge')).toBeNull();
    await user.upload(screen.getByTestId('onlv-file-input'), new File(['#begin'], 'p.gaeb'));
    expect(screen.getByTestId('format-badge')).toHaveTextContent('GAEB');
  });
});

describe('UploadScreen dropzone states', () => {
  it('switches the dropzone copy while a file is dragged over and back on leave', () => {
    renderScreen();
    expect(screen.getByText('LV-Datei hierher ziehen')).toBeInTheDocument();
    fireEvent.dragOver(screen.getByTestId('drop-zone'));
    expect(screen.getByText('Datei loslassen')).toBeInTheDocument();
    fireEvent.dragLeave(screen.getByTestId('drop-zone'));
    expect(screen.getByText('LV-Datei hierher ziehen')).toBeInTheDocument();
  });

  it('offers the retry action when an error is present', async () => {
    vi.mocked(usePipeline).mockReturnValue(
      mockValue({ error: 'Serverantwort (HTTP 500)', errorDetail: 'boom' }),
    );
    renderScreen();
    expect(await screen.findByText('Erneut versuchen')).toBeInTheDocument();
  });

  it('shows no retry action without an error', () => {
    renderScreen();
    expect(screen.queryByText('Erneut versuchen')).toBeNull();
  });
});

describe('UploadScreen quota gate', () => {
  it('renders the upgrade state when the upload rejects with the 402 quota body', async () => {
    vi.mocked(usePipeline).mockReturnValue(mockQuotaUpload());
    const user = userEvent.setup();
    renderScreen();
    await user.upload(screen.getByTestId('onlv-file-input'), new File(['<ONLV/>'], 'tender.onlv'));
    expect(await screen.findByTestId('upload-quota')).toBeInTheDocument();
    expect(screen.getByText('Angebotslimit erreicht')).toBeInTheDocument();
    expect(screen.getByText(/Tarif starter umfasst 5 Angebote/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tarif ansehen' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Erneut versuchen' })).toBeInTheDocument();
  });

  it('navigates to /billing via the primary upgrade action', async () => {
    vi.mocked(usePipeline).mockReturnValue(mockQuotaUpload());
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route path="/" element={<UploadScreen />} />
          <Route path="/billing" element={<div data-testid="plans-probe">Tarife</div>} />
        </Routes>
      </MemoryRouter>,
    );
    await user.upload(screen.getByTestId('onlv-file-input'), new File(['<ONLV/>'], 'tender.onlv'));
    await user.click(await screen.findByRole('button', { name: 'Tarif ansehen' }));
    expect(screen.getByTestId('plans-probe')).toBeInTheDocument();
  });

  it('resets the upgrade state on retry so a new file can be chosen', async () => {
    vi.mocked(usePipeline).mockReturnValue(mockQuotaUpload());
    const user = userEvent.setup();
    renderScreen();
    await user.upload(screen.getByTestId('onlv-file-input'), new File(['<ONLV/>'], 'tender.onlv'));
    expect(await screen.findByTestId('upload-quota')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Erneut versuchen' }));
    expect(screen.queryByTestId('upload-quota')).toBeNull();
    expect(screen.queryByText('Angebotslimit erreicht')).toBeNull();
  });
});

describe('UploadScreen demo-mode redirect', () => {
  const UPLOADED = { tender_id: 't-1' } as TenderUploadResult;

  function renderRoutes() {
    return render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route path="/" element={<UploadScreen />} />
          <Route path="/pipeline" element={<div data-testid="pipeline-probe">Pipeline</div>} />
          <Route path="/pricing" element={<div data-testid="pricing-probe">Preisfindung</div>} />
        </Routes>
      </MemoryRouter>,
    );
  }

  it('navigates to /pricing after a successful upload in demo mode', async () => {
    vi.mocked(fetchFeatures).mockResolvedValue({ flags: {}, demo_mode: true });
    const value = mockValue({ upload: vi.fn(async () => UPLOADED) });
    vi.mocked(usePipeline).mockReturnValue(value);
    const user = userEvent.setup();
    renderRoutes();

    await user.upload(screen.getByTestId('onlv-file-input'), new File(['<ONLV/>'], 'tender.onlv'));

    expect(value.upload).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId('pricing-probe')).toBeInTheDocument();
    expect(screen.queryByTestId('pipeline-probe')).not.toBeInTheDocument();
  });

  it('keeps the /pipeline destination for non-demo users', async () => {
    const value = mockValue({ upload: vi.fn(async () => UPLOADED) });
    vi.mocked(usePipeline).mockReturnValue(value);
    const user = userEvent.setup();
    renderRoutes();

    await user.upload(screen.getByTestId('onlv-file-input'), new File(['<ONLV/>'], 'tender.onlv'));

    expect(value.upload).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId('pipeline-probe')).toBeInTheDocument();
    expect(screen.queryByTestId('pricing-probe')).not.toBeInTheDocument();
  });
});

describe('detectImportFormat', () => {
  it.each([
    ['tender.onlv', 'onlv'],
    ['TENDER.ONLV', 'onlv'],
    ['tender.xml', 'gaeb'],
    ['ausschreibung.gaeb', 'gaeb'],
    ['file.x31', 'gaeb'],
    ['phase.d83', 'gaeb'],
    ['phase.d86', 'gaeb'],
    ['virus.exe', null],
    ['readme.txt', null],
    ['noext', null],
  ])('detects %s as %s', (filename, expected) => {
    expect(detectImportFormat(filename)).toBe(expected);
  });
});
