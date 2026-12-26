import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ContractorDrawer } from '@/components/intelligence/ContractorDrawer';
import { ApiError, type ContractorDetail } from '@/api';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchContractor: vi.fn(),
  };
});

import { fetchContractor } from '@/api';

const mockFetch = fetchContractor as ReturnType<typeof vi.fn>;

const detail: ContractorDetail = {
  entity_id: 'ent-1',
  name: 'BEISPIEL Hoch- und Tiefbau GmbH',
  total_awards: 12,
  total_award_value: 120000000,
  avg_contract_value: 11781767.62,
  active_regions: ['AT22', 'AT13'],
  active_cpv_codes: ['45210000', '45220000'],
  is_active: true,
  last_award_date: '2026-08-01',
  median_contract_value: 9800000,
  win_rate_estimate: 0.42,
  first_award_date: '2021-03-15',
  awards_last_12m: 4,
  value_last_12m: 42000000,
  profile_data: {
    quarterly_award_counts: {
      '2024-Q3': 1,
      '2024-Q4': 2,
      '2025-Q1': 3,
      '2025-Q2': 0,
      '2025-Q3': 2,
      '2025-Q4': 4,
      '2026-Q1': 3,
      '2026-Q2': 1,
    },
    quarterly_award_values: {
      '2024-Q3': '100000.00',
      '2024-Q4': '250000.00',
      '2025-Q1': '300000.00',
      '2025-Q2': '0.00',
      '2025-Q3': '200000.00',
      '2025-Q4': '400000.00',
      '2026-Q1': '350000.00',
      '2026-Q2': '120000.00',
    },
    top_authorities: [
      { entity_id: 'auth-1', name: 'Stadt Wien', awards: 5 },
      { entity_id: 'auth-2', name: 'Land Steiermark', awards: 3 },
    ],
    average_award_value_trend: 'rising',
  },
  computed_at: '2026-08-08T10:00:00Z',
};

const competitorB: ContractorDetail = {
  entity_id: 'ent-2',
  name: 'MUSTERBAU AG',
  total_awards: 34,
  total_award_value: 512000000,
  avg_contract_value: 15058823.53,
  active_regions: ['AT13', 'AT31'],
  active_cpv_codes: ['45210000'],
  is_active: true,
  last_award_date: '2026-07-15',
  median_contract_value: 12000000,
  win_rate_estimate: 0.35,
  first_award_date: '2008-05-02',
  awards_last_12m: 9,
  value_last_12m: 150000000,
  profile_data: {
    quarterly_award_counts: {
      '2024-Q3': 4,
      '2024-Q4': 3,
      '2025-Q1': 5,
      '2025-Q2': 2,
      '2025-Q3': 4,
      '2025-Q4': 6,
      '2026-Q1': 5,
      '2026-Q2': 5,
    },
    quarterly_award_values: {
      '2024-Q3': '400000.00',
      '2024-Q4': '300000.00',
      '2025-Q1': '500000.00',
      '2025-Q2': '200000.00',
      '2025-Q3': '400000.00',
      '2025-Q4': '600000.00',
      '2026-Q1': '500000.00',
      '2026-Q2': '500000.00',
    },
    top_authorities: [
      { entity_id: 'auth-3', name: 'DEMOFIN', awards: 8 },
      { entity_id: 'auth-4', name: 'ÖBB Infrastruktur', awards: 6 },
    ],
    average_award_value_trend: 'falling',
  },
  computed_at: '2026-08-08T10:00:00Z',
};

const CANDIDATES = [
  { entityId: 'ent-1', name: 'BEISPIEL Hoch- und Tiefbau GmbH' },
  { entityId: 'ent-2', name: 'MUSTERBAU AG' },
];

beforeEach(() => {
  mockFetch.mockReset();
});

