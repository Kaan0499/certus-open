import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { RecentAwardsCard } from '@/components/intelligence/RecentAwardsCard';
import { ApiError, type AwardRecordView } from '@/api';

vi.mock('@/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('@/api')>();
  return {
    ...mod,
    fetchAwards: vi.fn(),
  };
});

import { fetchAwards } from '@/api';

const mockAwards = fetchAwards as ReturnType<typeof vi.fn>;

const award: AwardRecordView = {
  notice_id: '000001-2024',
  tender_title: 'Generalsanierung Volksschule Musterstadt',
  winner_entity_id: 'ent-1',
  winner_name: 'Metallbau Selvinor GmbH',
  authority_name: 'Magistrat Musterstadt - Hochbau',
  award_value: 100200.5,
  currency: 'EUR',
  award_date: '2026-07-30',
  region: 'AT13',
  procedure_type: 'open',
  source: 'TED',
  source_url: 'https://ted.europa.eu/en/notice/000001-2024/xml',
};

beforeEach(() => {
  mockAwards.mockReset();
});

describe('RecentAwardsCard', () => {
  it('queries awards for the region and renders the rows', async () => {
    mockAwards.mockResolvedValue([award]);
    render(<RecentAwardsCard region="AT13" />);

    expect(screen.getByLabelText('Zuschläge werden geladen')).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('Metallbau Selvinor GmbH')).toBeInTheDocument();
    });
    expect(mockAwards).toHaveBeenCalledWith(expect.objectContaining({ region: 'AT13', limit: 20 }));
    expect(screen.getByText('Generalsanierung Volksschule Musterstadt')).toBeInTheDocument();
    expect(screen.getByText('Magistrat Musterstadt - Hochbau')).toBeInTheDocument();
    // de-AT EUR format
    expect(screen.getByText(/€\s*100\.200,50/)).toBeInTheDocument();
    // date formatted de-AT
    expect(screen.getByText('30.07.2026')).toBeInTheDocument();
  });

  it('reports fetched rows via onResult and fires onSelect on a resolved winner click', async () => {
    const onResult = vi.fn();
    const onSelect = vi.fn();
    mockAwards.mockResolvedValue([award]);
    render(<RecentAwardsCard region="AT13" onResult={onResult} onSelect={onSelect} />);

    await waitFor(() => {
      expect(screen.getByText('Metallbau Selvinor GmbH')).toBeInTheDocument();
    });
    expect(onResult).toHaveBeenCalledWith([award]);

    fireEvent.click(
      screen.getByRole('button', { name: 'Profil von Metallbau Selvinor GmbH öffnen' }),
    );
    expect(onSelect).toHaveBeenCalledWith(award);
  });

  it('stays read-only (plain winner text) when no onSelect is provided', async () => {
    mockAwards.mockResolvedValue([award]);
    render(<RecentAwardsCard region="AT13" />);

    await waitFor(() => {
      expect(screen.getByText('Metallbau Selvinor GmbH')).toBeInTheDocument();
    });
    expect(
      screen.queryByRole('button', {
        name: 'Profil von Metallbau Selvinor GmbH öffnen',
      }),
    ).not.toBeInTheDocument();
  });

  it('keeps an unresolved winner (no entity id) as plain text even with onSelect', async () => {
    mockAwards.mockResolvedValue([
      { ...award, winner_entity_id: null, winner_name: 'Noch nicht aufgelöste Baufirma' },
    ]);
    render(<RecentAwardsCard region="AT13" onSelect={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText('Noch nicht aufgelöste Baufirma')).toBeInTheDocument();
    });
    expect(screen.queryByRole('button', { name: /Profil von/ })).not.toBeInTheDocument();
  });

  it('renders an honest empty state when the region has no awards', async () => {
    mockAwards.mockResolvedValue([]);
    render(<RecentAwardsCard region="AT21" />);

    await waitFor(() => {
      expect(screen.getByText('Noch keine Zuschläge in dieser Region')).toBeInTheDocument();
    });
  });

  it("shows a German error banner with retry, clears the parent's candidates, and re-fetches", async () => {
    const onResult = vi.fn();
    mockAwards.mockRejectedValueOnce(new ApiError(0, 'network'));
    mockAwards.mockResolvedValue([award]);
    render(<RecentAwardsCard region="AT13" onResult={onResult} />);

    await waitFor(() => {
      expect(screen.getByText('Der Certus-Server ist nicht erreichbar.')).toBeInTheDocument();
    });
    // a failed refetch must not leave stale region awards as drill-down
    // candidates in the parent.
    expect(onResult).toHaveBeenCalledWith(null);

    fireEvent.click(screen.getByRole('button', { name: 'Erneut versuchen' }));

    await waitFor(() => {
      expect(screen.getByText('Metallbau Selvinor GmbH')).toBeInTheDocument();
    });
    expect(onResult).toHaveBeenLastCalledWith([award]);
    expect(mockAwards).toHaveBeenCalledTimes(2);
  });

  it('shows an auth hint on 401', async () => {
    mockAwards.mockRejectedValue(new ApiError(401, 'Nicht angemeldet.'));
    render(<RecentAwardsCard region="AT13" />);

    await waitFor(() => {
      expect(
        screen.getByText('Nicht angemeldet — die Zuschlagsdaten benötigen eine Sitzung.'),
      ).toBeInTheDocument();
    });
  });

  it('re-fetches when the region prop changes', async () => {
    mockAwards.mockResolvedValue([award]);
    const { rerender } = render(<RecentAwardsCard region="AT13" />);
    await waitFor(() => {
      expect(screen.getByText('Metallbau Selvinor GmbH')).toBeInTheDocument();
    });

    rerender(<RecentAwardsCard region="AT22" />);
    await waitFor(() => {
      expect(mockAwards).toHaveBeenLastCalledWith(
        expect.objectContaining({ region: 'AT22', limit: 20 }),
      );
    });
  });
});
