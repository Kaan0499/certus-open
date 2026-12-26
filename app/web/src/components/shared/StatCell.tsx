/** Dense statistics cell: eyebrow label + mono tabular value (one cell of
 *  the ruled stat band shared by Home / Pipeline / Outreach). */
export function StatCell({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-surface px-3 py-2.5">
      <p className="eyebrow mb-1">{label}</p>
      <p className="data-number text-ink">{value}</p>
    </div>
  );
}
