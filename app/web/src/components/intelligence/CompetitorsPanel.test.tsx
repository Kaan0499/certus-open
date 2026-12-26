import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { CompetitorsPanel } from '@/components/intelligence/CompetitorsPanel';
import { ApiError } from '@/api';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchCompetitors: vi.fn(),
  };
});

import { fetchCompetitors, type Competitor } from '@/api';

const mockFetch = fetchCompetitors as ReturnType<typeof vi.fn>;

const competitors: Competitor[] = [
  {
    entity_id: 'ent-1',
    name: 'BEISPIEL Hoch- und Tiefbau GmbH',
    relevance_score: 7,
    total_awards: 12,
    total_award_value: 120000000,
    avg_contract_value: 11781767.62,
    active_regions: ['AT22', 'AT13', 'AT31'],
    active_cpv_codes: ['45210000'],
    is_active: true,
    last_award_date: '2026-08-01',
    awards_last_12m: 4,
    segment_share: 0.35,
  },
  {
    entity_id: 'ent-2',
    name: 'Elektro Wien GmbH',
    relevance_score: 3,
    total_awards: 2,
    total_award_value: 190000,
    avg_contract_value: 95000,
    active_regions: ['AT13'],
    active_cpv_codes: ['45310000'],
    is_active: true,
    last_award_date: '2026-07-20',
    awards_last_12m: 2,
    segment_share: 0.12,
  },
];

beforeEach(() => {
  mockFetch.mockReset();
});

