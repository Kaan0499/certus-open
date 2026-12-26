import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MarketOverviewScreen } from '@/screens/market/MarketOverviewScreen';
import {
  ApiError,
  type AwardRecordView,
  type Competitor,
  type ContractorDetail,
  type MarketSnapshot,
  type MarketTrends,
} from '@/api';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchMarketOverview: vi.fn(),
    fetchMarketRegional: vi.fn(),
    fetchMarketTrends: vi.fn(),
    fetchCompetitors: vi.fn(),
    fetchAwards: vi.fn(),
    fetchContractor: vi.fn(),
  };
});

import {
  fetchAwards,
  fetchCompetitors,
  fetchContractor,
  fetchMarketOverview,
  fetchMarketRegional,
  fetchMarketTrends,
} from '@/api';

const mockOverview = fetchMarketOverview as ReturnType<typeof vi.fn>;
const mockRegional = fetchMarketRegional as ReturnType<typeof vi.fn>;
const mockTrends = fetchMarketTrends as ReturnType<typeof vi.fn>;
const mockCompetitors = fetchCompetitors as ReturnType<typeof vi.fn>;
const mockAwards = fetchAwards as ReturnType<typeof vi.fn>;
const mockContractor = fetchContractor as ReturnType<typeof vi.fn>;

const overview: MarketSnapshot = {
  period_start: '2025-08-09',
  period_end: '2026-08-09',
  region: null,
  total_notices: 55,
  total_awards: 45,
  total_award_value: 200000000,
  avg_award_value: 4400000,
  unique_contractors: 33,
  unique_authorities: 26,
  top_contractors: [
    { entity_id: 'ent-1', name: 'BEISPIEL Hoch- und Tiefbau GmbH', value: 120000000 },
    { entity_id: 'ent-2', name: 'MUSTERBAU AG', value: 17800000 },
  ],
  top_authorities: [
    { entity_id: 'auth-1', name: 'Stadt Wien', awards: 12 },
    { entity_id: 'auth-2', name: 'Land Niederösterreich', awards: 8 },
  ],
};

const REGION_NAMES: Record<string, string> = {
  AT11: 'Burgenland',
  AT12: 'Niederösterreich',
  AT13: 'Wien',
  AT21: 'Kärnten',
  AT22: 'Steiermark',
  AT31: 'Oberösterreich',
  AT32: 'Salzburg',
  AT33: 'Tirol',
  AT34: 'Vorarlberg',
};

const regional: MarketSnapshot[] = Object.keys(REGION_NAMES).map((nuts, idx) => ({
  period_start: '2025-08-09',
  period_end: '2026-08-09',
  region: nuts,
  total_notices: 5,
  total_awards: idx + 1,
  total_award_value: (idx + 1) * 1000000,
  avg_award_value: (idx + 1) * 200000,
  unique_contractors: idx + 1,
  unique_authorities: 2,
  top_contractors: [],
  top_authorities: [],
}));

const trends: MarketTrends = {
  trending_sectors: [
    {
      cpv_prefix: '4531',
      name: 'Elektroinstallation',
      current_count: 16,
      prior_count: 13,
      change_pct: 23.1,
    },
    {
      cpv_prefix: '4522',
      name: 'Ingenieurbau',
      current_count: 9,
      prior_count: 12,
      change_pct: -25,
    },
  ],
  seasonality: {
    monthly_averages: { '01': 2.5, '05': 4, '12': 3 },
    peak: 'month-05',
    trough: 'month-01',
    note: 'peak/trough by average tender volume',
  },
  as_of: '2026-08-09',
};

const competitor: Competitor = {
  entity_id: 'ent-1',
  name: 'Elektro Wien GmbH',
  relevance_score: 7,
  total_awards: 12,
  total_award_value: 120000000,
  avg_contract_value: 11781767.62,
  active_regions: ['AT22'],
  active_cpv_codes: ['45210000'],
  is_active: true,
  last_award_date: '2026-08-01',
  awards_last_12m: 4,
  segment_share: 0.4,
};

const award: AwardRecordView = {
  notice_id: '000001-2024',
  tender_title: 'Generalsanierung Volksschule Musterstadt',
  winner_entity_id: 'ent-1',
  winner_name: 'Metallbau Selvinor GmbH',
  authority_name: 'Magistrat Musterstadt - Hochbau',
  award_value: 100200.5,
  currency: 'EUR',
  award_date: '2026-07-30',
  region: 'AT22',
  procedure_type: 'open',
  source: 'TED',
  source_url: 'https://ted.europa.eu/en/notice/000001-2024/xml',
};

