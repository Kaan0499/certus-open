/** Skeleton table rows (loading). Place inside <TableBody>. */
export function SkeletonRows({ rows, cols }: { rows: number; cols: number }) {
  return (
    <>
      {Array.from({ length: rows }, (_, r) => (
        <tr key={r} className="border-b border-rule">
          {Array.from({ length: cols }, (_, c) => (
            <td key={c} className="px-2 py-1.5">
              <div
                className="h-3 animate-pulse rounded-sm bg-muted"
                style={{ width: `${c % 4 === 0 ? 40 : 70 + (c % 3) * 8}%` }}
              />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}
