import { lineTotal as _lt, type PricedLV } from '@/types/contracts';

/** Sums computed with the same rules the contract encodes (priced.py). */
export function pricedLvTotals(plv: PricedLV) {
  const netto = plv.positions
    .filter((p) => p.item_type !== 'Eventualposition')
    .reduce((sum, p) => sum + _lt(p.quantity, p.unit_price), 0);
  const eventual = plv.positions
    .filter((p) => p.item_type === 'Eventualposition')
    .reduce((sum, p) => sum + _lt(p.quantity, p.unit_price), 0);
  const pct = plv.umsatzsteuer_percent / 100;
  const ust = Math.round((netto + Number.EPSILON) * pct * 100) / 100;
  const brutto = Math.round((netto + ust + Number.EPSILON) * 100) / 100;
  return { netto, eventual, ust, brutto };
}
