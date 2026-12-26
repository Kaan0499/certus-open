import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MarketShareCard } from '@/components/intelligence/MarketShareCard';
import type { Competitor } from '@/api';

const beispiel: Competitor = {
  entity_id: 'ent-1',
  name: 'BEISPIEL Hoch- und Tiefbau GmbH',
  relevance_score: 7,
  total_awards: 12,
  total_award_value: 75000000,
  avg_contract_value: 6250000,
  active_regions: ['AT22'],
  active_cpv_codes: ['45210000'],
  is_active: true,
  last_award_date: '2026-08-01',
  awards_last_12m: 4,
  segment_share: 0.35,
};

const elektro: Competitor = {
  entity_id: 'ent-2',
  name: 'Elektro Wien GmbH',
  relevance_score: 3,
  total_awards: 2,
  total_award_value: 25000000,
  avg_contract_value: 12500000,
  active_regions: ['AT13'],
  active_cpv_codes: ['45310000'],
  is_active: true,
  last_award_date: '2026-07-20',
  awards_last_12m: 1,
  segment_share: 0.1,
};

describe('MarketShareCard', () => {
  it('shows the loading skeleton while the sibling panel is still loading (null)', () => {
    render(<MarketShareCard competitors={null} />);
    expect(screen.getByLabelText('Marktanteile werden geladen')).toBeInTheDocument();
  });

  it('renders the stacked 100% bar and ranked share rows from the competitors response', () => {
    render(<MarketShareCard competitors={[beispiel, elektro]} />);

    // the whole-region bar sums to 100 %
    expect(
      screen.getByLabelText('Marktanteile nach Auftragsvolumen — aufsummiert 100 Prozent'),
    ).toBeInTheDocument();

    // ranked by volume: BEISPIEL (75 Mio) first, Elektro (25 Mio) second
    expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    expect(screen.getByText('Elektro Wien GmbH')).toBeInTheDocument();
    expect(screen.getByText('75 %')).toBeInTheDocument();
    expect(screen.getByText('25 %')).toBeInTheDocument();
    // volumes rendered (de-AT EUR with symbol prefix)
    expect(screen.getByText(/€\s*75\.000\.000/)).toBeInTheDocument();
    expect(screen.getByText(/€\s*25\.000\.000/)).toBeInTheDocument();
  });

  it('calls onSelect with the competitor when a company name is clicked', () => {
    const onSelect = vi.fn();
    render(<MarketShareCard competitors={[beispiel, elektro]} onSelect={onSelect} />);

    fireEvent.click(
      screen.getByRole('button', {
        name: 'Profil von BEISPIEL Hoch- und Tiefbau GmbH öffnen',
      }),
    );
    expect(onSelect).toHaveBeenCalledTimes(1);
    // the FULL competitor record is passed, so the parent can open the drawer
    expect(onSelect).toHaveBeenCalledWith(beispiel);
  });

  it('skips competitors without a positive award volume', () => {
    const zeroValue: Competitor = { ...elektro, total_award_value: 0 };
    render(<MarketShareCard competitors={[beispiel, zeroValue]} />);

    expect(screen.getByText('BEISPIEL Hoch- und Tiefbau GmbH')).toBeInTheDocument();
    expect(screen.queryByText('Elektro Wien GmbH')).not.toBeInTheDocument();
    expect(screen.getByText('100 %')).toBeInTheDocument();
  });

  it('renders duplicate display names as separate entities (keyed by entity id)', () => {
    // two distinct entities that share a canonical name must not collide keys
    const twin: Competitor = { ...elektro, entity_id: 'ent-9', total_award_value: 10000000 };
    render(<MarketShareCard competitors={[beispiel, elektro, twin]} />);

    expect(screen.getAllByText('Elektro Wien GmbH')).toHaveLength(2);
    // shares still sum correctly: 75/25/... — 75 + 25 + 10 = 110 => 68,2/22,7/9,1
    expect(screen.getByText('68,2 %')).toBeInTheDocument();
    expect(screen.getByText('22,7 %')).toBeInTheDocument();
    expect(screen.getByText('9,1 %')).toBeInTheDocument();
  });

  it('shows the honest empty state when the panel returned no competitors', () => {
    render(<MarketShareCard competitors={[]} />);

    expect(screen.getByText('Noch keine Marktanteile')).toBeInTheDocument();
    expect(
      screen.queryByLabelText('Marktanteile nach Auftragsvolumen — aufsummiert 100 Prozent'),
    ).not.toBeInTheDocument();
  });

  it('accepts a title override', () => {
    render(<MarketShareCard competitors={null} title="Marktanteile Steiermark" />);
    expect(screen.getByText('Marktanteile Steiermark')).toBeInTheDocument();
  });
});
