const eur = new Intl.NumberFormat('de-AT', {
  style: 'currency',
  currency: 'EUR',
});

export function formatEur(value: number | null | undefined): string {
  if (value == null) return '—';
  return eur.format(value);
}

export function formatQty(value: number | null | undefined): string {
  if (value == null) return '—';
  return value.toLocaleString('de-AT', {
    minimumFractionDigits: 3,
    maximumFractionDigits: 3,
  });
}

export function formatConfidence(value: number | null | undefined): string {
  if (value == null) return '—';
  return `${Math.round(value * 100)}%`;
}

export function formatTs(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString('de-AT', { dateStyle: 'medium', timeStyle: 'medium' });
}

/** Compact stamp line, e.g. "02.08.2026, 14:32" — for the Freigabe stamp. */
export function formatStampDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('de-AT', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** Short ISO date, e.g. "02.08.2026" — for tables. */
export function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString('de-AT', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

/** German plural helper: 1 Position / 2 Positionen. */
export function plural(count: number, singular: string, pluralForm: string): string {
  return count === 1 ? singular : pluralForm;
}

/**
 * Robust parser for Austrian/German price input ("1.234,56", "92,00") that
 * also accepts dot-decimal input ("1,234.56"). A lone dot followed by
 * exactly three digits (no comma present) is a German thousands separator
 * ("1.500" = 1500, "12.000" = 12000); a dot with any other decimal count is
 * a decimal point ("1.50" = 1.5, "1.5000" = 1.5). Returns null for empty
 * input and for anything that is not a plain number.
 */
export function parseAustrianPrice(input: string): number | null {
  const raw = input.trim();
  if (raw.length === 0) return null;
  const hasComma = raw.includes(',');
  const hasDot = raw.includes('.');
  let normalized = raw;
  if (hasComma && hasDot) {
    // Both separators: the last one is the decimal point, the other is thousands.
    if (raw.lastIndexOf(',') > raw.lastIndexOf('.')) {
      normalized = raw.replace(/\./g, '').replace(/,/g, '.');
    } else {
      normalized = raw.replace(/,/g, '');
    }
  } else if (hasComma) {
    // Lone comma: German decimal separator ("1,50" = 1.5).
    normalized = raw.replace(/,/g, '.');
  } else if (hasDot && /^\d+(\.\d{3})+$/.test(raw)) {
    // Lone dot followed by exactly three digits: German thousands separator.
    normalized = raw.replace(/\./g, '');
  }
  if (normalized.startsWith('.')) normalized = `0${normalized}`;
  if (!/^\d+(\.\d+)?$/.test(normalized)) return null;
  const value = Number(normalized);
  return Number.isFinite(value) ? value : null;
}