describe('CompetitorsPanel', () => {
  it('renders ranked competitors with relevance, win counts and award values', async () => {
    mockFetch.mockResolvedValue(competitors);
    render(<CompetitorsPanel cpvCodes={['45210000']} region="AT13" />);

    // loading skeleton first
    expect(screen.getByLabelText('Wettbewerber werden geladen')).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });
    expect(screen.getByText('Elektro Wien GmbH')).toBeInTheDocument();
    // strong relevance badge (7) rendered
    expect(screen.getByText('7')).toBeInTheDocument();
    // formatted award value — de-AT renders the EUR symbol as a PREFIX
    expect(screen.getByText(/€\s*120\.000\.000/)).toBeInTheDocument();
    // win count rendered (number in its own cell; the unit lives in a nested span)
    expect(screen.getByText('12')).toBeInTheDocument();
    // "Zuschläge" appears once in the column header and once per row (both counts are plural)
    expect(screen.getAllByText('Zuschläge')).toHaveLength(3);
    // region badges labeled with the Austrian state names
    expect(screen.getByText('Steiermark')).toBeInTheDocument();
    // both competitors are active in Wien (AT13) -> two badges
    expect(screen.getAllByText('Wien')).toHaveLength(2);

    // the committed query carries the tender context
    expect(mockFetch).toHaveBeenCalledWith(
      expect.objectContaining({
        cpv_codes: ['45210000'],
        region: 'AT13',
        limit: 10,
      }),
    );
  });

  it('renders names as plain text when no onSelect handler is provided', async () => {
    mockFetch.mockResolvedValue(competitors);
    render(<CompetitorsPanel cpvCodes={['45210000']} />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });
    // read-only context: the name is not a drill-down button
    expect(
      screen.queryByRole('button', {
        name: 'Profil von BEISPIEL Hoch- und Tiefbau GmbH öffnen',
      }),
    ).not.toBeInTheDocument();
  });

  it('calls onSelect with the competitor when a ranked name is clicked', async () => {
    mockFetch.mockResolvedValue(competitors);
    const onSelect = vi.fn();
    render(<CompetitorsPanel cpvCodes={['45210000']} onSelect={onSelect} />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });
    fireEvent.click(
      screen.getByRole('button', {
        name: 'Profil von BEISPIEL Hoch- und Tiefbau GmbH öffnen',
      }),
    );
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledWith(competitors[0]);
  });

  it('shows the empty state when no competitors match', async () => {
    mockFetch.mockResolvedValue([]);
    render(<CompetitorsPanel cpvCodes={['45310000']} />);

    await waitFor(() => {
      expect(screen.getByText('Keine Wettbewerber gefunden')).toBeInTheDocument();
    });
  });

  it('shows a German network error banner when the server is unreachable', async () => {
    mockFetch.mockRejectedValue(new ApiError(0, 'network'));
    render(<CompetitorsPanel />);

    await waitFor(() => {
      expect(screen.getByText('Der Certus-Server ist nicht erreichbar.')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Erneut versuchen' })).toBeInTheDocument();
  });

  it('shows an auth hint when the session cookie is missing', async () => {
    mockFetch.mockRejectedValue(new ApiError(401, 'Nicht angemeldet.'));
    render(<CompetitorsPanel />);

    await waitFor(() => {
      expect(
        screen.getByText('Nicht angemeldet — die Wettbewerber-Ansicht benötigt eine Sitzung.'),
      ).toBeInTheDocument();
    });
  });

  it('guards an empty CPV input client-side without a second fetch', async () => {
    mockFetch.mockResolvedValue(competitors);
    render(<CompetitorsPanel cpvCodes={['45210000']} />);
    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });

    const input = screen.getByLabelText('CPV-Codes (kommagetrennt)');
    fireEvent.change(input, { target: { value: '' } });
    // fireEvent wraps the click in act(), so the guard's state update flushes
    // synchronously — a raw .click() would not, leaving the alert unrendered.
    fireEvent.click(screen.getByRole('button', { name: 'Wettbewerber suchen' }));

    expect(screen.getByText('Bitte mindestens einen CPV-Code angeben.')).toBeInTheDocument();
    // guard fired before any additional server call
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

  it('shows the tender title as context and re-queries on new notice props', async () => {
    mockFetch.mockResolvedValue(competitors);
    const { rerender } = render(
      <CompetitorsPanel cpvCodes={['45210000']} tenderTitle="Umfahrung St. Pölten" />,
    );
    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });
    expect(screen.getByText(/Umfahrung St\. Pölten/)).toBeInTheDocument();

    // a new notice context re-derives the committed query (no stale state)
    rerender(<CompetitorsPanel cpvCodes={['45310000']} tenderTitle="Elektro Umspannwerk" />);
    await waitFor(() => {
      expect(mockFetch).toHaveBeenLastCalledWith(
        expect.objectContaining({ cpv_codes: ['45310000'] }),
      );
    });
  });

  it('reports the fetched competitors through onResult without a second request', async () => {
    mockFetch.mockResolvedValue(competitors);
    const onResult = vi.fn();
    render(<CompetitorsPanel cpvCodes={['45210000']} onResult={onResult} />);

    await waitFor(() => {
      expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    });
    expect(onResult).toHaveBeenCalledWith(competitors);
    // the callback is a derived view, never a second fetch
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

  it('passes null through onResult when the fetch fails (not a misleading empty list)', async () => {
    mockFetch.mockRejectedValue(new ApiError(0, 'network'));
    const onResult = vi.fn();
    render(<CompetitorsPanel onResult={onResult} />);

    await waitFor(() => {
      expect(onResult).toHaveBeenCalledWith(null);
    });
  });

  it('ignores a stale response when the region changes mid-flight', async () => {
    // first request (old region) stays pending…
    let resolveStale!: (v: Competitor[]) => void;
    mockFetch.mockReturnValueOnce(
      new Promise<Competitor[]>((resolve) => {
        resolveStale = resolve;
      }),
    );
    // …while the second (new region) resolves immediately
    mockFetch.mockResolvedValueOnce(competitors);

    const onResult = vi.fn();
    const { rerender } = render(
      <CompetitorsPanel cpvCodes={['45210000']} region="AT13" onResult={onResult} />,
    );

    // switch region BEFORE the first response lands
    rerender(<CompetitorsPanel cpvCodes={['45210000']} region="AT22" onResult={onResult} />);

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledTimes(2);
    });

    // now the stale first response arrives — it must be ignored entirely
    resolveStale([{ ...competitors[0], name: 'STALEBAG (should never render)' }]);
    await waitFor(() => {
      expect(onResult).toHaveBeenCalledTimes(1);
    });
    expect(onResult).toHaveBeenCalledWith(competitors);
    expect(screen.queryByText('STALEBAG (should never render)')).not.toBeInTheDocument();
  });
});