describe('ContractorDrawer', () => {
  it('does not fetch while closed (entityId null)', () => {
    render(<ContractorDrawer entityId={null} name={null} onClose={() => {}} />);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('fetches the profile on open and shows the loading skeleton first', async () => {
    mockFetch.mockResolvedValue(detail);
    render(<ContractorDrawer entityId="ent-1" name="BEISPIEL" onClose={() => {}} />);

    expect(screen.getByLabelText('Auftragnehmer-Profil wird geladen')).toBeInTheDocument();

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith('ent-1');
    });
  });

  it('renders headline stats, quarterly trend, top authorities and badges', async () => {
    mockFetch.mockResolvedValue(detail);
    render(<ContractorDrawer entityId="ent-1" name="BEISPIEL" onClose={() => {}} />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    // headline stats (de-AT EUR prefix)
    expect(screen.getByText(/€\s*120\.000\.000/)).toBeInTheDocument();
    expect(screen.getByText('Gewinnrate (Schätzung)')).toBeInTheDocument();
    expect(screen.getByText('42 %')).toBeInTheDocument();
    expect(screen.getByText('4 Zuschläge')).toBeInTheDocument();

    // quarterly trend chart
    expect(screen.getByLabelText('Zuschläge je Quartal (letzte 8 Quartale)')).toBeInTheDocument();

    // trend badge: rising
    expect(screen.getByText('Ø Auftragswert: steigend')).toBeInTheDocument();

    // top authorities
    expect(screen.getByText('Wichtigste Auftraggeber')).toBeInTheDocument();
    expect(screen.getByText('Stadt Wien')).toBeInTheDocument();
    expect(screen.getByText('Land Steiermark')).toBeInTheDocument();
    expect(screen.getByText('5 Zuschläge')).toBeInTheDocument();

    // regions + sectors
    expect(screen.getByText('Steiermark')).toBeInTheDocument();
    expect(screen.getByText('Wien')).toBeInTheDocument();
    expect(screen.getByText('45210000')).toBeInTheDocument();

    // active badge + profile age
    expect(screen.getByText('Aktiv — Zuschlag in den letzten 12 Monaten')).toBeInTheDocument();
  });

  it('shows a German network error banner with retry', async () => {
    mockFetch.mockRejectedValue(new ApiError(0, 'network'));
    const onClose = vi.fn();
    render(<ContractorDrawer entityId="ent-1" name="BEISPIEL" onClose={onClose} />);

    await waitFor(() => {
      expect(screen.getByText('Der Certus-Server ist nicht erreichbar.')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Erneut versuchen' })).toBeInTheDocument();
  });

  it('shows an auth hint on 401', async () => {
    mockFetch.mockRejectedValue(new ApiError(401, 'Nicht angemeldet.'));
    render(<ContractorDrawer entityId="ent-1" name="BEISPIEL" onClose={() => {}} />);

    await waitFor(() => {
      expect(
        screen.getByText('Nicht angemeldet — das Auftragnehmer-Profil benötigt eine Sitzung.'),
      ).toBeInTheDocument();
    });
  });

  it('shows an honest message when the contractor profile does not exist (404)', async () => {
    mockFetch.mockRejectedValue(new ApiError(404, 'unbekannter Auftragnehmer'));
    render(<ContractorDrawer entityId="ent-1" name="BEISPIEL" onClose={() => {}} />);

    await waitFor(() => {
      expect(screen.getByText('Auftragnehmer nicht gefunden.')).toBeInTheDocument();
    });
  });

  it('retries the fetch after an error', async () => {
    mockFetch.mockRejectedValueOnce(new ApiError(0, 'network'));
    mockFetch.mockResolvedValueOnce(detail);
    render(<ContractorDrawer entityId="ent-1" name="BEISPIEL" onClose={() => {}} />);

    await waitFor(() => {
      expect(screen.getByText('Der Certus-Server ist nicht erreichbar.')).toBeInTheDocument();
    });
    // fireEvent wraps the click in act(), so the retry's state updates flush
    // synchronously — a raw .click() would not, leaving the fetch un-triggered.
    fireEvent.click(screen.getByRole('button', { name: 'Erneut versuchen' }));

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });
    expect(mockFetch).toHaveBeenCalledTimes(2);
  });

  it('renders empty profile_data states honestly', async () => {
    mockFetch.mockResolvedValue({ ...detail, profile_data: null });
    render(<ContractorDrawer entityId="ent-1" name="BEISPIEL" onClose={() => {}} />);

    await waitFor(() => {
      expect(screen.getByText('Noch keine Quartals-Trenddaten vorhanden.')).toBeInTheDocument();
    });
    expect(screen.getByText('Noch keine Auftraggeber-Zuordnung vorhanden.')).toBeInTheDocument();
  });

  it('offers compare candidates and excludes the current contractor', async () => {
    mockFetch.mockResolvedValue(detail);
    render(
      <ContractorDrawer
        entityId="ent-1"
        name="BEISPIEL"
        onClose={() => {}}
        candidates={CANDIDATES}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    const select = screen.getByLabelText('Zum Vergleich auswählen') as HTMLSelectElement;
    const options = Array.from(select.options).map((o) => o.textContent);
    // "Nicht vergleichen" + MUSTERBAU AG; the current contractor is NOT offered
    expect(options).toContain('Nicht vergleichen');
    expect(options).toContain('MUSTERBAU AG');
    expect(options).not.toContain('BEISPIEL Hoch- und Tiefbau GmbH');
  });

  it('fetches and renders the side-by-side comparison with winner highlights', async () => {
    mockFetch.mockResolvedValueOnce(detail).mockResolvedValueOnce(competitorB);
    render(
      <ContractorDrawer
        entityId="ent-1"
        name="BEISPIEL"
        onClose={() => {}}
        candidates={CANDIDATES}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    // choose MUSTERBAU as the comparison partner
    fireEvent.change(screen.getByLabelText('Zum Vergleich auswählen'), {
      target: { value: 'ent-2' },
    });

    await waitFor(() => {
      expect(mockFetch).toHaveBeenLastCalledWith('ent-2');
    });

    // compare section renders both names and the diff table
    await waitFor(() => {
      expect(screen.getByText('Direktvergleich')).toBeInTheDocument();
    });
    // MUSTERBAU appears in the selector option AND the mini-chart name — the
    // mini chart is the section markup, so assert via its aria-label instead.
    expect(screen.getByLabelText('Zuschläge je Quartal — MUSTERBAU AG')).toBeInTheDocument();
    // legend: A = BEISPIEL · B = MUSTERBAU
    expect(
      screen.getByText(/A = BEISPIEL Hoch- und Tiefbau GmbH · B = MUSTERBAU AG/),
    ).toBeInTheDocument();
    // MUSTERBAU has more awards (34 > 12) -> its cell is marked führend
    expect(screen.getAllByLabelText('führend').length).toBeGreaterThan(0);
    // both quarterly mini charts render
    expect(
      screen.getByLabelText('Zuschläge je Quartal — BEISPIEL Hoch- und Tiefbau GmbH'),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Zuschläge je Quartal — MUSTERBAU AG')).toBeInTheDocument();
    // region union: Wien in both, Steiermark only A, Oberösterreich only B
    expect(screen.getByText('Wien · beide')).toBeInTheDocument();
    expect(screen.getByText('Steiermark · nur A')).toBeInTheDocument();
    expect(screen.getByText('Oberösterreich · nur B')).toBeInTheDocument();
  });

  it("clears the comparison when 'Nicht vergleichen' is chosen", async () => {
    mockFetch.mockResolvedValueOnce(detail).mockResolvedValueOnce(competitorB);
    render(
      <ContractorDrawer
        entityId="ent-1"
        name="BEISPIEL"
        onClose={() => {}}
        candidates={CANDIDATES}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText('Zum Vergleich auswählen'), {
      target: { value: 'ent-2' },
    });
    await waitFor(() => {
      expect(screen.getByText('Direktvergleich')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText('Zum Vergleich auswählen'), {
      target: { value: '' },
    });
    await waitFor(() => {
      expect(screen.queryByText('Direktvergleich')).not.toBeInTheDocument();
    });
    // only the primary profile remains — the compare section markup is gone.
    // (The <option> for MUSTERBAU legitimately stays in the selector, so assert
    // on the legend and the mini chart, not on the name text.)
    expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    expect(
      screen.queryByText(/A = BEISPIEL Hoch- und Tiefbau GmbH · B = MUSTERBAU AG/),
    ).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Zuschläge je Quartal — MUSTERBAU AG')).not.toBeInTheDocument();
  });

  it('shows an honest error and retry for a failed comparison fetch', async () => {
    mockFetch.mockResolvedValueOnce(detail);
    mockFetch.mockRejectedValueOnce(new ApiError(0, 'network'));
    render(
      <ContractorDrawer
        entityId="ent-1"
        name="BEISPIEL"
        onClose={() => {}}
        candidates={CANDIDATES}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText('Zum Vergleich auswählen'), {
      target: { value: 'ent-2' },
    });

    await waitFor(() => {
      expect(screen.getByText('Der Certus-Server ist nicht erreichbar.')).toBeInTheDocument();
    });
    // the primary profile is still rendered below the compare error — in
    // compare mode the drawer title is "A vs B", so assert a headline stat
    // that only exists in the primary profile section.
    expect(screen.getByText('Zuschläge gesamt')).toBeInTheDocument();
    expect(screen.getByText('42 %')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Erneut versuchen' })).toBeInTheDocument();
  });
});