const awardB: AwardRecordView = {
  notice_id: '000002-2024',
  tender_title: 'Neubau Feuerwehrhaus Musterdorf',
  winner_entity_id: 'ent-3',
  winner_name: 'Dorr AG',
  authority_name: 'Gemeinde Musterdorf',
  award_value: 1850000,
  currency: 'EUR',
  award_date: '2026-07-15',
  region: 'AT22',
  procedure_type: 'open',
  source: 'TED',
  source_url: 'https://ted.europa.eu/en/notice/000002-2024/xml',
};

const contractorDetail: ContractorDetail = {
  entity_id: 'ent-1',
  name: 'BEISPIEL Hoch- und Tiefbau GmbH',
  total_awards: 12,
  total_award_value: 120000000,
  avg_contract_value: 11781767.62,
  active_regions: ['AT22', 'AT13'],
  active_cpv_codes: ['45210000'],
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

beforeEach(() => {
  mockOverview.mockReset();
  mockRegional.mockReset();
  mockTrends.mockReset();
  mockCompetitors.mockReset();
  mockAwards.mockReset();
  mockContractor.mockReset();
});

describe('MarketOverviewScreen', () => {
  it('renders the headline Austrian construction stats', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    render(<MarketOverviewScreen />);

    // loading skeleton first
    expect(screen.getByLabelText('Marktdaten werden geladen')).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    // headline numbers (de-AT: EUR symbol as prefix)
    expect(screen.getByText('55')).toBeInTheDocument();
    expect(screen.getByText('45')).toBeInTheDocument();
    expect(screen.getByText(/€\s*200\.000\.000/)).toBeInTheDocument();
    expect(screen.getByText(/€\s*4\.400\.000/)).toBeInTheDocument();
    expect(screen.getByText('33')).toBeInTheDocument();
    expect(screen.getByText('26')).toBeInTheDocument();
  });

  it('renders the top contractors and top authorities with names', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });
    expect(screen.getByText('MUSTERBAU AG')).toBeInTheDocument();
    expect(screen.getByText(/€\s*120\.000\.000/)).toBeInTheDocument();
    expect(screen.getByText('Stadt Wien')).toBeInTheDocument();
    expect(screen.getByText('12 Ausschreibungen')).toBeInTheDocument();
    expect(screen.getByText('Land Niederösterreich')).toBeInTheDocument();
  });

  it('renders all 9 regional states with award bars', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('Burgenland')).toBeInTheDocument();
    });
    for (const name of Object.values(REGION_NAMES)) {
      expect(screen.getByText(name)).toBeInTheDocument();
    }
    // 9 rows each carry "N Zuschläge · € …"
    expect(screen.getAllByText(/Zuschläge ·/)).toHaveLength(9);
  });

  it('renders trending sectors with signed change badges', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('Elektroinstallation')).toBeInTheDocument();
    });
    expect(screen.getByText('Ingenieurbau')).toBeInTheDocument();
    // up-badge shows +23,1% (de-AT comma), down-badge shows -25%
    expect(screen.getByText('+23,1%')).toBeInTheDocument();
    expect(screen.getByText('-25%')).toBeInTheDocument();
  });

  it('renders the seasonality chart with month labels', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(
        screen.getByLabelText('Saisonales Ausschreibungs-Volumen nach Monat'),
      ).toBeInTheDocument();
    });
    expect(screen.getByText('Jän')).toBeInTheDocument();
    expect(screen.getByText('Mai')).toBeInTheDocument();
    expect(screen.getByText('Dez')).toBeInTheDocument();
  });

  it('shows a German network error banner with retry', async () => {
    mockOverview.mockRejectedValue(new ApiError(0, 'network'));
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('Der Certus-Server ist nicht erreichbar.')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Erneut versuchen' })).toBeInTheDocument();
  });

  it('shows an auth hint when the session cookie is missing', async () => {
    mockOverview.mockRejectedValue(new ApiError(401, 'Nicht angemeldet.'));
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(
        screen.getByText('Nicht angemeldet — die Marktübersicht benötigt eine Sitzung.'),
      ).toBeInTheDocument();
    });
  });

  it('shows honest empty states when trends and seasonality have no data', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue({
      trending_sectors: [],
      seasonality: { monthly_averages: {}, peak: null, trough: null, note: 'no data' },
      as_of: '2026-08-09',
    });
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(
        screen.getByText(
          'Noch keine Trenddaten — sobald mehr Zuschläge vorliegen, erscheinen hier wachsende Gewerke.',
        ),
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText(
        'Noch keine Saisondaten — die Auswertung braucht mehrere Monate Ausschreibungs-Historie.',
      ),
    ).toBeInTheDocument();
  });

  it('renders the Bundesländer selector with all 9 states', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });
    const select = screen.getByLabelText('Bundesland wählen') as HTMLSelectElement;
    // "Ganz Österreich" + 9 states
    expect(select.options.length).toBe(10);
    expect(select.options[0].textContent).toBe('Ganz Österreich');
    for (const name of Object.values(REGION_NAMES)) {
      const matches = Array.from(select.options).filter((o) => o.textContent?.startsWith(name));
      expect(matches).toHaveLength(1);
    }
  });

  it('loads the per-state landscape (competitors + awards) when a Bundesland is chosen', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    mockCompetitors.mockResolvedValue([competitor]);
    mockAwards.mockResolvedValue([award]);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    const select = screen.getByLabelText('Bundesland wählen') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'AT22' } });

    // Both per-state endpoints are queried for the NUTS-2 region.
    await waitFor(() => {
      expect(mockCompetitors).toHaveBeenCalledWith(
        expect.objectContaining({ region: 'AT22', cpv_codes: ['45'] }),
      );
    });
    expect(mockAwards).toHaveBeenCalledWith(expect.objectContaining({ region: 'AT22', limit: 20 }));

    // Landscape heading + competitor ranking + recent award row. The winner
    // appears in the panel's table AND in the share card (derived from the
    // same response) — hence the double match.
    await waitFor(() => {
      expect(screen.getByText('Wettbewerbslandschaft Steiermark (AT22)')).toBeInTheDocument();
    });
    expect(screen.getByText('Wettbewerber in Steiermark')).toBeInTheDocument();
    expect(screen.getAllByText('Elektro Wien GmbH')).toHaveLength(2);
    expect(screen.getByText('Jüngste Zuschläge in Steiermark')).toBeInTheDocument();
    expect(screen.getByText('Metallbau Selvinor GmbH')).toBeInTheDocument();

    // The market-share card derives from the SAME competitors response:
    // the single competitor holds 100% of the returned award volume.
    await waitFor(() => {
      expect(screen.getByText('100 %')).toBeInTheDocument();
    });
    expect(
      screen.getByLabelText('Marktanteile nach Auftragsvolumen — aufsummiert 100 Prozent'),
    ).toBeInTheDocument();
  });

  it('highlights the selected state in the regional breakdown', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    mockCompetitors.mockResolvedValue([]);
    mockAwards.mockResolvedValue([]);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('Burgenland')).toBeInTheDocument();
    });

    const select = screen.getByLabelText('Bundesland wählen') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'AT13' } });

    // The hint text only appears once a state is selected.
    await waitFor(() => {
      expect(screen.getByText(/Wien ist hervorgehoben/)).toBeInTheDocument();
    });
    expect(screen.getByText('Wettbewerbslandschaft Wien (AT13)')).toBeInTheDocument();

    // No competitors in the region -> the share card shows its honest empty state.
    await waitFor(() => {
      expect(screen.getByText('Noch keine Marktanteile')).toBeInTheDocument();
    });
  });

  it('opens the contractor drawer with compare candidates when a Top-Auftragnehmer row is clicked', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    mockContractor.mockResolvedValue(contractorDetail);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    fireEvent.click(
      screen.getByRole('button', { name: 'Profil von BEISPIEL Hoch- und Tiefbau GmbH öffnen' }),
    );

    await waitFor(() => {
      expect(mockContractor).toHaveBeenCalledWith('ent-1');
    });
    await waitFor(() => {
      expect(screen.getByText('Wichtigste Auftraggeber')).toBeInTheDocument();
    });
    // "Stadt Wien" appears twice once the drawer is open: in the
    // Top-Auftraggeber card AND in the drawer's authority list.
    expect(screen.getAllByText('Stadt Wien')).toHaveLength(2);

    // The drawer offers the other top contractor as a compare candidate
    // (the clicked contractor itself is excluded).
    const compareSelect = screen.getByLabelText('Zum Vergleich auswählen') as HTMLSelectElement;
    const options = Array.from(compareSelect.options).map((o) => o.textContent);
    expect(options).toContain('MUSTERBAU AG');
    expect(options).not.toContain('BEISPIEL Hoch- und Tiefbau GmbH');
  });

  it('drills into the Bundesland landscape when a regional bar is clicked', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    mockCompetitors.mockResolvedValue([]);
    mockAwards.mockResolvedValue([]);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('Burgenland')).toBeInTheDocument();
    });

    // click the Kärnten bar -> selects AT21
    fireEvent.click(
      screen.getByRole('button', {
        name: 'Wettbewerbslandschaft Kärnten öffnen',
      }),
    );

    await waitFor(() => {
      expect(screen.getByText('Wettbewerbslandschaft Kärnten (AT21)')).toBeInTheDocument();
    });
    // and the region selector reflects the drill-down
    const select = screen.getByLabelText('Bundesland wählen') as HTMLSelectElement;
    expect(select.value).toBe('AT21');
  });

  it('opens the contractor drawer from a landscape panel row with the landscape as compare candidates', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    // Two landscape competitors: Elektro Wien (ent-1) + a Steiermark peer that
    // is NOT in the Austria-wide top 10 (MUSTERBAU/BEISPIEL are, Dorr is not).
    const dorr: Competitor = { ...competitor, entity_id: 'ent-3', name: 'Dorr Bau GmbH' };
    mockCompetitors.mockResolvedValue([competitor, dorr]);
    mockAwards.mockResolvedValue([]);
    mockContractor.mockResolvedValue(contractorDetail);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    const select = screen.getByLabelText('Bundesland wählen') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'AT22' } });

    // Landscape loads: each competitor appears in the panel table AND the
    // share card (both rendered from the same response).
    await waitFor(() => {
      expect(screen.getAllByText('Elektro Wien GmbH')).toHaveLength(2);
    });

    // The panel table row is the FIRST "Profil von … öffnen" button in the
    // DOM (the share-card row for the same entity is the second).
    fireEvent.click(
      screen.getAllByRole('button', {
        name: 'Profil von Elektro Wien GmbH öffnen',
      })[0],
    );

    await waitFor(() => {
      expect(mockContractor).toHaveBeenCalledWith('ent-1');
    });
    await waitFor(() => {
      expect(screen.getByText('Wichtigste Auftraggeber')).toBeInTheDocument();
    });

    // Compare candidates come from the LANDSCAPE list — Dorr (the landscape
    // peer) is offered, MUSTERBAU (Austria-wide top-10 only) is NOT.
    const compareSelect = screen.getByLabelText('Zum Vergleich auswählen') as HTMLSelectElement;
    const options = Array.from(compareSelect.options).map((o) => o.textContent);
    expect(options).toContain('Dorr Bau GmbH');
    expect(options).not.toContain('MUSTERBAU AG');
    expect(options).not.toContain('Elektro Wien GmbH');
  });

  it('opens the contractor drawer from a MarketShareCard row', async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    mockCompetitors.mockResolvedValue([competitor]);
    mockAwards.mockResolvedValue([]);
    mockContractor.mockResolvedValue(contractorDetail);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    const select = screen.getByLabelText('Bundesland wählen') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'AT22' } });

    await waitFor(() => {
      expect(screen.getAllByText('Elektro Wien GmbH')).toHaveLength(2);
    });

    // The MarketShareCard row is the SECOND "Profil von … öffnen" button in
    // the DOM (the panel table row for the same entity is the first) — but
    // it opens the SAME drawer.
    fireEvent.click(
      screen.getAllByRole('button', {
        name: 'Profil von Elektro Wien GmbH öffnen',
      })[1],
    );

    await waitFor(() => {
      expect(mockContractor).toHaveBeenCalledWith('ent-1');
    });
    await waitFor(() => {
      expect(screen.getByText('Wichtigste Auftraggeber')).toBeInTheDocument();
    });
  });

  it("drills from an award row to the winner's profile with region winners as compare candidates", async () => {
    mockOverview.mockResolvedValue(overview);
    mockRegional.mockResolvedValue(regional);
    mockTrends.mockResolvedValue(trends);
    mockCompetitors.mockResolvedValue([]);
    // Two resolved winners in this region: Metallbau Selvinor (ent-1) and a
    // region peer Dorr AG (ent-3) that is NOT in the Austria-wide top 10.
    mockAwards.mockResolvedValue([award, awardB]);
    mockContractor.mockResolvedValue(contractorDetail);
    render(<MarketOverviewScreen />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    const select = screen.getByLabelText('Bundesland wählen') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'AT22' } });

    // The resolved winner renders as a drill-down button in the awards table.
    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: 'Profil von Metallbau Selvinor GmbH öffnen' }),
      ).toBeInTheDocument();
    });

    fireEvent.click(
      screen.getByRole('button', { name: 'Profil von Metallbau Selvinor GmbH öffnen' }),
    );

    await waitFor(() => {
      expect(mockContractor).toHaveBeenCalledWith('ent-1');
    });
    await waitFor(() => {
      expect(screen.getByText('Wichtigste Auftraggeber')).toBeInTheDocument();
    });

    // Compare candidates come from the OTHER resolved winners of this region
    // (Dorr AG) — the clicked winner and the Austria-wide top 10 (MUSTERBAU)
    // are NOT offered.
    const compareSelect = screen.getByLabelText('Zum Vergleich auswählen') as HTMLSelectElement;
    const options = Array.from(compareSelect.options).map((o) => o.textContent);
    expect(options).toContain('Dorr AG');
    expect(options).not.toContain('Metallbau Selvinor GmbH');
    expect(options).not.toContain('MUSTERBAU AG');
  });
});
