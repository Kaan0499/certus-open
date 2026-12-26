import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { AtlasRange } from '@/api';
import { AtlasRangeBar } from '@/screens/pricing/AtlasRangeBar';

/** Wire strings exactly as the openapi ``AtlasRange`` contract delivers them. */
const RANGE: AtlasRange = { low: '10.00', mid: '15.50', high: '21.00' };

describe('AtlasRangeBar', () => {
  /** "calc(85% - 4px)" -> 85 (the percentage before the minus offset). */
  function dotPct(dot: HTMLElement): number {
    const m = /calc\(([\d.]+)%/.exec(dot.style.left);
    return m ? parseFloat(m[1]) : Number.NaN;
  }

  it('renders the von/mittel/bis corridor values (mono caption)', () => {
    render(<AtlasRangeBar range={RANGE} />);
    const bar = screen.getByTestId('atlas-range-bar');
    expect(bar).toHaveTextContent('10.00');
    expect(bar).toHaveTextContent('15.50');
    expect(bar).toHaveTextContent('21.00');
  });

  it('positions the dot at the normalized price when it lies within the range', () => {
    // mid of 10.00..21.00 -> ~50 % along the track.
    render(<AtlasRangeBar range={RANGE} price="15.50" />);
    const pct = dotPct(screen.getByTestId('atlas-range-bar-dot'));
    expect(pct).toBeGreaterThan(40);
    expect(pct).toBeLessThan(60);
  });

  it('clamps the dot at the track edges for out-of-range prices', () => {
    render(<AtlasRangeBar range={RANGE} price="99.00" />);
    const pct = dotPct(screen.getByTestId('atlas-range-bar-dot'));
    expect(pct).toBeLessThanOrEqual(100);
    expect(pct).toBeGreaterThan(95);
  });

  it('renders the corridor only without a price (null -> no dot, no crash)', () => {
    render(<AtlasRangeBar range={RANGE} price={null} />);
    expect(screen.getByTestId('atlas-range-bar')).toBeInTheDocument();
    expect(screen.queryByTestId('atlas-range-bar-dot')).not.toBeInTheDocument();
  });

  it('accepts a numeric price (number overload) without crashing', () => {
    render(<AtlasRangeBar range={RANGE} price={12.5} />);
    expect(screen.getByTestId('atlas-range-bar-dot')).toBeInTheDocument();
  });
});
