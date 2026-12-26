/** German integer count, e.g. "1.234"; "—" when the value is unknown. */
export function formatCount(value: number | null | undefined): string {
  return value == null ? '—' : value.toLocaleString('de-AT');
}
