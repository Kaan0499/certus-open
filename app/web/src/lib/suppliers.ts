import type { Supplier } from '@/types/contracts';

/** Resolve a supplier_id to a display name against the loaded supplier set. */
export function supplierName(suppliers: Supplier[], supplierId: string | null | undefined): string {
  const hit = suppliers.find((s) => s.supplier_id === supplierId);
  return hit ? hit.name : (supplierId ?? '—');
}
