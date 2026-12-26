import type { PositionSuggestion } from '@/api';

export type PricingLight = 'green' | 'yellow' | 'red';

/** Display threshold of the "Belegt" light — mirrors the engine's D8 green route. */
export const PRICING_GREEN_CONFIDENCE = 0.75;

/**
 * Server-truth-first traffic light: red = veto or escalation route (a human
 * decides, Certus never guesses), green = fully backed prefill (cited, no
 * veto, high confidence), yellow = partial evidence in between. `confidence`
 * only gates green; vetoes and the routed action dominate.
 */
export function pricingLight(s: PositionSuggestion): PricingLight {
  if (s.vetoes.length > 0 || s.action === 'manual' || s.action === 'supplier_rfq') return 'red';
  if (
    s.action === 'prefill_confirm' &&
    s.vetoes.length === 0 &&
    s.citation != null &&
    s.confidence >= PRICING_GREEN_CONFIDENCE
  ) {
    return 'green';
  }
  return 'yellow';
}
