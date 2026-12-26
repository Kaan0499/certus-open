import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CalibrationPanel } from './CalibrationPanel';
import { ApiError } from '@/api';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchCalibration: vi.fn(),
  };
});

import { fetchCalibration } from '@/api';
const mockFetchCalibration = fetchCalibration as ReturnType<typeof vi.fn>;

const REPORT = {
  status: 'ok',
  org_id: 'org-1',
  stats: {
    total_suggestions: 40,
    accepts: 30,
    edits: 6,
    flags: 4,
    sample_size: 40,
    accept_rate: 0.75,
    edit_rate: 0.15,
    flag_rate: 0.1,
    mean_confidence_accepted: 0.91,
    mean_confidence_edited: 0.72,
    p25_confidence_accepted: 0.85,
    p75_confidence_edited: 0.8,
    mean_price_deviation: 0.12,
  },
  recommendation: {
    threshold: 0.62,
    confirm_count_n: 2,
    rationale: 'p75 der Korrektur-Konfidenz liegt unter der aktiven Schwelle.',
  },
  constants_in_effect: {
    threshold: 0.5,
    w_sim: 0.7,
    w_recency: 0.3,
    confirm_count_n: 3,
  },
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe('CalibrationPanel', () => {
  it('renders status, rates and the advisory recommendation with drift markers', async () => {
    mockFetchCalibration.mockResolvedValue(REPORT);
    render(<CalibrationPanel />);

    await waitFor(() => {
      expect(screen.getByText('Empfehlung (beratend)')).toBeInTheDocument();
    });
    expect(screen.getByText('75,0 %')).toBeInTheDocument();
    expect(screen.getAllByText(/aktiv: 0,50/).length).toBeGreaterThan(0);
    expect(screen.getByText('Bestätigungen N:')).toBeInTheDocument();
  });

  it('shows the retry error state when the fetch fails', async () => {
    mockFetchCalibration.mockRejectedValue(new ApiError(0, 'network'));
    render(<CalibrationPanel />);

    await waitFor(() => {
      expect(screen.getByText(/Kalibrierbericht konnte nicht geladen werden/)).toBeInTheDocument();
    });
  });

  it('copies the env exports to the clipboard, mirroring calibrate_engine.py', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    mockFetchCalibration.mockResolvedValue(REPORT);
    render(<CalibrationPanel />);

    await waitFor(() => {
      expect(screen.getByText('Empfehlung (beratend)')).toBeInTheDocument();
    });
    await userEvent.click(screen.getByRole('button', { name: 'Als Umgebung exportieren' }));

    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(
        'CERTUS_PRICING_THRESHOLD=0.62\nCERTUS_PRICING_CONFIRM_N=2',
      );
    });
    expect(await screen.findByText('Kopiert')).toBeInTheDocument();
    expect(screen.queryByTestId('calibration-env-lines')).not.toBeInTheDocument();
  });

  it('falls back to showing the env lines when the clipboard rejects', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('denied'));
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    mockFetchCalibration.mockResolvedValue(REPORT);
    render(<CalibrationPanel />);

    await waitFor(() => {
      expect(screen.getByText('Empfehlung (beratend)')).toBeInTheDocument();
    });
    await userEvent.click(screen.getByRole('button', { name: 'Als Umgebung exportieren' }));

    const lines = await screen.findByTestId('calibration-env-lines');
    expect(lines).toHaveTextContent('CERTUS_PRICING_THRESHOLD=0.62');
    expect(lines).toHaveTextContent('CERTUS_PRICING_CONFIRM_N=2');
    expect(screen.getByText(/Kopieren fehlgeschlagen/)).toBeInTheDocument();
  });
});
