/**
 * Error mapping for the supplier CRUD endpoints (fetchSuppliers,
 * createSupplier, updateSupplier, deleteSupplier — backend:
 * app/api/routes_suppliers.py). Any ApiError surfaces as an honest German
 * message; the UI must never fabricate data. The conservative "not
 * available" copy below is kept on purpose: a failed CRUD call always shows
 * the fallback state, whatever the HTTP status.
 */

import { ApiError } from '@/api';
import { lt, t } from '@/lib/i18n';

export const SUPPLIER_UNAVAILABLE_TITLE = lt(
  'Die Lieferantenverwaltung ist am Backend noch nicht verfügbar.',
  'Supplier management is not available on the server yet.',
);

export const SUPPLIER_UNAVAILABLE_NOTE = lt(
  'Der Server stellt die Lieferantenschnittstelle noch nicht bereit. Anlegen, Bearbeiten und Löschen ist derzeit nicht möglich — die Lieferanten des aktuellen Angebots sehen Sie im Abschnitt oben.',
  'You cannot add, change or delete suppliers right now. The suppliers of the current tender are shown above.',
);

/** German user-facing mapping of a supplier CRUD failure. */
export function supplierApiError(err: unknown): { message: string; detail: string | null } {
  if (err instanceof ApiError) {
    if (err.status === 0) return { message: t('error.network'), detail: null };
    return { message: SUPPLIER_UNAVAILABLE_TITLE, detail: `HTTP ${err.status}` };
  }
  return { message: t('error.unexpected'), detail: err instanceof Error ? err.message : null };
}
