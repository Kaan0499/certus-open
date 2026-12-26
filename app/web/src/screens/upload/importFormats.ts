/**
 * Import format detection for the upload drop zone: the file extension
 * picks the endpoint (.onlv → POST /tenders/upload, GAEB →
 * POST /tenders/import). Kept in its own module so the screen stays a
 * fast-refresh-clean component export.
 */

export const ONLV_EXTENSION = '.onlv';

/** GAEB container extensions routed to POST /tenders/import (T01 GAEB adapter).
 *  Includes the DA-XML offer/award phases (.x83/.x86) alongside the GAEB
 *  2000/90 text dialects; the server sniffes the content either way. */
export const GAEB_EXTENSIONS = ['.xml', '.gaeb', '.x31', '.x83', '.x86', '.d83', '.d86'] as const;

export const ACCEPTED_EXTENSIONS: readonly string[] = [ONLV_EXTENSION, ...GAEB_EXTENSIONS];

/** Client-side format detection by extension: the matching endpoint choice. */
export function detectImportFormat(filename: string): 'onlv' | 'gaeb' | null {
  const name = filename.toLowerCase();
  if (name.endsWith(ONLV_EXTENSION)) return 'onlv';
  if (GAEB_EXTENSIONS.some((ext) => name.endsWith(ext))) return 'gaeb';
  return null;
}
